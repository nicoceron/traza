"""Run bounded refresh Jobs without deleting or confusing earlier executions."""

# ruff: noqa: S603, S607 -- fixed kubectl executable, validated argv, no shell.

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG_LIMIT = 10 * 1024 * 1024


def require(ok, code):
    if not ok:
        raise RuntimeError("CPDI_GEO_REFRESH_" + code)


def conditions(job):
    return {
        item["type"]
        for item in job.get("status", {}).get("conditions", [])
        if item.get("status") == "True"
    }


def terminal(job, pods):
    require(not job["metadata"].get("deletionTimestamp"), "EXISTING_JOB_TERMINATING")
    require(bool(conditions(job) & {"Complete", "Failed"}), "EXISTING_JOB_NOT_TERMINAL")
    require(
        not job.get("status", {}).get("active", 0)
        and not job.get("status", {}).get("terminating", 0),
        "EXISTING_JOB_ACTIVE",
    )
    require(bool(pods), "TERMINAL_POD_EVIDENCE_MISSING")
    for pod in pods:
        require(not pod["metadata"].get("deletionTimestamp"), "EXISTING_POD_TERMINATING")
        require(
            pod.get("status", {}).get("phase") in {"Succeeded", "Failed"}, "EXISTING_POD_ACTIVE"
        )
        for status in pod.get("status", {}).get("containerStatuses", []):
            require("terminated" in status.get("state", {}), "EXISTING_CONTAINER_ACTIVE")


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, value):
    with path.open("x") as stream:
        stream.write(
            value if isinstance(value, str) else json.dumps(value, sort_keys=True, indent=2)
        )
        stream.flush()
        os.fsync(stream.fileno())
    sync_directory(path.parent)


class Refresh:
    def __init__(self, namespace, evidence):
        require(bool(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", namespace)), "NAMESPACE")
        self.namespace, self.evidence = namespace, evidence

    def command(self, *args, stdin=None, check=True, timeout=30):
        result = subprocess.run(
            ["kubectl", "-n", self.namespace, "--request-timeout=25s", *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        require(not check or result.returncode == 0, "KUBECTL_FAILED:" + ":".join(args[:2]))
        return result

    def read(self, *args):
        return json.loads(self.command("get", *args, "-o", "json").stdout)

    def pods(self, job):
        pods = self.read("pods", "-l", "job-name=" + job["metadata"]["name"])["items"]
        require(len(pods) <= 5, "POD_COUNT_UNEXPECTED")
        for pod in pods:
            owners = [
                owner
                for owner in pod["metadata"].get("ownerReferences", [])
                if owner.get("controller") is True
            ]
            require(
                len(owners) == 1
                and owners[0].get("kind") == "Job"
                and owners[0].get("uid") == job["metadata"]["uid"],
                "POD_UID_MISMATCH",
            )
        return pods

    def archive(self, job, pods, label):
        directory = self.evidence / label
        directory.mkdir()
        sync_directory(self.evidence)
        save(directory / "job.json", job)
        save(directory / "pods.json", pods)
        log_receipts = []
        for index, pod in enumerate(pods):
            for container in [*pod["spec"].get("initContainers", []), *pod["spec"]["containers"]]:
                name = container["name"]
                require(bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name)), "CONTAINER_NAME")
                result = self.command(
                    "logs",
                    pod["metadata"]["name"],
                    "-c",
                    name,
                    "--timestamps",
                    f"--limit-bytes={LOG_LIMIT}",
                    check=False,
                )
                filename = f"pod-{index}-{name}.log"
                save(directory / filename, result.stdout)
                log_receipts.append(
                    {
                        "pod_uid": pod["metadata"]["uid"],
                        "container": name,
                        "path": filename,
                        "returncode": result.returncode,
                        "stderr": result.stderr,
                        "may_be_truncated": len(result.stdout.encode()) >= LOG_LIMIT,
                        "sha256": hashlib.sha256(result.stdout.encode()).hexdigest(),
                    }
                )
        save(directory / "logs.json", log_receipts)
        return directory

    def prior(self, layer, *, retain):
        jobs = self.read("jobs", "-l", "cpdi.platform/geo-layer=" + layer)["items"]
        require(len(jobs) <= 20, "PRIOR_JOB_COUNT_UNEXPECTED")
        for index, job in enumerate(jobs):
            require(
                job["metadata"].get("labels", {}).get("app.kubernetes.io/name")
                == "geo-city-refresh",
                "PRIOR_JOB_LABELS",
            )
            pods = self.pods(job)
            terminal(job, pods)
            if retain:
                self.archive(job, pods, f"prior-{index}")
        return {job["metadata"]["uid"] for job in jobs}

    def wait(self, created, *, timeout=10800, clock=time.monotonic, sleep=time.sleep):
        deadline = clock() + timeout
        uid, name = created["metadata"]["uid"], created["metadata"]["name"]
        while clock() < deadline:
            job = self.read("job", name)  # NotFound, including TTL expiry, is an error.
            require(job["metadata"]["uid"] == uid, "JOB_UID_CHANGED")
            require(not job["metadata"].get("deletionTimestamp"), "JOB_TERMINATING")
            states = conditions(job)
            if states & {"Failed", "FailureTarget"}:
                return job, False
            if "Complete" in states:
                terminal(job, self.pods(job))
                return job, True
            sleep(min(5, max(0, deadline - clock())))
        raise RuntimeError("CPDI_GEO_REFRESH_DEADLINE_EXCEEDED")

    def run(self, layer, tag):
        require(bool(re.fullmatch(r"[a-z][a-z0-9-]{2,62}", layer)), "LAYER_INVALID")
        require(bool(re.fullmatch(r"sha-[a-f0-9]{40}", tag)), "IMAGE_UNEXPECTED")
        before = self.prior(layer, retain=True)
        require(self.prior(layer, retain=False) <= before, "PRIOR_JOB_SET_CHANGED")
        job_name = "geo-city-refresh-" + layer[:30] + "-" + uuid.uuid4().hex[:12]
        template = (ROOT / "ops/kubernetes/geo-city-refresh.yaml").read_text()
        rendered = (
            template.replace("LAYER_ID", layer)
            .replace("ACCEPTED_API_TAG", tag)
            .replace("  namespace: cpdi", "  namespace: " + self.namespace)
        )
        value = json.loads(
            self.command(
                "create",
                "--dry-run=client",
                "--validate=false",
                "-f",
                "-",
                "-o",
                "json",
                stdin=rendered,
            ).stdout
        )
        value["metadata"]["name"] = job_name
        value["metadata"]["namespace"] = self.namespace
        save(self.evidence / "requested-job.json", value)
        created = json.loads(
            self.command("create", "-f", "-", "-o", "json", stdin=json.dumps(value)).stdout
        )
        save(self.evidence / "created-job.json", created)
        try:
            finished, successful = self.wait(created)
        except (RuntimeError, subprocess.TimeoutExpired):
            result = self.command(
                "get", "job", job_name, "--ignore-not-found", "-o", "json", check=False
            )
            save(
                self.evidence / "wait-error.json",
                {"stdout": result.stdout, "stderr": result.stderr, "returncode": result.returncode},
            )
            if result.returncode == 0 and result.stdout.strip():
                observed = json.loads(result.stdout)
                if observed["metadata"]["uid"] == created["metadata"]["uid"]:
                    self.archive(observed, self.pods(observed), "interrupted")
            raise
        directory = self.archive(
            finished, self.pods(finished), "completed" if successful else "failed"
        )
        require(successful, "FAILED:" + layer + ":evidence=" + str(directory))
        require(
            all(
                row["returncode"] == 0 for row in json.loads((directory / "logs.json").read_text())
            ),
            "PUBLICATION_LOG_UNAVAILABLE",
        )
        receipts = []
        for path in directory.glob("*.log"):
            for line in path.read_text().splitlines():
                payload = line.partition(" ")[2]  # kubectl --timestamps prefixes each source line.
                if payload.startswith("{"):
                    try:
                        receipts.append(json.loads(payload))
                    except json.JSONDecodeError:
                        pass
        require(bool(receipts), "RECEIPT_MISSING:" + layer)
        receipt = receipts[-1]
        require(
            isinstance(receipt, dict)
            and receipt.get("status") == "published"
            and receipt.get("layer_id") == layer
            and bool(
                re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}", receipt.get("revision_id", ""))
            )
            and bool(re.fullmatch(r"[a-f0-9]{64}", receipt.get("manifest_sha256", ""))),
            "RECEIPT_BINDING:" + layer,
        )
        return {
            **receipt,
            "job_name": job_name,
            "job_uid": created["metadata"]["uid"],
            "evidence": str(directory),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layers", nargs="+")
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "artifacts/geo-refresh")
    args = parser.parse_args()
    require(
        all(re.fullmatch(r"[a-z][a-z0-9-]{2,62}", layer) for layer in args.layers), "LAYER_INVALID"
    )
    root = args.evidence_dir
    require(
        root.is_absolute() and root.resolve() == root and not root.is_symlink(), "EVIDENCE_PATH"
    )
    root.mkdir(parents=True, exist_ok=True)
    namespace = os.environ.get("CPDI_KUBERNETES_NAMESPACE", "cpdi")
    reader = Refresh(namespace, root)
    deployment = reader.read("deployment", "cpdi-api")
    images = [
        c["image"]
        for c in deployment["spec"]["template"]["spec"]["containers"]
        if c["name"] == "api"
    ]
    require(
        len(images) == 1
        and re.fullmatch(r"ghcr.io/nicoceron/col-data-engine/api:sha-[a-f0-9]{40}", images[0]),
        "IMAGE_UNEXPECTED",
    )
    for layer in args.layers:
        directory = root / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:12])
        directory.mkdir()
        sync_directory(root)
        result = Refresh(namespace, directory).run(layer, images[0].rsplit(":", 1)[1])
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()

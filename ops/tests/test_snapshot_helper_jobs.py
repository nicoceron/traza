"""Offline helper Job lifecycle proof; never contacts Kubernetes."""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from ops.kubernetes.snapshot_release import maintenance, rollout


def job(condition="Complete", uid="created-uid"):
    return {
        "metadata": {"name": "cpdi-test-helper", "uid": uid},
        "status": {
            "succeeded": int(condition == "Complete"),
            "conditions": [{"type": condition, "status": "True"}],
        },
    }


@pytest.mark.parametrize("condition", ["Failed", "FailureTarget"])
def test_helper_wait_detects_failure_without_sleep(monkeypatch, condition):
    observed = job(condition)
    monkeypatch.setattr(rollout, "kjson", lambda *args, **kwargs: observed)
    assert rollout.wait_helper_job(
        job(), clock=lambda: 0, sleep=lambda _: pytest.fail("failure must be immediate")
    ) == (observed, "failed")


@pytest.mark.parametrize("fault", ["missing", "replaced", "terminating"])
def test_helper_wait_never_accepts_lost_job_identity(monkeypatch, fault):
    observed = job(uid="other-uid" if fault == "replaced" else "created-uid")
    if fault == "terminating":
        observed["metadata"]["deletionTimestamp"] = "now"

    def read(*args, **kwargs):
        if fault == "missing":
            raise SystemExit("NotFound")
        return observed

    monkeypatch.setattr(rollout, "kjson", read)
    with pytest.raises(SystemExit, match=r"NotFound|UID_CHANGED|TERMINATING"):
        rollout.wait_helper_job(job())


def test_helper_wait_retains_last_observation_at_deadline(monkeypatch):
    observed, elapsed = job("Pending"), [0]
    # A false completion condition is not success either.
    observed["status"]["conditions"] = [{"type": "Complete", "status": "False"}]
    monkeypatch.setattr(rollout, "kjson", lambda *args, **kwargs: observed)
    assert rollout.wait_helper_job(
        job(),
        timeout=7,
        clock=lambda: elapsed[0],
        sleep=lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds),
    ) == (observed, "deadline_exceeded")
    assert elapsed[0] == 7


@pytest.fixture
def helper(tmp_path, monkeypatch):
    image = "registry.test/api:prior"
    release = SimpleNamespace(
        ref=lambda *args: image, prior="prior", prior_configs={"api": "digest"}
    )
    cluster = SimpleNamespace(job=job(), logs="BACKUP:{}", calls=[])
    cluster.pod = {
        "metadata": {
            "name": "cpdi-test-helper-pod",
            "uid": "pod-uid",
            "ownerReferences": [{"kind": "Job", "controller": True, "uid": "created-uid"}],
        },
        "spec": {"nodeName": "pegasus"},
        "status": {
            "phase": "Succeeded",
            "containerStatuses": [
                {
                    "image": image,
                    "imageID": "containerd://digest",
                    "state": {"terminated": {"exitCode": 0}},
                }
            ],
        },
    }
    monkeypatch.setattr(maintenance, "helper_manifest", lambda *args: job("Pending"))

    def command(*args, **kwargs):
        cluster.calls.append(args)
        assert args[0] not in {"delete", "replace", "patch", "apply", "wait"}
        if args[0] == "create":
            assert "-o" in args and "json" in args
            return SimpleNamespace(stdout=json.dumps(job("Pending")))
        assert args[:2] == ("logs", "cpdi-test-helper-pod")
        return SimpleNamespace(stdout=cluster.logs, stderr="", returncode=0)

    def read(*args, **kwargs):
        if args[:2] == ("get", "job"):
            return copy.deepcopy(cluster.job)
        assert args[:2] == ("get", "pods")
        return {"items": [copy.deepcopy(cluster.pod)]}

    monkeypatch.setattr(rollout, "kubectl", command)
    monkeypatch.setattr(rollout, "kjson", read)
    cluster.run = lambda: rollout.run_helper(release, {}, tmp_path, "cpdi-test-helper", "pass", [])
    cluster.path = tmp_path
    return cluster


def test_helper_success_binds_created_uid_and_archives_owned_pod_logs(helper):
    output, receipt = helper.run()
    assert output == "BACKUP:{}"
    assert receipt == {
        "job_name": "cpdi-test-helper",
        "job_uid": "created-uid",
        "pod_uid": "pod-uid",
    }
    assert (helper.path / "cpdi-test-helper.created-job.json").is_file()
    assert (helper.path / "cpdi-test-helper.pods.json").is_file()
    assert (helper.path / "cpdi-test-helper.log").read_text() == output


@pytest.mark.parametrize("condition", ["Failed", "FailureTarget"])
def test_helper_failure_preserves_oom_evidence_and_never_retries(helper, condition):
    helper.job = job(condition)
    helper.pod["status"]["phase"] = "Failed"
    helper.pod["status"]["containerStatuses"][0]["state"]["terminated"] = {
        "exitCode": 137,
        "reason": "OOMKilled",
    }
    helper.logs = ""
    with pytest.raises(SystemExit, match="HELPER_FAILED"):
        helper.run()
    retained = json.loads((helper.path / "cpdi-test-helper.pods.json").read_text())
    assert (
        retained[0]["status"]["containerStatuses"][0]["state"]["terminated"]["reason"]
        == "OOMKilled"
    )
    assert (helper.path / "cpdi-test-helper.observed-job.json").is_file()
    assert (helper.path / "cpdi-test-helper.pod-0.log").read_text() == ""
    assert sum(call[0] == "create" for call in helper.calls) == 1


@pytest.mark.parametrize("fault", ["wrong_owner", "wrong_image", "running", "active", "log_limit"])
def test_helper_completion_still_requires_exact_prior_image_owned_terminal_pod(helper, fault):
    if fault == "wrong_owner":
        helper.pod["metadata"]["ownerReferences"][0]["uid"] = "foreign-uid"
    elif fault == "wrong_image":
        helper.pod["status"]["containerStatuses"][0]["imageID"] = "other-digest"
    elif fault == "running":
        helper.pod["status"]["phase"] = "Running"
    elif fault == "active":
        helper.job["status"]["active"] = 1
    else:
        helper.logs = "x" * 10485760
    with pytest.raises(SystemExit, match="HELPER_"):
        helper.run()
    assert not (helper.path / "cpdi-test-helper.log").exists()
    if fault == "wrong_owner":
        assert not any(call[0] == "logs" for call in helper.calls)

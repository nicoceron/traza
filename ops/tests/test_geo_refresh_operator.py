"""Offline Job lifecycle tests; no Kubernetes connection or source data."""

import json
from types import SimpleNamespace

import pytest
from ops.kubernetes import geo_refresh as geo

LAYER = "bogota-crashes"
TAG = "sha-" + "a" * 40


def job(condition="Complete", uid="prior-uid", name="prior-job"):
    return {
        "metadata": {
            "name": name,
            "uid": uid,
            "labels": {"app.kubernetes.io/name": "geo-city-refresh"},
        },
        "status": {"conditions": [{"type": condition, "status": "True"}]},
    }


def pod(owner="prior-uid", phase="Succeeded"):
    return {
        "metadata": {
            "name": "prior-pod",
            "uid": "pod-uid",
            "ownerReferences": [{"kind": "Job", "uid": owner, "controller": True}],
        },
        "spec": {"containers": [{"name": "refresh"}]},
        "status": {
            "phase": phase,
            "containerStatuses": [{"name": "refresh", "state": {"terminated": {"exitCode": 0}}}],
        },
    }


@pytest.mark.parametrize(
    "fault",
    [
        "active",
        "terminating_job",
        "terminating_pod",
        "running_pod",
        "terminating_count",
        "failure_target",
        "missing_pods",
    ],
)
def test_active_or_terminating_prior_execution_cannot_be_replaced(fault):
    value, pods = job(), [pod()]
    if fault == "active":
        value["status"]["active"] = 1
    elif fault == "terminating_job":
        value["metadata"]["deletionTimestamp"] = "now"
    elif fault == "terminating_pod":
        pods[0]["metadata"]["deletionTimestamp"] = "now"
    elif fault == "running_pod":
        pods[0]["status"]["phase"] = "Running"
    elif fault == "terminating_count":
        value["status"]["terminating"] = 1
    elif fault == "failure_target":
        value["status"]["conditions"][0]["type"] = "FailureTarget"
    else:
        pods = []
    with pytest.raises(RuntimeError):
        geo.terminal(value, pods)


@pytest.mark.parametrize("condition", ["Failed", "FailureTarget"])
def test_wait_exits_at_first_failure_condition_without_sleeping(tmp_path, monkeypatch, condition):
    runner = geo.Refresh("cpdi", tmp_path)
    failed = job(condition)
    monkeypatch.setattr(runner, "read", lambda *args: failed)
    monkeypatch.setattr(
        runner, "pods", lambda value: pytest.fail("must not wait for terminating pods")
    )
    result = runner.wait(
        job(), clock=lambda: 0, sleep=lambda _: pytest.fail("failure must be immediate")
    )
    assert result == (failed, False)


def test_wait_does_not_infer_success_from_missing_or_replaced_job(tmp_path, monkeypatch):
    runner = geo.Refresh("cpdi", tmp_path)
    monkeypatch.setattr(runner, "read", lambda *args: job(uid="replacement-uid"))
    with pytest.raises(RuntimeError, match="UID_CHANGED"):
        runner.wait(job())

    def missing(*args):
        raise RuntimeError("NotFound")

    monkeypatch.setattr(runner, "read", missing)
    with pytest.raises(RuntimeError, match="NotFound"):
        runner.wait(job())


def test_wait_deadline_is_bounded(tmp_path, monkeypatch):
    runner = geo.Refresh("cpdi", tmp_path)
    clock = [0]
    monkeypatch.setattr(runner, "read", lambda *args: job("Unfinished"))
    with pytest.raises(RuntimeError, match="DEADLINE_EXCEEDED"):
        runner.wait(
            job(),
            timeout=11,
            clock=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        )
    assert clock[0] == 11


class Cluster(geo.Refresh):
    def __init__(self, evidence, prior=None, condition="Complete"):
        super().__init__("cpdi", evidence)
        self.previous = prior
        self.created = None
        self.condition = condition
        self.calls = []
        self.receipt = {
            "status": "published",
            "layer_id": LAYER,
            "revision_id": "20261002T120000Z-" + "a" * 12,
            "manifest_sha256": "b" * 64,
        }

    def read(self, *args):
        if args[0] == "jobs":
            return {"items": [self.previous] if self.previous else []}
        if args[0] == "pods":
            uid = self.created["metadata"]["uid"] if self.created else "prior-uid"
            return {"items": [pod(uid)]}
        assert args[0] == "job"
        return job(
            self.condition, self.created["metadata"]["uid"], self.created["metadata"]["name"]
        )

    def command(self, *args, stdin=None, **kwargs):
        self.calls.append(args)
        assert args[0] not in {"delete", "apply", "replace", "patch"}, "never delete prior evidence"
        if args[0] == "logs":
            return SimpleNamespace(
                returncode=0, stderr="", stdout="2026-10-02T12:00:00Z " + json.dumps(self.receipt)
            )
        assert args[0] == "create"
        if "--dry-run=client" in args:
            assert "  namespace: " + self.namespace in stdin
            return SimpleNamespace(
                stdout=json.dumps({"metadata": {"name": "template-job", "namespace": "cpdi"}})
            )
        if self.previous:
            assert (
                json.loads((self.evidence / "prior-0/job.json").read_text())["metadata"]["uid"]
                == "prior-uid"
            )
            assert (self.evidence / "prior-0/pod-0-refresh.log").is_file()
        value = json.loads(stdin)
        self.created = job("Pending", "created-uid", value["metadata"]["name"])
        return SimpleNamespace(stdout=json.dumps(self.created))


def test_new_execution_retains_terminal_uid_and_logs_before_unique_create(tmp_path):
    runner = Cluster(tmp_path, prior=job("Failed"))
    result = runner.run(LAYER, TAG)
    assert result["status"] == "published" and result["job_uid"] == "created-uid"
    assert result["job_name"] != "geo-city-refresh-" + LAYER
    assert len(result["job_name"]) <= 63
    assert (tmp_path / "completed/job.json").is_file()
    assert runner.previous["metadata"]["uid"] == "prior-uid"


def test_active_prior_refuses_before_any_cluster_mutation(tmp_path):
    runner = Cluster(tmp_path, prior=job("Pending"))
    with pytest.raises(RuntimeError, match="NOT_TERMINAL"):
        runner.run(LAYER, TAG)
    assert runner.calls == [] and runner.created is None


def test_failed_job_retains_exact_created_uid_and_stops(tmp_path):
    runner = Cluster(tmp_path, condition="Failed")
    with pytest.raises(RuntimeError, match="FAILED:" + LAYER):
        runner.run(LAYER, TAG)
    assert (
        json.loads((tmp_path / "failed/job.json").read_text())["metadata"]["uid"] == "created-uid"
    )
    assert (tmp_path / "failed/pod-0-refresh.log").is_file()


def test_complete_job_does_not_accept_unrelated_publication_receipt(tmp_path):
    runner = Cluster(tmp_path)
    runner.receipt["layer_id"] = "other-layer"
    with pytest.raises(RuntimeError, match="RECEIPT_BINDING"):
        runner.run(LAYER, TAG)


def test_explicit_namespace_is_rendered_before_kubectl_validation(tmp_path):
    runner = Cluster(tmp_path)
    runner.namespace = "cpdi-acceptance"
    runner.run(LAYER, TAG)
    assert json.loads((tmp_path / "requested-job.json").read_text())["metadata"]["namespace"] == (
        "cpdi-acceptance"
    )


def test_partial_log_output_on_failed_read_cannot_prove_publication(tmp_path, monkeypatch):
    runner = Cluster(tmp_path)
    original = runner.command

    def failed_logs(*args, **kwargs):
        result = original(*args, **kwargs)
        if args[0] == "logs":
            result.returncode = 1
            result.stderr = "stream interrupted"
        return result

    monkeypatch.setattr(runner, "command", failed_logs)
    with pytest.raises(RuntimeError, match="PUBLICATION_LOG_UNAVAILABLE"):
        runner.run(LAYER, TAG)
    assert json.loads((tmp_path / "completed/logs.json").read_text())[0]["returncode"] == 1


def test_pod_log_selection_rejects_another_job_owner(tmp_path, monkeypatch):
    runner = geo.Refresh("cpdi", tmp_path)
    monkeypatch.setattr(runner, "read", lambda *args: {"items": [pod("unrelated")]})
    with pytest.raises(RuntimeError, match="POD_UID_MISMATCH"):
        runner.pods(job())


def test_new_prior_job_between_archive_and_create_refuses(tmp_path, monkeypatch):
    runner = Cluster(tmp_path)
    answers = iter([set(), {"concurrent-job"}])
    monkeypatch.setattr(runner, "prior", lambda *args, **kwargs: next(answers))
    with pytest.raises(RuntimeError, match="PRIOR_JOB_SET_CHANGED"):
        runner.run(LAYER, TAG)
    assert runner.created is None

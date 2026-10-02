"""Frozen-image binding and offline-only execution; real images are a release gate."""

import json
import subprocess
from types import SimpleNamespace

import pytest
from ops.kubernetes.snapshot_release import check_image_runtime as checker
from ops.kubernetes.snapshot_release.common import PREFIX, write_exclusive


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    source = {
        "kind": "content_snapshot",
        "source_is_git_commit": False,
        "base_git_commit": "a" * 40,
        "context_tar_sha256": "b" * 64,
        "release_id": "sha-" + "b" * 40,
        "files": {
            "ops/runtime/__init__.py": "c" * 64,
            "ops/runtime/api_entrypoint.py": "d" * 64,
            "ops/runtime/future_adapter.py": "e" * 64,
            "migrations/app/p05_0037__future.sql": "f" * 64,
            "apps/api/openapi-current.json": "0" * 64,
        },
    }
    write_exclusive(tmp_path / "source-snapshot.json", source)
    for service in ("api", "dagster"):
        write_exclusive(
            tmp_path / f"{service}.build-receipt.json",
            {
                "service": service,
                "reference": PREFIX + service + ":" + source["release_id"],
                "context_sha256": source["context_tar_sha256"],
                "build_exit": 0,
                "registry_push": False,
                "image_id": "sha256:" + "1" * 64,
            },
        )
    monkeypatch.setattr(checker, "context_check", lambda snap: {"context_file_identity": [1, 2]})
    return tmp_path, source


def fake_docker(monkeypatch, source, *, failure=False, wrong_image=False, wrong_result=False):
    commands = []

    def inspect(command):
        assert command == ["docker", "image", "inspect", "sha256:" + "1" * 64]
        return json.dumps(
            [
                {
                    "Id": "sha256:" + ("2" if wrong_image else "1") * 64,
                    "Os": "linux",
                    "Architecture": "amd64",
                    "Config": {
                        "Labels": {
                            "io.cpdi.source.context-sha256": source["context_tar_sha256"],
                            "io.cpdi.source.kind": "content_snapshot",
                        }
                    },
                }
            ]
        ).encode()

    def run(command, *, stdout=None, **kwargs):
        if command[:3] == ["docker", "container", "inspect"]:
            return SimpleNamespace(returncode=1, stderr=b"No such container", stdout=b"")
        commands.append(command)
        assert kwargs == {"stderr": subprocess.STDOUT, "check": True, "timeout": 180}
        if failure:
            stdout.write(b"missing runtime dependency\n")
            raise subprocess.CalledProcessError(1, command)
        value = {"status": "pass", **checker.expectations(source), "isolated_new_state_only": True}
        if wrong_result:
            value["migrations"] = {}
        stdout.write(json.dumps(value).encode())

    monkeypatch.setattr(checker.subprocess, "check_output", inspect)
    monkeypatch.setattr(checker.subprocess, "run", run)
    return commands


def test_new_runtime_modules_and_migrations_come_from_frozen_inventory(frozen):
    _, source = frozen
    expected = checker.expectations(source)
    assert expected["modules"] == ["ops.runtime.future_adapter"]
    assert expected["migrations"] == {"p05_0037": "f" * 64}
    assert "ops/runtime/api_entrypoint.py" in expected["runtime_files"]


@pytest.mark.parametrize("name", ["ops/runtime/nested/adapter.py", "ops/runtime/non-importable.py"])
def test_new_unclassified_python_files_cannot_escape_import_acceptance(frozen, name):
    _, source = frozen
    source["files"][name] = "2" * 64
    with pytest.raises(RuntimeError, match="MODULE_UNCLASSIFIED"):
        checker.expectations(source)


def test_checks_exact_immutable_images_without_network_or_host_mounts(frozen, monkeypatch):
    path, source = frozen
    commands = fake_docker(monkeypatch, source)
    result = checker.check(path)
    assert len(commands) == 2
    for command in commands:
        for name, value in (("--network", "none"), ("--pull", "never"), ("--user", "10001:10001")):
            assert command[command.index(name) + 1] == value
        assert "--read-only" in command
        assert not {"--volume", "--mount", "-v", "--privileged"}.intersection(command)
        assert command[command.index("--entrypoint") + 2] == "sha256:" + "1" * 64
    assert result["status"] == "pass" and result["stateful_entrypoint_checked"] is False
    with pytest.raises(RuntimeError, match="OUTPUT_EXISTS"):
        checker.check(path)


@pytest.mark.parametrize(
    "fault,code", [("wrong_image", "INSPECT_BINDING"), ("wrong_result", "RESULT_BINDING")]
)
def test_wrong_image_or_self_reported_result_cannot_count_as_acceptance(
    frozen, monkeypatch, fault, code
):
    path, source = frozen
    fake_docker(monkeypatch, source, **{fault: True})
    with pytest.raises(RuntimeError, match=code):
        checker.check(path)
    assert not (path / "image-runtime-check.json").exists()


def test_failed_import_retains_log_and_requires_explicit_separate_attempt(frozen, monkeypatch):
    path, source = frozen
    fake_docker(monkeypatch, source, failure=True)
    with pytest.raises(subprocess.CalledProcessError):
        checker.check(path)
    assert (path / "api.runtime.log").read_text() == "missing runtime dependency\n"
    assert not (path / "image-runtime-check.json").exists()
    with pytest.raises(RuntimeError, match="OUTPUT_EXISTS"):
        checker.check(path)
    fake_docker(monkeypatch, source)
    assert checker.check(path, attempt="retry1")["status"] == "pass"
    assert (path / "api.runtime.log").read_text() == "missing runtime dependency\n"


def test_changed_build_context_refuses_docker(frozen, monkeypatch):
    path, _ = frozen
    receipt = path / "api.build-receipt.json"
    value = json.loads(receipt.read_text())
    value["context_sha256"] = "3" * 64
    receipt.write_text(json.dumps(value))
    monkeypatch.setattr(
        checker.subprocess, "check_output", lambda _: pytest.fail("Docker not allowed")
    )
    with pytest.raises(RuntimeError, match="BUILD_BINDING"):
        checker.check(path)


def test_missing_schema_or_stateful_entrypoint_refuses(frozen):
    _, source = frozen
    source["files"].pop("apps/api/openapi-current.json")
    with pytest.raises(RuntimeError, match="OPENAPI_INVENTORY"):
        checker.expectations(source)
    source["files"].pop("ops/runtime/api_entrypoint.py")
    with pytest.raises(RuntimeError, match="ENTRYPOINT_MISSING"):
        checker.expectations(source)


@pytest.mark.parametrize("foreign", [False, True])
def test_cleanup_removes_only_its_exact_failed_container(monkeypatch, foreign):
    commands = []
    name = "cpdi-offline-check-test"
    image = "sha256:" + "1" * 64

    def run(command, **kwargs):
        commands.append(command)
        if command[:3] == ["docker", "container", "inspect"]:
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(
                    [
                        {
                            "Name": "/" + name,
                            "Id": "2" * 64,
                            "Config": {
                                "Image": image,
                                "Labels": {
                                    "io.cpdi.offline-check": "foreign" if foreign else name,
                                },
                            },
                        }
                    ]
                ).encode(),
            )
        assert kwargs == {"capture_output": True, "check": True, "timeout": 15}
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(checker.subprocess, "run", run)
    if foreign:
        with pytest.raises(RuntimeError, match="CLEANUP_BINDING"):
            checker.remove_failed_container(name, image)
        assert len(commands) == 1
    else:
        checker.remove_failed_container(name, image)
        assert commands[-1] == ["docker", "container", "rm", "--force", "2" * 64]

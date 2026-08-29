"""Opt-in container smoke acceptance for the pinned Litestream wrapper."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def _run_testable_wrapper(
    tmp_path: Path,
    *,
    access_contents: str | None,
    secret_contents: str | None,
    symlink_access: bool = False,
    symlink_secret: bool = False,
) -> subprocess.CompletedProcess[str]:
    access = tmp_path / "hetzner_s3_access_key_id"
    secret = tmp_path / "hetzner_s3_secret_access_key"
    if access_contents is not None:
        access.write_text(access_contents, encoding="utf-8")
    if secret_contents is not None:
        secret.write_text(secret_contents, encoding="utf-8")
    if symlink_access:
        access.unlink(missing_ok=True)
        access.symlink_to(tmp_path / "access-target")
        (tmp_path / "access-target").write_text("a" * 32, encoding="utf-8")
    if symlink_secret:
        secret.unlink(missing_ok=True)
        secret.symlink_to(tmp_path / "secret-target")
        (tmp_path / "secret-target").write_text("s" * 32, encoding="utf-8")

    marker = tmp_path / "invoked"
    binary = tmp_path / "litestream"
    binary.write_text(f"#!/bin/sh\nprintf '%s' invoked > {marker}\n", encoding="utf-8")
    binary.chmod(0o755)
    wrapper = tmp_path / "wrapper.sh"
    wrapper_source = (ROOT / "ops/runtime/litestream_entrypoint.sh").read_text(encoding="utf-8")
    wrapper_source = wrapper_source.replace("/run/secrets/hetzner_s3_access_key_id", str(access))
    wrapper_source = wrapper_source.replace(
        "/run/secrets/hetzner_s3_secret_access_key", str(secret)
    )
    wrapper_source = wrapper_source.replace(
        'exec /usr/local/bin/litestream "$@"', f'exec "{binary}" "$@"'
    )
    wrapper.write_text(wrapper_source, encoding="utf-8")
    wrapper.chmod(0o755)
    return subprocess.run(
        ["/bin/sh", str(wrapper), "version"],
        check=False,
        capture_output=True,
        text=True,
    )


def test_litestream_wrapper_executes_only_with_two_nonempty_regular_secrets(
    tmp_path: Path,
) -> None:
    result = _run_testable_wrapper(
        tmp_path,
        access_contents="a" * 32,
        secret_contents="s" * 32,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "invoked").read_text(encoding="utf-8") == "invoked"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"access_contents": None, "secret_contents": "s" * 32},
        {"access_contents": "a" * 32, "secret_contents": ""},
        {
            "access_contents": "a" * 32,
            "secret_contents": "s" * 32,
            "symlink_access": True,
        },
        {
            "access_contents": "a" * 32,
            "secret_contents": "s" * 32,
            "symlink_secret": True,
        },
    ],
)
def test_litestream_wrapper_fails_closed_for_invalid_secret_files(
    tmp_path: Path, kwargs: dict[str, object]
) -> None:
    result = _run_testable_wrapper(tmp_path, **kwargs)
    assert result.returncode != 0
    assert not (tmp_path / "invoked").exists()
    assert "a" * 32 not in result.stderr
    assert "s" * 32 not in result.stderr


def test_litestream_image_rebuilds_the_pinned_release_with_fixed_dependencies() -> None:
    dockerfile = (ROOT / "Dockerfile.litestream").read_text(encoding="utf-8")
    assert "6d61ef5d007756d62e473daee4c760ac395a55c6" in dockerfile
    assert "aa1767997c4d3e514fab1e57bfe53f1e2f4169069732a1621792378af9f2f7ea" in dockerfile
    assert "golang:1.25.14-bookworm@sha256:" in dockerfile
    assert "golang.org/x/net@v0.56.0" in dockerfile
    assert "GOTOOLCHAIN=local" in dockerfile
    assert "CGO_ENABLED=0" in dockerfile
    assert "-modfile=litestream.security.mod" in dockerfile
    assert "libcrypto3=3.5.8-r0" in dockerfile
    assert "libssl3=3.5.8-r0" in dockerfile
    assert "COPY --from=official" not in dockerfile


@pytest.mark.skipif(
    os.environ.get("CPDI_RUN_CONTAINER_SMOKE") != "1",
    reason="set CPDI_RUN_CONTAINER_SMOKE=1 to run the Docker acceptance",
)
def test_pinned_litestream_wrapper_starts_official_binary(tmp_path: Path) -> None:
    image = "cpdi-litestream-test:r1"
    build = subprocess.run(
        ["docker", "build", "--file", "Dockerfile.litestream", "--tag", image, "."],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert build.returncode == 0, build.stderr
    access = tmp_path / "access"
    secret = tmp_path / "secret"
    access.write_text("a" * 32, encoding="utf-8")
    secret.write_text("s" * 32, encoding="utf-8")
    access.chmod(0o600)
    secret.chmod(0o600)
    run = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--mount",
            (f"type=bind,src={access},dst=/run/secrets/hetzner_s3_access_key_id,readonly"),
            "--mount",
            (f"type=bind,src={secret},dst=/run/secrets/hetzner_s3_secret_access_key,readonly"),
            "--user",
            "0:0",
            image,
            "version",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    assert "v0.5.16" in run.stdout


def test_litestream_config_uses_per_database_settings_and_environment_credentials() -> None:
    document = yaml.safe_load((ROOT / "ops/litestream/litestream.yml").read_text(encoding="utf-8"))
    assert document["sync-interval"] == "1s"
    assert "checkpoint-interval" not in document
    assert "busy-timeout" not in document
    assert len(document["dbs"]) == 4
    for database in document["dbs"]:
        assert database["checkpoint-interval"] == "1m"
        assert database["busy-timeout"] == "10s"
        assert "access-key-id" not in database["replica"]
        assert "secret-access-key" not in database["replica"]

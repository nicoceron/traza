"""Contract suite shared conceptually by local and PyArrow object stores."""

from __future__ import annotations

from pathlib import Path

import pyarrow.fs as pafs
import pytest

from cpdi_config import StorageSettings
from cpdi_contracts import DependencyUnavailable, IntegrityFailure, ObjectKey, ObjectMetadata
from cpdi_object_store import (
    LocalFilesystemObjectStore,
    PyArrowS3ObjectStore,
    geoparquet_key,
    lake_data_prefix,
    raw_body_key,
    raw_http_key,
    release_evidence_key,
    report_artifact_key,
    scan_manifest_key,
    search_snapshot_prefix,
    source_manifest_key,
)

SHA256 = "0" * 64


def _write(path: Path, value: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value)
    return path


@pytest.fixture(params=["local", "pyarrow"])
def store(request: pytest.FixtureRequest, tmp_path: Path):
    if request.param == "local":
        return LocalFilesystemObjectStore(tmp_path / "objects", bucket="test")
    secret_access = _write(tmp_path / "access", b"access")
    secret_key = _write(tmp_path / "secret", b"secret")
    bucket_root = tmp_path / "arrow"
    (bucket_root / "test").mkdir(parents=True)
    filesystem = pafs.SubTreeFileSystem(str(bucket_root), pafs.LocalFileSystem())
    settings = StorageSettings(
        endpoint="https://objects.example.test",
        region="test-1",
        bucket="test",
        access_key_id_file=secret_access,
        secret_access_key_file=secret_key,
        local_spool_dir=tmp_path / "spool",
    )
    return PyArrowS3ObjectStore(settings, production=False, filesystem=filesystem)


def test_put_read_stat_list_download_and_idempotency(store, tmp_path: Path) -> None:
    source = _write(tmp_path / "source.bin", b"immutable public data")
    key = ObjectKey("raw/source/asset/body.bin")
    metadata = ObjectMetadata(content_type="application/octet-stream")
    first = store.put_file(source, key, metadata)
    second = store.put_file(source, key, metadata)
    assert second.sha256 == first.sha256
    assert second.size_bytes == first.size_bytes
    with store.open_reader(first) as reader:
        assert reader.read() == b"immutable public data"
    assert store.exists(key)
    assert store.stat(key).sha256 in {None, first.sha256}
    assert [item.key for item in store.list_prefix("raw/")] == [key]
    destination = store.download(first, tmp_path / "downloads" / "copy.bin")
    assert destination.read_bytes() == b"immutable public data"


def test_immutable_conflict_is_rejected(store, tmp_path: Path) -> None:
    key = ObjectKey("raw/source/asset/body.bin")
    store.put_file(_write(tmp_path / "one", b"one"), key, ObjectMetadata())
    with pytest.raises(IntegrityFailure) as captured:
        store.put_file(_write(tmp_path / "two", b"two"), key, ObjectMetadata())
    assert captured.value.to_error_detail().code == "IMMUTABLE_OBJECT_CONFLICT"
    with store.open_reader(store.put_file(tmp_path / "one", key, ObjectMetadata())) as reader:
        assert reader.read() == b"one"


def test_reader_detects_tampering_local(tmp_path: Path) -> None:
    store = LocalFilesystemObjectStore(tmp_path / "objects", bucket="test")
    ref = store.put_file(
        _write(tmp_path / "source", b"original"),
        ObjectKey("raw/a/body"),
        ObjectMetadata(),
    )
    (tmp_path / "objects" / "test" / "raw" / "a" / "body").write_bytes(b"tampered")
    with pytest.raises(IntegrityFailure, match="hash or size mismatch"):
        store.open_reader(ref)


def test_only_staging_prefix_can_be_deleted(store, tmp_path: Path) -> None:
    staging = ObjectKey("staging/test/artifact")
    immutable = ObjectKey("raw/test/artifact")
    source = _write(tmp_path / "source", b"data")
    store.put_file(source, staging, ObjectMetadata())
    store.put_file(source, immutable, ObjectMetadata())
    assert store.delete_staging("staging/test/") == 1
    assert not store.exists(staging)
    assert store.exists(immutable)
    with pytest.raises(ValueError, match="NON_STAGING_DELETE_FORBIDDEN"):
        store.delete_staging("raw/test/")


def test_local_store_rejects_symlink_escape(tmp_path: Path) -> None:
    store = LocalFilesystemObjectStore(tmp_path / "objects", bucket="test")
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "objects" / "test" / "raw").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="OBJECT_KEY_ESCAPES_BUCKET"):
        store.put_file(
            _write(tmp_path / "source", b"data"),
            ObjectKey("raw/escape"),
            ObjectMetadata(),
        )


def test_health_check_is_safe(store) -> None:
    check = store.check()
    assert check.name.startswith("object-store-")
    assert check.status == "ok"
    assert check.safe_code is None


def test_prefix_constructors_are_canonical_and_escape_external_ids() -> None:
    assert raw_body_key("socrata", "abcd-1234", SHA256).root.endswith(f"/{SHA256}.body")
    assert raw_http_key("socrata", "a/b", SHA256).root == (f"raw/socrata/a%2Fb/{SHA256}.http.json")
    assert source_manifest_key("s", "a", "r").root == "manifests/source/s/a/r.json"
    assert scan_manifest_key("s", "run").root == "manifests/scans/s/run.json"
    assert lake_data_prefix("gold", "department_profile") == "lake/gold/department_profile/"
    assert geoparquet_key("d", "r", "p").root == "geoparquet/d/r/p.parquet"
    assert search_snapshot_prefix("docs", "v1") == "search/docs/v1/"
    assert report_artifact_key("report", "pdf", SHA256).root == f"reports/report/pdf/{SHA256}"
    assert release_evidence_key("r1", "manifest.json").root == ("release-evidence/r1/manifest.json")
    with pytest.raises(ValueError, match="LAKE_IDENTIFIER_INVALID"):
        lake_data_prefix("gold;drop", "x")


def test_s3_initialization_error_never_exposes_credentials(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    access_value = "access-key-must-not-leak"
    secret_value = "secret-key-must-not-leak"
    settings = StorageSettings(
        endpoint="https://objects.example.test",
        region="test-1",
        bucket="test",
        access_key_id_file=_write(tmp_path / "access", access_value.encode()),
        secret_access_key_file=_write(tmp_path / "secret", secret_value.encode()),
        local_spool_dir=tmp_path / "spool",
    )

    def fail(**_kwargs):
        raise RuntimeError(f"failed with {access_value} and {secret_value}")

    monkeypatch.setattr(pafs, "S3FileSystem", fail)
    client = PyArrowS3ObjectStore(settings)
    with pytest.raises(DependencyUnavailable) as captured:
        client.exists(ObjectKey("raw/test"))
    assert access_value not in str(captured.value)
    assert secret_value not in str(captured.value)
    assert captured.value.__cause__ is None

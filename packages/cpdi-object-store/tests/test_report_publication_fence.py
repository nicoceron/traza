"""Shared permanent filesystem fence: actual process exclusion and alias rejection."""

import hashlib
import multiprocessing
from pathlib import Path

import pytest

from cpdi_contracts import DependencyUnavailable, IntegrityFailure
from cpdi_object_store import (
    LocalFilesystemObjectStore,
    ReportArtifactPurgeStore,
    ReportPublicationFence,
)


def attempt(root, output):
    try:
        with ReportPublicationFence(Path(root)).hold(["report-a"]):
            output.put("acquired")
    except Exception as error:
        output.put(error.to_error_detail().code)


def test_real_process_exclusion_permanent_inode_and_later_acquisition(tmp_path):
    root = tmp_path / "report-locks"
    fence = ReportPublicationFence(root)
    context = multiprocessing.get_context("spawn")
    output = context.Queue()
    with fence.hold(["report-a"]):
        process = context.Process(target=attempt, args=(str(root), output))
        process.start()
        assert output.get(timeout=10) == "REPORT_PUBLICATION_BUSY"
        process.join(5)
        assert process.exitcode == 0
        path = root / (hashlib.sha256(b"report-a").hexdigest() + ".lock")
        identity = path.stat().st_ino
    with ReportPublicationFence(root).hold(["report-a"]):
        assert path.stat().st_ino == identity
    assert path.exists()
    output.close()


def test_symlink_root_or_lock_and_replaced_directory_refuse(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    with pytest.raises(DependencyUnavailable):
        ReportPublicationFence(alias)
    fence = ReportPublicationFence(real)
    lock = real / (hashlib.sha256(b"report-a").hexdigest() + ".lock")
    target = tmp_path / "target"
    target.write_bytes(b"")
    lock.symlink_to(target)
    with pytest.raises(OSError):
        with fence.hold(["report-a"]):
            pytest.fail("symlink lock admitted")
    moved = tmp_path / "moved"
    real.rename(moved)
    real.mkdir()
    with pytest.raises(IntegrityFailure, match="directory changed"):
        with fence.hold(["report-a"]):
            pytest.fail("replaced directory admitted")


def test_report_removal_requires_exact_explicit_prefix_and_same_serving_store(tmp_path):
    normal = LocalFilesystemObjectStore(tmp_path / "one")
    with pytest.raises(DependencyUnavailable):
        ReportArtifactPurgeStore(normal)
    with pytest.raises(DependencyUnavailable):
        ReportArtifactPurgeStore(
            LocalFilesystemObjectStore(
                tmp_path / "one", purgeable_prefixes=("reports/", "tenant-documents/")
            )
        )
    purge = ReportArtifactPurgeStore(
        LocalFilesystemObjectStore(tmp_path / "one", purgeable_prefixes=("reports/",))
    )
    purge.require_same_store(normal)
    with pytest.raises(DependencyUnavailable):
        purge.require_same_store(LocalFilesystemObjectStore(tmp_path / "other"))

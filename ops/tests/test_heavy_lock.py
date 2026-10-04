"""The node-wide heavy-job lock shared by the geographic and retained-table refreshes."""

from __future__ import annotations

import fcntl
import os

import pytest
from ops.runtime import geo_city
from ops.runtime.heavy_lock import configured_lock, configured_wait, heavy_job_lock

from cpdi_contracts import ContractViolation


def test_lock_is_exclusive_and_waits_only_as_long_as_allowed(tmp_path):
    path = tmp_path / "locks" / "heavy-jobs.lock"
    now = [0.0]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    with heavy_job_lock(path, wait_seconds=0):
        with pytest.raises(ContractViolation) as busy:
            with heavy_job_lock(path, wait_seconds=40, clock=lambda: now[0], sleep=sleep):
                pass
    assert busy.value.to_error_detail().code == "HEAVY_JOB_BUSY"
    assert sleeps == [15.0, 15.0, 10.0]
    with heavy_job_lock(path, wait_seconds=0):
        descriptor = os.open(path, os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(descriptor)


def test_no_configured_lock_means_no_lock(monkeypatch):
    monkeypatch.delenv("CPDI_HEAVY_JOB_LOCK", raising=False)
    assert configured_lock() is None
    with heavy_job_lock(None, wait_seconds=0):
        pass
    monkeypatch.setenv("CPDI_HEAVY_JOB_LOCK", "relative.lock")
    with pytest.raises(ContractViolation):
        configured_lock()
    monkeypatch.setenv("CPDI_HEAVY_JOB_LOCK_WAIT_SECONDS", "x")
    with pytest.raises(ContractViolation):
        configured_wait(0)


def test_geo_refresh_is_rejected_while_another_heavy_job_runs(tmp_path, monkeypatch, capsys):
    path = tmp_path / "heavy.lock"
    monkeypatch.setenv("CPDI_HEAVY_JOB_LOCK", str(path))
    monkeypatch.delenv("CPDI_HEAVY_JOB_LOCK_WAIT_SECONDS", raising=False)
    with heavy_job_lock(path, wait_seconds=0):
        code = geo_city.main(["derive", "--root", str(tmp_path / "geo")])
    assert code == 2
    assert '"HEAVY_JOB_BUSY"' in capsys.readouterr().out

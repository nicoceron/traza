"""One heavy data job at a time on the data node.

The geographic layer refresh and the retained-table refresh each build with a
DuckDB budget of about 1.5 GiB inside a 3-4 GiB container on a 7 GiB node
shared with the live cluster. They take this node-wide lock on the data volume
(``CPDI_HEAVY_JOB_LOCK``, normally ``/srv/cpdi/work/locks/heavy-jobs.lock``) so
they never overlap. Without the variable no lock is taken (tests, local runs).
"""

from __future__ import annotations

import fcntl
import os
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from cpdi_contracts import ContractViolation

ENVIRONMENT = "CPDI_HEAVY_JOB_LOCK"
WAIT_ENVIRONMENT = "CPDI_HEAVY_JOB_LOCK_WAIT_SECONDS"
POLL_SECONDS = 15.0


def configured_lock() -> Path | None:
    value = os.environ.get(ENVIRONMENT)
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        raise ContractViolation(
            "Heavy-job lock path must be absolute.", code="HEAVY_JOB_LOCK_INVALID"
        )
    return path


def configured_wait(default: int) -> int:
    value = os.environ.get(WAIT_ENVIRONMENT)
    if value is None:
        return default
    if not value.isdigit() or int(value) > 6 * 3600:
        raise ContractViolation("Heavy-job lock wait is invalid.", code="HEAVY_JOB_LOCK_INVALID")
    return int(value)


@contextmanager
def heavy_job_lock(
    path: Path | None,
    *,
    wait_seconds: int,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[None]:
    """Hold the node-wide heavy-job lock, waiting up to ``wait_seconds`` for it."""

    if path is None:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o660)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ContractViolation("Heavy-job lock is not a file.", code="HEAVY_JOB_LOCK_INVALID")
        deadline = clock() + wait_seconds
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                remaining = deadline - clock()
                if remaining <= 0:
                    raise ContractViolation(
                        "Another heavy data job holds the node lock.", code="HEAVY_JOB_BUSY"
                    ) from None
                sleep(min(POLL_SECONDS, remaining))
        yield
    finally:
        os.close(descriptor)

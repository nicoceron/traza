"""Bounded health caching with fake clocks and explicitly released worker threads."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cpdi_api import StaticHealthService, build_runtime_services, runtime as api_runtime
from cpdi_api.activation import ActivationConfig
from cpdi_api.runtime import IntegrityContributor, RefreshingContributor
from cpdi_contracts import DependencyCheck

NOW = datetime(2026, 9, 7, 12, tzinfo=UTC)
WAIT_LIMIT = 5.0  # Deadlock guard only; elapsed real time never determines health assertions.


class Clock:
    age = 0.0

    def monotonic(self) -> float:
        return 1000.0 + self.age

    def now_utc(self) -> datetime:
        return NOW + timedelta(seconds=self.age)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    result = Clock()

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return result.now_utc()

    monkeypatch.setattr(api_runtime, "datetime", FixedDatetime)
    return result


class Workers:
    """Join complete refresh targets, including cache publication and lock cleanup."""

    def __init__(self) -> None:
        self.threads: list[threading.Thread] = []
        self.releases: list[threading.Event] = []
        self.errors: list[BaseException] = []

    def thread(self, *, target: Callable, name: str, daemon: bool = True) -> threading.Thread:
        def run() -> None:
            try:
                target()
            except BaseException as error:
                self.errors.append(error)

        worker = threading.Thread(target=run, name=name, daemon=daemon)
        self.threads.append(worker)
        return worker

    def join(self) -> None:
        for worker in self.threads:
            worker.join(timeout=WAIT_LIMIT)
            assert not worker.is_alive(), "health worker did not finish after release"
        assert not self.errors, "health worker let an exception escape"


@pytest.fixture
def workers(monkeypatch: pytest.MonkeyPatch) -> Iterator[Workers]:
    result = Workers()
    # Replace only the runtime's threading reference; pytest and other tests keep real threads.
    monkeypatch.setattr(
        api_runtime, "threading", SimpleNamespace(Lock=threading.Lock, Thread=result.thread)
    )
    try:
        yield result
    finally:
        for release in result.releases:
            release.set()
        result.join()


class Delegate:
    name = "application_state"
    critical_for_startup = True
    critical_for_readiness = True

    def __init__(self, clock: Clock, workers: Workers, *, block_call: int | None = None) -> None:
        self.clock = clock
        self.block_call = block_call
        self.calls = 0
        self.started = threading.Event()
        self.release = threading.Event()
        workers.releases.append(self.release)
        self.failures: dict[int, Exception] = {}
        self.lock = threading.Lock()

    def check(self) -> DependencyCheck:
        with self.lock:
            self.calls += 1
            call = self.calls
        if call == self.block_call:
            self.started.set()
            assert self.release.wait(WAIT_LIMIT), "test did not release the health check"
        if call in self.failures:
            raise self.failures[call]
        return DependencyCheck(name=self.name, status="ok", checked_at=self.clock.now_utc())


@pytest.mark.parametrize("interval", [0.0, -1.0, float("nan"), float("inf"), -float("inf")])
def test_invalid_refresh_intervals_are_rejected(interval: float) -> None:
    with pytest.raises(ValueError, match="HEALTH_REFRESH_INTERVAL_INVALID"):
        RefreshingContributor(Mock(), refresh_interval_seconds=interval)


@pytest.mark.parametrize("maximum", [0.0, -1.0, 29.999, float("nan"), float("inf"), -float("inf")])
def test_invalid_max_staleness_is_rejected(maximum: float) -> None:
    with pytest.raises(ValueError, match="HEALTH_MAX_STALENESS_INVALID"):
        RefreshingContributor(Mock(), max_staleness_seconds=maximum)


def test_defaults_cache_for_30_seconds_and_expire_at_60_with_one_stuck_worker(
    clock: Clock, workers: Workers
) -> None:
    delegate = Delegate(clock, workers, block_call=2)
    contributor = RefreshingContributor(delegate, monotonic=clock.monotonic)
    assert contributor.prime() is contributor
    assert contributor.name == delegate.name
    assert contributor.critical_for_startup is True
    assert contributor.critical_for_readiness is True
    initial = contributor.check()
    for age in (0.0, 1.0, 29.999):
        clock.age = age
        assert contributor.check() == initial
    assert delegate.calls == 1
    assert not workers.threads

    clock.age = 30.0
    assert contributor.check() == initial
    assert delegate.started.wait(WAIT_LIMIT)
    clock.age = 59.999
    for _ in range(12):
        assert contributor.check() == initial
    assert delegate.calls == 2
    assert len(workers.threads) == 1

    health = StaticHealthService("refresh-test", clock, (contributor,))
    for age in (60.0, 90.0, 3600.0):
        clock.age = age
        stale = contributor.check()
        assert stale.name == delegate.name
        assert stale.status == "unavailable"
        assert stale.safe_code == "HEALTH_CHECK_STALE"
        assert stale.checked_at == initial.checked_at
        assert health.readiness().ready is False
        assert health.readiness().safe_codes == ["HEALTH_CHECK_STALE"]
        assert health.startup().status == "failed"
    assert delegate.calls == 2
    assert len(workers.threads) == 1

    delegate.release.set()
    workers.join()
    recovered = contributor.check()
    assert recovered.status == "ok"
    assert recovered.checked_at == clock.now_utc()
    clock.age = 3629.999
    assert contributor.check() == recovered
    assert delegate.calls == 2  # Freshness starts at completion, even after a long check.
    clock.age = 3630.0
    contributor.check()
    workers.join()
    assert delegate.calls == 3
    assert len(workers.threads) == 2


@pytest.mark.parametrize("maximum", [10.0, 20.0])
def test_custom_max_staleness_including_equal_interval(
    maximum: float, clock: Clock, workers: Workers
) -> None:
    delegate = Delegate(clock, workers, block_call=2)
    contributor = RefreshingContributor(
        delegate,
        refresh_interval_seconds=10.0,
        max_staleness_seconds=maximum,
        monotonic=clock.monotonic,
    ).prime()
    clock.age = 9.999
    assert contributor.check().status == "ok"
    assert delegate.calls == 1
    clock.age = 10.0
    result = contributor.check()
    assert delegate.started.wait(WAIT_LIMIT)
    assert result.status == ("unavailable" if maximum == 10.0 else "ok")
    clock.age = maximum
    assert contributor.check().safe_code == "HEALTH_CHECK_STALE"
    assert delegate.calls == 2
    assert len(workers.threads) == 1


def test_unprimed_checks_and_prime_do_not_duplicate_running_refresh(
    clock: Clock, workers: Workers
) -> None:
    delegate = Delegate(clock, workers, block_call=1)
    contributor = RefreshingContributor(delegate, monotonic=clock.monotonic)
    pending = contributor.check()
    assert pending.status == "unavailable"
    assert pending.safe_code == "HEALTH_CHECK_PENDING"
    assert delegate.started.wait(WAIT_LIMIT)
    for _ in range(12):
        assert contributor.check().safe_code == "HEALTH_CHECK_PENDING"
        assert contributor.prime() is contributor
    assert delegate.calls == 1
    assert len(workers.threads) == 1
    delegate.release.set()
    workers.join()
    assert contributor.check().status == "ok"
    assert delegate.calls == 1


def test_concurrent_prime_and_check_share_the_initial_check(clock: Clock, workers: Workers) -> None:
    delegate = Delegate(clock, workers, block_call=1)
    contributor = RefreshingContributor(delegate, monotonic=clock.monotonic)
    workers.thread(target=contributor.prime, name="test-prime").start()
    assert delegate.started.wait(WAIT_LIMIT)
    assert contributor.prime() is contributor
    assert contributor.check().safe_code == "HEALTH_CHECK_PENDING"
    assert delegate.calls == 1
    assert len(workers.threads) == 1
    delegate.release.set()
    workers.join()
    assert contributor.check().status == "ok"


@pytest.mark.parametrize("fail_on", [1, 2], ids=["prime", "background"])
def test_exception_is_fresh_unavailable_and_recovers_on_next_refresh(
    fail_on: int, clock: Clock, workers: Workers, capsys: pytest.CaptureFixture
) -> None:
    delegate = Delegate(clock, workers)
    private_text = "synthetic-sensitive-query-detail"
    delegate.failures[fail_on] = RuntimeError(private_text)
    contributor = RefreshingContributor(delegate, monotonic=clock.monotonic).prime()
    if fail_on == 2:
        clock.age = 30.0
        contributor.check()
        workers.join()
    failed_at = clock.age
    failed = contributor.check()
    assert failed.name == delegate.name
    assert failed.status == "unavailable"
    assert failed.safe_code == "HEALTH_CHECK_FAILED"
    assert failed.checked_at == clock.now_utc()
    assert private_text not in failed.model_dump_json()
    clock.age = failed_at + 29.999
    assert contributor.check() == failed
    assert delegate.calls == fail_on
    clock.age = failed_at + 30.0
    contributor.check()
    workers.join()
    recovered = contributor.check()
    assert recovered.status == "ok"
    assert recovered.safe_code is None
    assert recovered.checked_at == clock.now_utc()
    assert delegate.calls == fail_on + 1
    captured = capsys.readouterr()
    assert private_text not in captured.out + captured.err


@pytest.mark.parametrize("primed", [True, False], ids=["primed", "unprimed"])
def test_thread_start_failure_is_reported_and_allows_retry(
    primed: bool, clock: Clock, workers: Workers, monkeypatch: pytest.MonkeyPatch
) -> None:
    delegate = Delegate(clock, workers)
    contributor = RefreshingContributor(delegate, monotonic=clock.monotonic)
    if primed:
        contributor.prime()
    start = Mock(side_effect=RuntimeError("synthetic-thread-start-detail"))
    monkeypatch.setattr(
        api_runtime.threading, "Thread", Mock(return_value=SimpleNamespace(start=start))
    )
    clock.age = 30.0
    failed = contributor.check()
    assert failed.status == "unavailable"
    assert failed.safe_code == "HEALTH_CHECK_FAILED"
    assert failed.checked_at == clock.now_utc()
    assert "synthetic-thread-start-detail" not in failed.model_dump_json()
    assert delegate.calls == int(primed)
    assert contributor.check() == failed
    start.assert_called_once_with()

    monkeypatch.setattr(api_runtime.threading, "Thread", workers.thread)
    clock.age = 60.0
    contributor.check()
    workers.join()
    assert contributor.check().status == "ok"
    assert delegate.calls == int(primed) + 1


@pytest.mark.parametrize("failed_state", [None, "application_state", "catalog_state"])
def test_actual_runtime_primes_both_integrity_wrappers_and_reuses_cached_checks(
    failed_state: str | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    workers: Workers,
) -> None:
    # Exercise the real composition function with isolated state/bootstrap adapters.
    # No SQLite, registry contents, credentials, or external services are opened.
    states = {
        name: Mock(
            spec=["initialize", "integrity_check"],
            integrity_check=Mock(
                return_value=SimpleNamespace(status="fail" if name == failed_state else "pass")
            ),
        )
        for name in ("application_state", "catalog_state")
    }
    monkeypatch.setattr(
        api_runtime, "SQLiteApplicationState", Mock(return_value=states["application_state"])
    )
    monkeypatch.setattr(
        api_runtime, "SQLiteCatalogState", Mock(return_value=states["catalog_state"])
    )
    monkeypatch.setattr(api_runtime, "RuntimeClock", lambda: clock)
    monkeypatch.setattr(api_runtime, "_bootstrap_application_state", Mock())
    monkeypatch.setattr(api_runtime, "_backfill_review_queue", Mock())
    monkeypatch.setattr(api_runtime, "_purge_expired_drafts", Mock())
    monkeypatch.setattr(api_runtime, "_seed_materialized_registry", Mock(return_value=0))
    monkeypatch.setattr(api_runtime, "_seed_socrata_public_metadata_registry", Mock(return_value=0))
    monkeypatch.setattr(
        api_runtime,
        "_reconcile_legacy_socrata_catalog_aliases",
        Mock(return_value={"superseded": 0, "missing": 0}),
    )
    monkeypatch.setattr(api_runtime, "_seed_external_metadata_manifest", Mock(return_value={}))
    monkeypatch.setattr(
        api_runtime, "load_activation_config", lambda release: ActivationConfig.disabled(release)
    )
    monkeypatch.setenv("CPDI_BOOTSTRAP_API_TOKEN_FILE", str(tmp_path / "unused-token"))
    monkeypatch.setenv("CPDI_MATERIALIZED_REGISTRY_PATH", __file__)
    monkeypatch.setenv("CPDI_SOCRATA_PUBLIC_METADATA_MANIFEST_PATH", "")
    monkeypatch.setenv("CPDI_EXTERNAL_METADATA_MANIFEST_PATH", "")
    wrappers: list[RefreshingContributor] = []

    class RecordedRefreshingContributor(RefreshingContributor):
        def __init__(self, delegate, **kwargs) -> None:
            super().__init__(delegate, monotonic=clock.monotonic, **kwargs)
            if isinstance(delegate, IntegrityContributor):
                wrappers.append(self)

    monkeypatch.setattr(api_runtime, "RefreshingContributor", RecordedRefreshingContributor)
    settings = SimpleNamespace(
        app_db_path=tmp_path / "unused-app.sqlite",
        catalog_db_path=tmp_path / "unused-catalog.sqlite",
        app_token_pepper_file=tmp_path / "unused-pepper",
        common=SimpleNamespace(
            environment="test",
            state_dir=tmp_path,
            work_dir=tmp_path / "work",
            release_id="health-test",
        ),
        agent_enabled=False,
    )
    services = build_runtime_services(settings, Mock())
    assert {item.name for item in wrappers} == set(states)
    assert len(wrappers) == 2
    for state in states.values():
        state.initialize.assert_called_once_with()
        state.integrity_check.assert_called_once_with()  # Primed before the first probe.
    assert all(item.critical_for_startup and item.critical_for_readiness for item in wrappers)
    for _ in range(3):
        ready = services.health.readiness()
        assert ready.ready is (failed_state is None)
        assert ready.safe_codes == ([] if failed_state is None else ["STATE_INTEGRITY_FAILED"])
        assert services.health.startup().status == ("ready" if failed_state is None else "failed")
        details = {item.name: item for item in services.health.details().dependencies}
        for name in states:
            assert details[name].status == ("unavailable" if name == failed_state else "ok")
    for state in states.values():
        state.integrity_check.assert_called_once_with()
    assert not workers.threads

"""CPU compatibility and lazy-import proofs for the optional Lance runtime."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import cpdi_search.lance_runtime as runtime
from cpdi_contracts import DependencyUnavailable


def test_non_avx2_linux_x86_is_rejected_before_native_import() -> None:
    assert (
        runtime.lance_cpu_supported(
            machine="x86_64",
            system="Linux",
            cpuinfo="flags : sse4_1 sse4_2 avx xsave",
        )
        is False
    )
    assert (
        runtime.lance_cpu_supported(
            machine="x86_64",
            system="Linux",
            cpuinfo="flags : sse4_2 avx avx2 fma",
        )
        is True
    )


def test_non_x86_platform_keeps_lance_runtime_dispatch() -> None:
    assert runtime.lance_cpu_supported(machine="aarch64", system="Linux", cpuinfo="") is True


def test_cpu_guard_fails_closed_with_safe_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "lance_cpu_supported", lambda: False)
    with pytest.raises(DependencyUnavailable, match="requires AVX2"):
        runtime.require_lance_cpu()


def test_lance_proxy_does_not_import_until_used(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_load() -> SimpleNamespace:
        calls.append("load")
        return SimpleNamespace(__version__="test")

    monkeypatch.setattr(runtime, "load_lance", fake_load)
    proxy = runtime._LazyLance()
    assert calls == []
    assert proxy.__version__ == "test"
    assert calls == ["load"]

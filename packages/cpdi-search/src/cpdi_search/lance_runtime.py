"""Lazy, CPU-safe access to the optional Lance native runtime."""

from __future__ import annotations

import platform
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from typing import Any

from cpdi_contracts import DependencyUnavailable


def _linux_cpu_flags(cpuinfo: str) -> frozenset[str]:
    for line in cpuinfo.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip().casefold() in {"flags", "features"}:
            return frozenset(value.casefold().split())
    return frozenset()


def lance_cpu_supported(
    *,
    machine: str | None = None,
    system: str | None = None,
    cpuinfo: str | None = None,
) -> bool:
    """Return whether the published Lance wheel is safe to import here.

    The current Linux x86_64 wheel executes AVX2 instructions while importing.
    Other platforms retain Lance's own compatibility behavior.
    """

    architecture = (machine or platform.machine()).casefold()
    operating_system = (system or platform.system()).casefold()
    if operating_system != "linux" or architecture not in {"amd64", "x86_64"}:
        return True
    if cpuinfo is None:
        try:
            cpuinfo = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
    return "avx2" in _linux_cpu_flags(cpuinfo)


def require_lance_cpu() -> None:
    if not lance_cpu_supported():
        raise DependencyUnavailable(
            "Lance search is unavailable on this CPU; the installed wheel requires AVX2.",
            code="LANCE_CPU_UNSUPPORTED",
        )


@lru_cache(maxsize=1)
def load_lance() -> Any:
    require_lance_cpu()
    return import_module("lance")


class _LazyLance:
    def __getattr__(self, name: str) -> Any:
        return getattr(load_lance(), name)


lance = _LazyLance()


def match_query(*args: Any, **kwargs: Any) -> Any:
    load_lance()
    return import_module("lance.query").MatchQuery(*args, **kwargs)


__all__ = ["lance", "lance_cpu_supported", "load_lance", "match_query", "require_lance_cpu"]

"""Bounded production HTTP load acceptance with secret-free receipts."""

from __future__ import annotations

import argparse
import ipaddress
import json
import math
import re
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_MAX_CONCURRENCY = 50
_MAX_SCENARIOS = 50
_MAX_REQUESTS_PER_SCENARIO = 10_000
_MAX_TOTAL_REQUESTS = 20_000
_MAX_RESPONSE_BYTES = 2_000_000
_FORBIDDEN_KEY_MARKERS = (
    "password",
    "secret",
    "token",
    "credential",
    "private_key",
    "api_key",
    "access_key",
    "authorization",
    "bearer",
)
_PLAN_FIELDS = {
    "schema_version",
    "base_url",
    "concurrency",
    "timeout_seconds",
    "profile",
    "scenarios",
}
_LAN_NETWORKS = tuple(
    ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_PROFILE_STRING_FIELDS = ("release_id", "region", "instance_type")
_PROFILE_COUNT_FIELDS = (
    "cpu_count",
    "memory_bytes",
    "catalog_asset_count",
    "materialized_dataset_count",
    "data_volume_bytes",
)
_PROFILE_COST_FIELDS = ("estimated_monthly_cost_usd", "load_test_cost_usd")
_PROFILE_FIELDS = {
    *_PROFILE_STRING_FIELDS,
    *_PROFILE_COUNT_FIELDS,
    *_PROFILE_COST_FIELDS,
    "cache_state",
}
_SCENARIO_FIELDS = {
    "scenario_id",
    "method",
    "path",
    "auth",
    "request_count",
    "expected_statuses",
    "max_p95_ms",
    "max_error_rate",
    "body",
}
_ALLOWED_LOAD_ROUTES = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/health/(?:live|ready|startup)$",
        r"^/v1/catalog/assets(?:/[^/]+(?:/revisions)?)?$",
        r"^/v1/catalog/coverage$",
        r"^/v1/search/documents$",
        r"^/v1/geographies$",
        r"^/v1/geographies/[^/]+/profile$",
        r"^/v1/entities$",
        r"^/v1/entities/[^/]+(?:/relationships)?$",
        r"^/v1/metrics$",
        r"^/v1/metrics/[^/]+:run$",
        r"^/v1/query$",
        r"^/v1/reports$",
        r"^/v1/reports/[^/]+$",
        r"^/v1/geo/catalog$",
        r"^/v1/geo/layers/[a-z0-9-]+/(?:selection|hexbins)$",
        r"^/api/cpdi-geo$",
    )
)


class LoadAcceptanceError(ValueError):
    """The operator plan or credential file is unsafe or malformed."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        del req, fp, code, msg, headers, newurl
        return None


def _reject_secret_fields(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if any(marker in str(key).casefold() for marker in _FORBIDDEN_KEY_MARKERS):
                raise LoadAcceptanceError("LOAD_PLAN_SECRET_FIELD_FORBIDDEN")
            _reject_secret_fields(child)
    elif isinstance(value, list):
        for child in value:
            _reject_secret_fields(child)


def _read_token(path: Path | None) -> str | None:
    if path is None:
        return None
    if not path.is_absolute() or path.is_symlink():
        raise LoadAcceptanceError("LOAD_TOKEN_FILE_INVALID")
    try:
        details = path.stat()
        token = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        raise LoadAcceptanceError("LOAD_TOKEN_FILE_INVALID") from None
    if not stat.S_ISREG(details.st_mode) or details.st_mode & 0o077 or not token:
        raise LoadAcceptanceError("LOAD_TOKEN_FILE_INVALID")
    return token


def load_plan(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise LoadAcceptanceError("LOAD_PLAN_INVALID") from None
    if not isinstance(document, dict) or document.get("schema_version") != "1.0":
        raise LoadAcceptanceError("LOAD_PLAN_INVALID")
    _reject_secret_fields(document)
    if set(document) not in (_PLAN_FIELDS, _PLAN_FIELDS | {"environment"}):
        raise LoadAcceptanceError("LOAD_PLAN_INVALID")
    environment = document.get("environment", "production")
    if environment not in {"production", "lan_pilot"}:
        raise LoadAcceptanceError("LOAD_ENVIRONMENT_INVALID")
    parsed = urllib.parse.urlsplit(str(document.get("base_url", "")))
    hostname = (parsed.hostname or "").casefold()
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        direct_ip = False
    else:
        direct_ip = True
    valid_origin = (
        parsed.scheme in {"http", "https"}
        and direct_ip
        and any(address in network for network in _LAN_NETWORKS)
        if environment == "lan_pilot"
        else parsed.scheme == "https"
        and not direct_ip
        and hostname != "localhost"
        and not hostname.endswith((".localhost", ".local", ".internal"))
    )
    if (
        not valid_origin
        or not parsed.hostname
        or hostname.endswith(".invalid")
        or "example" in hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise LoadAcceptanceError("LOAD_BASE_URL_INVALID")
    concurrency = document.get("concurrency")
    timeout_seconds = document.get("timeout_seconds")
    profile = document.get("profile")
    scenarios = document.get("scenarios")
    if (
        not isinstance(concurrency, int)
        or isinstance(concurrency, bool)
        or not 1 <= concurrency <= _MAX_CONCURRENCY
        or not isinstance(timeout_seconds, (int, float))
        or isinstance(timeout_seconds, bool)
        or not math.isfinite(timeout_seconds)
        or not 0 < timeout_seconds <= 120
        or not isinstance(scenarios, list)
        or not scenarios
        or len(scenarios) > _MAX_SCENARIOS
        or not isinstance(profile, dict)
    ):
        raise LoadAcceptanceError("LOAD_PLAN_INVALID")
    if set(profile) != _PROFILE_FIELDS:
        raise LoadAcceptanceError("LOAD_PROFILE_INVALID")
    if any(
        not isinstance(profile.get(name), str) or not profile[name].strip()
        for name in _PROFILE_STRING_FIELDS
    ):
        raise LoadAcceptanceError("LOAD_PROFILE_INVALID")
    if profile.get("cache_state") not in {"cold", "warm", "mixed"}:
        raise LoadAcceptanceError("LOAD_PROFILE_INVALID")
    for name in _PROFILE_COUNT_FIELDS:
        value = profile.get(name)
        if (
            value is None
            and environment == "lan_pilot"
            and name not in {"cpu_count", "memory_bytes"}
        ):
            continue
        minimum = 1 if name in {"cpu_count", "memory_bytes"} else 0
        if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
            raise LoadAcceptanceError("LOAD_PROFILE_INVALID")
    for name in _PROFILE_COST_FIELDS:
        value = profile.get(name)
        if value is None and environment == "lan_pilot":
            continue
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or value < 0
        ):
            raise LoadAcceptanceError("LOAD_PROFILE_INVALID")
    identifiers: set[str] = set()
    total_requests = 0
    for scenario in scenarios:
        if not isinstance(scenario, dict):
            raise LoadAcceptanceError("LOAD_SCENARIO_INVALID")
        allowed_fields = _SCENARIO_FIELDS if "body" in scenario else _SCENARIO_FIELDS - {"body"}
        if set(scenario) != allowed_fields:
            raise LoadAcceptanceError("LOAD_SCENARIO_INVALID")
        scenario_id = scenario.get("scenario_id")
        method = scenario.get("method")
        route = scenario.get("path")
        route_parts = urllib.parse.urlsplit(route) if isinstance(route, str) else None
        decoded_path = urllib.parse.unquote(route_parts.path) if route_parts is not None else ""
        path_segments = decoded_path.split("/")
        request_count = scenario.get("request_count")
        statuses = scenario.get("expected_statuses")
        auth = scenario.get("auth")
        if (
            not isinstance(scenario_id, str)
            or not scenario_id
            or scenario_id in identifiers
            or method not in {"GET", "POST"}
            or auth not in {"none", "bearer"}
            or not isinstance(route, str)
            or route_parts is None
            or bool(route_parts.scheme or route_parts.netloc or route_parts.fragment)
            or not decoded_path.startswith(("/v1/", "/health/", "/api/"))
            or "//" in route
            or "\\" in route
            or any(segment in {".", ".."} for segment in path_segments)
            or not isinstance(request_count, int)
            or not 1 <= request_count <= _MAX_REQUESTS_PER_SCENARIO
            or not isinstance(statuses, list)
            or not statuses
            or any(not isinstance(status, int) or not 200 <= status <= 299 for status in statuses)
            or not any(pattern.fullmatch(decoded_path) for pattern in _ALLOWED_LOAD_ROUTES)
        ):
            raise LoadAcceptanceError("LOAD_SCENARIO_INVALID")
        if decoded_path.startswith("/v1/") and auth != "bearer":
            raise LoadAcceptanceError("LOAD_SCENARIO_AUTH_REQUIRED")
        if decoded_path.startswith("/health/") and auth != "none":
            raise LoadAcceptanceError("LOAD_SCENARIO_AUTH_INVALID")
        if environment == "lan_pilot" and (method != "GET" or auth != "none"):
            raise LoadAcceptanceError("LOAD_PILOT_READ_ONLY_ANONYMOUS")
        if decoded_path == "/api/cpdi-geo":
            query = urllib.parse.parse_qs(route_parts.query)
            if (
                method != "GET"
                or auth != "none"
                or query.get("view") not in (["layers"], ["selection"], ["hexbins"])
            ):
                raise LoadAcceptanceError("LOAD_GEO_VIEW_INVALID")
        if method == "GET" and "body" in scenario:
            raise LoadAcceptanceError("LOAD_SCENARIO_INVALID")
        for name in ("max_p95_ms", "max_error_rate"):
            value = scenario.get(name)
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not math.isfinite(value)
                or value < 0
            ):
                raise LoadAcceptanceError("LOAD_SCENARIO_INVALID")
        if scenario["max_p95_ms"] <= 0 or scenario["max_error_rate"] >= 1:
            raise LoadAcceptanceError("LOAD_SCENARIO_INVALID")
        total_requests += request_count
        if total_requests > _MAX_TOTAL_REQUESTS:
            raise LoadAcceptanceError("LOAD_PLAN_REQUEST_LIMIT_EXCEEDED")
        identifiers.add(scenario_id)
    return document


def _one_request(
    *,
    base_url: str,
    scenario: dict[str, Any],
    timeout_seconds: float,
    token: str | None,
    sequence: int,
    expected_release_id: str,
) -> dict[str, object]:
    started = time.monotonic()
    status: int | None = None
    response_bytes = 0
    safe_error_code: str | None = None
    try:
        body = scenario.get("body")
        data = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "User-Agent": "cpdi-production-load-acceptance/1.0",
            "X-Purpose-Code": "production_acceptance",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        if scenario["auth"] == "bearer" and token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if scenario["method"] == "POST":
            headers["Idempotency-Key"] = f"load-{scenario['scenario_id']}-{sequence}"
        request = urllib.request.Request(  # noqa: S310 - validated HTTPS operator origin
            urllib.parse.urljoin(base_url.rstrip("/") + "/", scenario["path"].lstrip("/")),
            data=data,
            headers=headers,
            method=scenario["method"],
        )
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(request, timeout=timeout_seconds) as response:
            status = int(response.status)
            payload = response.read(_MAX_RESPONSE_BYTES + 1)
            response_bytes = len(payload)
            if response_bytes > _MAX_RESPONSE_BYTES:
                safe_error_code = "LOAD_RESPONSE_TOO_LARGE"
            elif "application/json" not in response.headers.get_content_type():
                safe_error_code = "LOAD_CONTENT_TYPE_INVALID"
            else:
                try:
                    parsed_payload = json.loads(payload)
                except (UnicodeError, json.JSONDecodeError):
                    safe_error_code = "LOAD_RESPONSE_JSON_INVALID"
                else:
                    if not isinstance(parsed_payload, (dict, list)):
                        safe_error_code = "LOAD_RESPONSE_SCHEMA_INVALID"
                    elif scenario["path"].startswith("/health/") and (
                        not isinstance(parsed_payload, dict)
                        or parsed_payload.get("release_id") != expected_release_id
                    ):
                        safe_error_code = "LOAD_RELEASE_MISMATCH"
    except urllib.error.HTTPError as error:
        status = int(error.code)
        try:
            response_bytes = len(error.read(_MAX_RESPONSE_BYTES + 1))
        except OSError:
            response_bytes = 0
        safe_error_code = (
            "LOAD_REDIRECT_FORBIDDEN"
            if 300 <= status <= 399
            else "LOAD_RATE_LIMITED"
            if status == 429
            else "LOAD_UPSTREAM_FAILED"
            if status >= 500
            else "LOAD_STATUS_UNEXPECTED"
        )
    except (OSError, TimeoutError, urllib.error.URLError):
        safe_error_code = "LOAD_REQUEST_FAILED"
    elapsed_ms = (time.monotonic() - started) * 1000
    expected = status in scenario["expected_statuses"] and safe_error_code is None
    return {
        "status": status,
        "elapsed_ms": elapsed_ms,
        "response_bytes": response_bytes,
        "passed": expected,
        "safe_error_code": None if expected else (safe_error_code or "LOAD_STATUS_UNEXPECTED"),
    }


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[index]


def run_load_acceptance(
    plan: dict[str, Any],
    *,
    token_file: Path | None = None,
) -> dict[str, object]:
    run_started = time.monotonic()
    token = _read_token(token_file)
    if plan.get("environment") == "lan_pilot" and token is not None:
        raise LoadAcceptanceError("LOAD_PILOT_READ_ONLY_ANONYMOUS")
    if any(scenario["auth"] == "bearer" for scenario in plan["scenarios"]) and token is None:
        raise LoadAcceptanceError("LOAD_BEARER_TOKEN_REQUIRED")
    observations_by_scenario: dict[str, list[dict[str, object]]] = {
        str(scenario["scenario_id"]): [] for scenario in plan["scenarios"]
    }
    tasks = [
        (scenario, sequence)
        for sequence in range(max(int(scenario["request_count"]) for scenario in plan["scenarios"]))
        for scenario in plan["scenarios"]
        if sequence < int(scenario["request_count"])
    ]

    def execute_task(task: tuple[dict[str, Any], int]) -> tuple[str, dict[str, object]]:
        scenario, sequence = task
        observation = _one_request(
            base_url=plan["base_url"],
            scenario=scenario,
            timeout_seconds=float(plan["timeout_seconds"]),
            token=token,
            sequence=sequence,
            expected_release_id=plan["profile"]["release_id"],
        )
        return str(scenario["scenario_id"]), observation

    with ThreadPoolExecutor(max_workers=plan["concurrency"]) as executor:
        for scenario_id, observation in executor.map(execute_task, tasks):
            observations_by_scenario[scenario_id].append(observation)

    results: list[dict[str, object]] = []
    for scenario in plan["scenarios"]:
        observations = observations_by_scenario[str(scenario["scenario_id"])]
        latencies = [float(item["elapsed_ms"]) for item in observations]
        failures = sum(not bool(item["passed"]) for item in observations)
        error_rate = failures / len(observations)
        p95 = _percentile(latencies, 0.95)
        status_counts: dict[str, int] = {}
        error_counts: dict[str, int] = {}
        for item in observations:
            status_key = str(item["status"] if item["status"] is not None else "network_error")
            status_counts[status_key] = status_counts.get(status_key, 0) + 1
            code = item["safe_error_code"]
            if code is not None:
                error_counts[str(code)] = error_counts.get(str(code), 0) + 1
        passed = error_rate <= float(scenario["max_error_rate"]) and p95 < float(
            scenario["max_p95_ms"]
        )
        results.append(
            {
                "scenario_id": scenario["scenario_id"],
                "method": scenario["method"],
                "path": scenario["path"],
                "request_count": len(observations),
                "response_bytes": sum(int(item["response_bytes"]) for item in observations),
                "status_counts": status_counts,
                "safe_error_counts": error_counts,
                "error_rate": error_rate,
                "max_error_rate": scenario["max_error_rate"],
                "p50_ms": _percentile(latencies, 0.50),
                "p95_ms": p95,
                "p99_ms": _percentile(latencies, 0.99),
                "max_p95_ms": scenario["max_p95_ms"],
                "status": "pass" if passed else "fail",
            }
        )
    health_results = [item for item in results if str(item["path"]).startswith("/health/")]
    return {
        "schema_version": "1.0",
        "environment": plan.get("environment", "production"),
        "acceptance_scope": (
            "bounded_lan_pilot_http"
            if plan.get("environment") == "lan_pilot"
            else "bounded_production_http"
        ),
        "generated_at": datetime.now(UTC).isoformat(),
        "target_origin": urllib.parse.urlsplit(plan["base_url"]).netloc,
        "profile": dict(plan["profile"]),
        # Non-health routes do not carry a checked release identity. Do not
        # promote the operator's declared profile to verified deployment proof.
        "release_identity_verified": bool(health_results)
        and all(item["error_rate"] == 0 for item in health_results),
        "concurrency": plan["concurrency"],
        "load_schedule": "mixed_round_robin",
        "total_requests": sum(int(item["request_count"]) for item in results),
        "duration_seconds": time.monotonic() - run_started,
        "token_file_used": token_file is not None,
        "raw_response_bodies_retained": False,
        "scenarios": results,
        "status": "pass" if all(item["status"] == "pass" for item in results) else "fail",
    }


def write_evidence(path: Path, report: dict[str, object]) -> None:
    """Create one immutable local receipt without following a target symlink."""

    if not path.is_absolute() or path.is_symlink() or path.exists():
        raise LoadAcceptanceError("LOAD_EVIDENCE_PATH_INVALID")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.parent.is_symlink() or not path.parent.resolve(strict=True).is_dir():
            raise LoadAcceptanceError("LOAD_EVIDENCE_PATH_INVALID")
        with path.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    except LoadAcceptanceError:
        raise
    except (FileExistsError, OSError, UnicodeError):
        raise LoadAcceptanceError("LOAD_EVIDENCE_PATH_INVALID") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--evidence-path", type=Path, required=True)
    arguments = parser.parse_args()
    report = run_load_acceptance(load_plan(arguments.plan), token_file=arguments.token_file)
    write_evidence(arguments.evidence_path, report)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["LoadAcceptanceError", "load_plan", "run_load_acceptance", "write_evidence"]

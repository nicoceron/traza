"""P22 selective zstd Parquet rollup publisher, hydrator, and verified reader.

Materializes ONLY approved, proven-expensive public aggregate scopes (starting with
SECOP II annual purchasing plans and department/year contract aggregates) as compact,
content-addressed Parquet partitions in R2 under:
  rollup/v1/{recipe_id}/{revision}/{parquet_sha256}.parquet
  rollup/v1/{recipe_id}/{revision}/manifest.json
  rollup/v1/{recipe_id}/current.json

Skips rebuilds whenever Socrata `rowsUpdatedAt` is unchanged and preserves exact
source provenance and coverage limitations on every published rollup.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    FetchRequest,
    HostPolicy,
    IntegrityFailure,
    RunContext,
    canonical_json_dumps,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from ops.runtime.r2_evidence_store import (
    MAX_MANIFEST_BYTES,
    MAX_RELEASE_OBJECT_BYTES,
    R2HttpTransport,
    R2Transport,
)
from ops.runtime.socrata_auth import socrata_request_headers

SOCRATA_HOST = "https://www.datos.gov.co"
ROLLUP_PREFIX = "rollup/v1"
MAX_SOCRATA_RESPONSE_BYTES = 4 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_REVISION_RE = re.compile(r"^[a-z0-9._-]{1,64}$")


@dataclass(frozen=True)
class RollupRecipe:
    recipe_id: str
    dataset_id: str
    title: str
    dimension_kind: str
    source_url: str
    years: tuple[int, ...]
    select_clause: str
    where_template: str
    group_clause: str
    order_clause: str
    limit: int
    limitations: tuple[str, ...]

    def query_parameters_for_year(self, year: int) -> list[tuple[str, str]]:
        where = self.where_template.format(year=year, next_year=year + 1)
        return [
            ("$select", self.select_clause),
            ("$where", where),
            ("$group", self.group_clause),
            ("$order", self.order_clause),
            ("$limit", str(self.limit)),
        ]

    def query_parameters(self) -> list[list[tuple[str, str]]]:
        return [self.query_parameters_for_year(year) for year in self.years]


ROLLUP_RECIPES: dict[str, RollupRecipe] = {
    "secop2-plans-by-modality-year": RollupRecipe(
        recipe_id="secop2-plans-by-modality-year",
        dataset_id="9sue-ezhx",
        title="Planes Anuales de Adquisiciones · SECOP II (agregado modalidad/año)",
        dimension_kind="modality",
        source_url="https://www.datos.gov.co/d/9sue-ezhx",
        years=(2024, 2025, 2026),
        select_clause=(
            "annio AS year_raw, "
            "modalidad AS dimension_label, "
            "count(*) AS record_count, "
            "sum(valor_total_esperado) AS total_value_cop"
        ),
        where_template="annio = {year}",
        group_clause="annio, modalidad",
        order_clause="count(*) DESC",
        limit=2000,
        limitations=(
            "Agregado acotado nacional (2024-2026) de planes anuales publicados en SECOP II "
            "(9sue-ezhx); el conjunto fuente no publica columna de departamento.",
            "Un plan publicado no equivale a proceso adjudicado ni a pago ejecutado; "
            "valores en COP nominales esperados.",
        ),
    ),
    "secop2-contracts-by-dept-year": RollupRecipe(
        recipe_id="secop2-contracts-by-dept-year",
        dataset_id="jbjy-vk9h",
        title="Contratos Electrónicos · SECOP II (agregado departamento/año/modalidad)",
        dimension_kind="department",
        source_url="https://www.datos.gov.co/d/jbjy-vk9h",
        years=(2024, 2025, 2026),
        select_clause=(
            "date_extract_y(fecha_de_firma) AS year_raw, "
            "departamento AS dimension_label, "
            "modalidad_de_contratacion AS sub_dimension, "
            "count(*) AS record_count, "
            "sum(valor_del_contrato) AS total_value_cop"
        ),
        where_template=(
            "fecha_de_firma >= '{year}-01-01T00:00:00' "
            "AND fecha_de_firma < '{next_year}-01-01T00:00:00' "
            "AND departamento IS NOT NULL"
        ),
        group_clause="date_extract_y(fecha_de_firma), departamento, modalidad_de_contratacion",
        order_clause="count(*) DESC",
        limit=5000,
        limitations=(
            "Agregado acotado por fecha de firma (2024-2026) en SECOP II (jbjy-vk9h); "
            "valor registrado del contrato en COP nominales, no pagos ni ejecución presupuestal.",
            "Cobertura limitada a contratos con fecha de firma y departamento declarados.",
        ),
    ),
    "secop2-processes-by-dept-year": RollupRecipe(
        recipe_id="secop2-processes-by-dept-year",
        dataset_id="p6dx-8zbt",
        title="Procesos de Contratación · SECOP II (agregado departamento/año/modalidad)",
        dimension_kind="department",
        source_url="https://www.datos.gov.co/d/p6dx-8zbt",
        years=(2024, 2025, 2026),
        select_clause=(
            "date_extract_y(fecha_de_publicacion_del) AS year_raw, "
            "departamento_entidad AS dimension_label, "
            "modalidad_de_contratacion AS sub_dimension, "
            "count(*) AS record_count, "
            "sum(precio_base) AS total_value_cop"
        ),
        where_template=(
            "fecha_de_publicacion_del >= '{year}-01-01T00:00:00' "
            "AND fecha_de_publicacion_del < '{next_year}-01-01T00:00:00' "
            "AND departamento_entidad IS NOT NULL"
        ),
        group_clause=(
            "date_extract_y(fecha_de_publicacion_del), "
            "departamento_entidad, modalidad_de_contratacion"
        ),
        order_clause="count(*) DESC",
        limit=5000,
        limitations=(
            "Agregado acotado por fecha de publicación (2024-2026) en SECOP II (p6dx-8zbt); "
            "precio base publicado en COP nominales, no adjudicación ni pago ejecutado.",
            "Cobertura limitada a procesos con fecha de publicación y departamento declarados.",
        ),
    ),
}


class _Clock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


def _rollup_host_policy() -> HostPolicy:
    return HostPolicy(
        host_policy_id="selective-rollup-socrata",
        allowed_schemes={"https"},
        allowed_hosts={"www.datos.gov.co"},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1,
        burst=1,
        connect_timeout_seconds=10,
        read_timeout_seconds=45,
        max_response_bytes=MAX_SOCRATA_RESPONSE_BYTES,
        retryable_status_codes={429, 500, 502, 503, 504},
        max_attempts=3,
        user_agent="Traza-selective-rollup/1",
    )


def _write_private_file(path: Path, data: bytes) -> None:
    tmp = path.parent / f".{path.name}.{secrets.token_hex(6)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        path.chmod(0o600)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _parse_int(value: Any, *, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _parse_float(value: Any, *, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        parsed = float(str(value).strip())
        return parsed if parsed == parsed and abs(parsed) < 1e20 else default
    except (TypeError, ValueError):
        return default


def normalize_rollup_rows(recipe: RollupRecipe, raw_rows: Sequence[dict[str, Any]]) -> list[dict]:
    merged: dict[tuple[int, str, str], dict[str, Any]] = {}
    fallback_label = "SIN_MODALIDAD" if recipe.dimension_kind == "modality" else ""
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        year = _parse_int(row.get("year_raw"), default=0)
        label = str(row.get("dimension_label") or fallback_label).strip().upper()[:160]
        if not (2015 <= year <= 2035) or not label:
            continue
        sub = str(row.get("sub_dimension") or "ALL").strip().upper()[:160]
        key = (year, label, sub)
        count_val = max(0, _parse_int(row.get("record_count"), default=0))
        value_cop = max(0.0, _parse_float(row.get("total_value_cop"), default=0.0))
        if key in merged:
            merged[key]["record_count"] += count_val
            merged[key]["total_value_cop"] += value_cop
        else:
            merged[key] = {
                "year": year,
                "dimension_label": label,
                "sub_dimension": sub,
                "record_count": count_val,
                "total_value_cop": value_cop,
            }
    normalized = list(merged.values())
    normalized.sort(key=lambda r: (-r["year"], r["dimension_label"], r["sub_dimension"]))
    return normalized


def write_parquet_zstd(rows: Sequence[dict[str, Any]], output_path: Path) -> tuple[bytes, str]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    table = pa.Table.from_pydict(
        {
            "year": pa.array([r["year"] for r in rows], type=pa.int32()),
            "dimension_label": pa.array([r["dimension_label"] for r in rows], type=pa.string()),
            "sub_dimension": pa.array([r["sub_dimension"] for r in rows], type=pa.string()),
            "record_count": pa.array([r["record_count"] for r in rows], type=pa.int64()),
            "total_value_cop": pa.array([r["total_value_cop"] for r in rows], type=pa.float64()),
        }
    )
    pq.write_table(table, output_path, compression="zstd")
    verified = pq.read_table(output_path)
    if verified.num_rows != len(rows):
        raise IntegrityFailure("Rollup parquet verification mismatch.", code="ROLLUP_VERIFY")
    raw = output_path.read_bytes()
    if len(raw) > MAX_RELEASE_OBJECT_BYTES:
        raise ContractViolation("Rollup parquet exceeds size bound.", code="ROLLUP_TOO_LARGE")
    return raw, hashlib.sha256(raw).hexdigest()


def _extract_revision(metadata: Any) -> str:
    if not isinstance(metadata, dict):
        raise ContractViolation("Invalid Socrata metadata payload.", code="ROLLUP_METADATA_INVALID")
    if metadata.get("licenseId") != "CC_40_BY_SA":
        raise ContractViolation(
            "Socrata dataset license does not match CC_40_BY_SA.", code="ROLLUP_LICENSE_INVALID"
        )
    updated = metadata.get("rowsUpdatedAt")
    if not isinstance(updated, int) or updated <= 0:
        raise ContractViolation(
            "Missing Socrata rowsUpdatedAt revision.", code="ROLLUP_METADATA_INVALID"
        )
    rev = f"r{updated}"
    if not _REVISION_RE.fullmatch(rev):
        raise ContractViolation("Malformed Socrata revision.", code="ROLLUP_METADATA_INVALID")
    return rev


async def build_and_publish_rollup(
    recipe_id: str,
    transport: R2Transport,
    *,
    local_root: Path | None = None,
    fetcher: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    if recipe_id not in ROLLUP_RECIPES:
        raise ContractViolation(f"Unknown rollup recipe: {recipe_id}", code="ROLLUP_RECIPE_UNKNOWN")
    recipe = ROLLUP_RECIPES[recipe_id]
    current_key = f"{ROLLUP_PREFIX}/{recipe_id}/current.json"
    existing = transport.get(current_key, max_bytes=256 * 1024)
    existing_rev: str | None = None
    existing_etag: str | None = None
    if existing is not None:
        existing_etag = existing.etag
        try:
            prev = json.loads(existing.data.decode("utf-8"))
            if isinstance(prev, dict) and isinstance(prev.get("source_revision"), str):
                existing_rev = prev["source_revision"]
        except (UnicodeDecodeError, json.JSONDecodeError):
            existing_rev = None

    metadata_url = f"{SOCRATA_HOST}/api/views/{recipe.dataset_id}.json"
    rows_url = f"{SOCRATA_HOST}/resource/{recipe.dataset_id}.json"
    run_id = f"rollup-{recipe_id}-{secrets.token_hex(8)}"
    context = RunContext(
        trace_id=run_id,
        pipeline_run_id=run_id,
        package_id="P22",
        idempotency_key=run_id,
        requested_by="selective-rollup-publisher",
    )

    with tempfile.TemporaryDirectory(prefix="traza-rollup-") as tmpdir:
        work = Path(tmpdir)
        policy = _rollup_host_policy()
        http = (
            None
            if fetcher is not None
            else ManagedHttpClient(
                HostPolicyRegistry([policy]), work, clock=_Clock(), max_redirects=0
            )
        )

        async def _get_json(url: str, query: list[tuple[str, str]], seq: int) -> Any:
            req = FetchRequest(
                source_system_id="socrata-www-datos-gov-co",
                asset_id=f"rollup-{recipe.dataset_id}",
                url=url,
                query=query,
                headers=socrata_request_headers(url, error_code="ROLLUP_APP_TOKEN_INVALID"),
                host_policy_id=policy.host_policy_id,
                expected_content_types=["application/json"],
                max_response_bytes=MAX_SOCRATA_RESPONSE_BYTES,
                idempotency_key=f"{run_id}:{seq}",
            )
            fetched = await (
                fetcher(req, context, work)
                if fetcher is not None
                else http.fetch(req, context, spool_dir=work)
            )
            if fetched.observation.status_code != 200 or fetched.classification != "expected_data":
                raise DependencyUnavailable(
                    "Socrata rejected rollup acquisition.",
                    code=f"HTTP_{fetched.observation.status_code}",
                )
            return json.loads(fetched.local_spool_path.read_bytes())

        try:
            meta_before = await _get_json(metadata_url, [], 0)
            rev_before = _extract_revision(meta_before)
            if existing_rev == rev_before:
                return {
                    "status": "unchanged",
                    "recipe_id": recipe_id,
                    "source_revision": rev_before,
                }
            raw_rows: list[dict[str, Any]] = []
            seq = 1
            for year in recipe.years:
                batch = await _get_json(rows_url, recipe.query_parameters_for_year(year), seq)
                seq += 1
                if not isinstance(batch, list):
                    raise ContractViolation(
                        "Expected JSON array from Socrata.", code="ROLLUP_ROWS_INVALID"
                    )
                raw_rows.extend(batch)
            meta_after = await _get_json(metadata_url, [], seq)
            rev_after = _extract_revision(meta_after)
            if rev_before != rev_after:
                raise DependencyUnavailable(
                    "Upstream Socrata revision changed during rollup acquisition.",
                    code="ROLLUP_SOURCE_CHANGED",
                )
        finally:
            if http is not None:
                await http.close()

        rows = normalize_rollup_rows(recipe, raw_rows)
        if not rows:
            raise DependencyUnavailable("Rollup produced zero valid rows.", code="ROLLUP_EMPTY")
        parquet_path = work / "partition.parquet"
        parquet_bytes, parquet_sha = write_parquet_zstd(rows, parquet_path)

    parquet_key = f"{ROLLUP_PREFIX}/{recipe_id}/{rev_before}/{parquet_sha}.parquet"
    manifest_key = f"{ROLLUP_PREFIX}/{recipe_id}/{rev_before}/manifest.json"
    published_at = datetime.now(UTC).isoformat()

    if not transport.put_immutable(
        parquet_key, parquet_bytes, content_type="application/vnd.apache.parquet"
    ):
        raise OSError("Failed to upload rollup parquet to R2")

    manifest = {
        "schema_version": "selective-rollup/2",
        "recipe_id": recipe_id,
        "dataset_id": recipe.dataset_id,
        "dimension_kind": recipe.dimension_kind,
        "title": recipe.title,
        "source_url": recipe.source_url,
        "source_revision": rev_before,
        "parquet_key": parquet_key,
        "parquet_sha256": parquet_sha,
        "parquet_bytes": len(parquet_bytes),
        "row_count": len(rows),
        "queries": [[list(pair) for pair in query] for query in recipe.query_parameters()],
        "limitations": list(recipe.limitations),
        "observed_at": published_at,
        "published_at": published_at,
        "previous_revision": existing_rev,
    }
    manifest_bytes = canonical_json_dumps(manifest).encode("utf-8")
    if not transport.put_immutable(
        manifest_key, manifest_bytes, content_type="application/json; charset=utf-8"
    ):
        raise OSError("Failed to upload rollup manifest to R2")

    pointer_bytes = canonical_json_dumps(
        {
            "schema_version": "selective-rollup-current/1",
            "recipe_id": recipe_id,
            "source_revision": rev_before,
            "manifest_key": manifest_key,
            "parquet_key": parquet_key,
            "parquet_sha256": parquet_sha,
            "row_count": len(rows),
            "published_at": published_at,
        }
    ).encode("utf-8")
    saved_etag = transport.put_conditional(current_key, pointer_bytes, etag=existing_etag)
    if saved_etag is None:
        raise OSError("Failed conditional update of rollup pointer")

    if local_root is not None:
        _install_local_rollup(local_root / recipe_id, parquet_bytes, manifest_bytes, parquet_sha)
    return {"status": "published", **manifest}


def _install_local_rollup(
    recipe_dir: Path, parquet_bytes: bytes, manifest_bytes: bytes, parquet_sha: str
) -> None:
    recipe_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_private_file(recipe_dir / "partition.parquet", parquet_bytes)
    _write_private_file(recipe_dir / "manifest.json", manifest_bytes)
    _write_private_file(recipe_dir / ".parquet-sha256", parquet_sha.encode("ascii"))


def hydrate_rollup(recipe_id: str, rollups_root: Path, transport: R2Transport) -> dict[str, Any]:
    if recipe_id not in ROLLUP_RECIPES:
        raise ContractViolation(f"Unknown rollup recipe: {recipe_id}", code="ROLLUP_RECIPE_UNKNOWN")
    current_key = f"{ROLLUP_PREFIX}/{recipe_id}/current.json"
    current = transport.get(current_key, max_bytes=256 * 1024)
    if current is None:
        return {"status": "not_published", "recipe_id": recipe_id}
    pointer = json.loads(current.data.decode("utf-8"))
    if (
        not isinstance(pointer, dict)
        or pointer.get("schema_version") != "selective-rollup-current/1"
        or pointer.get("recipe_id") != recipe_id
    ):
        raise ValueError("Invalid rollup pointer")
    revision = pointer.get("source_revision")
    parquet_sha = pointer.get("parquet_sha256")
    if (
        not isinstance(revision, str)
        or not _REVISION_RE.fullmatch(revision)
        or not isinstance(parquet_sha, str)
        or not _SHA256_RE.fullmatch(parquet_sha)
    ):
        raise ValueError("Invalid rollup pointer identity")

    recipe_dir = Path(rollups_root) / recipe_id
    marker = recipe_dir / ".parquet-sha256"
    if (
        (recipe_dir / "partition.parquet").is_file()
        and (recipe_dir / "manifest.json").is_file()
        and marker.is_file()
        and marker.read_text("ascii", errors="ignore").strip() == parquet_sha
    ):
        return {"status": "up_to_date", "recipe_id": recipe_id, "source_revision": revision}

    manifest_key = f"{ROLLUP_PREFIX}/{recipe_id}/{revision}/manifest.json"
    parquet_key = f"{ROLLUP_PREFIX}/{recipe_id}/{revision}/{parquet_sha}.parquet"
    manifest_obj = transport.get(manifest_key, max_bytes=MAX_MANIFEST_BYTES)
    if manifest_obj is None:
        raise FileNotFoundError("Rollup manifest missing")
    manifest = json.loads(manifest_obj.data.decode("utf-8"))
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema_version") != "selective-rollup/2"
        or manifest.get("recipe_id") != recipe_id
        or manifest.get("source_revision") != revision
        or manifest.get("parquet_sha256") != parquet_sha
    ):
        raise ValueError("Rollup manifest mismatch")

    parquet_obj = transport.get(parquet_key, max_bytes=MAX_RELEASE_OBJECT_BYTES)
    if parquet_obj is None:
        raise FileNotFoundError("Rollup parquet missing")
    if (
        len(parquet_obj.data) != manifest.get("parquet_bytes")
        or hashlib.sha256(parquet_obj.data).hexdigest() != parquet_sha
    ):
        raise ValueError("Rollup parquet hash mismatch")

    _install_local_rollup(recipe_dir, parquet_obj.data, manifest_obj.data, parquet_sha)
    return {
        "status": "hydrated",
        "recipe_id": recipe_id,
        "source_revision": revision,
        "row_count": manifest.get("row_count", 0),
    }


def hydrate_all_rollups(rollups_root: Path, transport: R2Transport) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for recipe_id in ROLLUP_RECIPES:
        results[recipe_id] = hydrate_rollup(recipe_id, rollups_root, transport)
    return results


class SelectiveRollupReader:
    """Read-only verified Parquet query interface over locally hydrated rollups."""

    def __init__(self, rollups_root: Path) -> None:
        self.root = Path(rollups_root)

    def status(self) -> dict[str, dict[str, Any]]:
        summary: dict[str, dict[str, Any]] = {}
        for recipe_id, recipe in ROLLUP_RECIPES.items():
            recipe_dir = self.root / recipe_id
            manifest_path = recipe_dir / "manifest.json"
            parquet_path = recipe_dir / "partition.parquet"
            if not manifest_path.is_file() or not parquet_path.is_file():
                summary[recipe_id] = {
                    "status": "not_hydrated",
                    "dataset_id": recipe.dataset_id,
                    "dimension_kind": recipe.dimension_kind,
                }
                continue
            try:
                manifest = json.loads(manifest_path.read_text("utf-8"))
                summary[recipe_id] = {
                    "status": "available",
                    "dataset_id": manifest.get("dataset_id", recipe.dataset_id),
                    "dimension_kind": manifest.get("dimension_kind", recipe.dimension_kind),
                    "source_revision": manifest.get("source_revision"),
                    "observed_at": manifest.get("observed_at"),
                    "row_count": manifest.get("row_count", 0),
                }
            except (OSError, json.JSONDecodeError, ValueError):
                summary[recipe_id] = {
                    "status": "corrupt",
                    "dataset_id": recipe.dataset_id,
                    "dimension_kind": recipe.dimension_kind,
                }
        return summary

    def read(
        self,
        recipe_id: str,
        *,
        year: int | None = None,
        dimension_label: str | None = None,
        department_name: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        if recipe_id not in ROLLUP_RECIPES:
            raise ContractViolation(f"Unknown rollup recipe: {recipe_id}", code="ROLLUP_UNKNOWN")
        recipe_dir = self.root / recipe_id
        manifest_path = recipe_dir / "manifest.json"
        parquet_path = recipe_dir / "partition.parquet"
        if not manifest_path.is_file() or not parquet_path.is_file():
            raise DependencyUnavailable("Rollup not hydrated.", code="ROLLUP_UNAVAILABLE")
        manifest = json.loads(manifest_path.read_text("utf-8"))
        raw = parquet_path.read_bytes()
        if len(raw) != manifest.get("parquet_bytes") or hashlib.sha256(
            raw
        ).hexdigest() != manifest.get("parquet_sha256"):
            raise IntegrityFailure("Rollup failed SHA-256 verification.", code="ROLLUP_INTEGRITY")
        import pyarrow.parquet as pq

        filters: list[tuple[str, str, Any]] = []
        if year is not None:
            filters.append(("year", "=", int(year)))
        selected_label = dimension_label if dimension_label is not None else department_name
        if selected_label is not None:
            filters.append(("dimension_label", "=", selected_label.strip().upper()))
        table = pq.read_table(parquet_path, filters=filters or None)
        bounded_limit = max(1, min(int(limit), 1000))
        rows = [
            {
                "year": int(r["year"]),
                "dimension_label": str(r["dimension_label"]),
                "sub_dimension": str(r["sub_dimension"]),
                "record_count": int(r["record_count"]),
                "total_value_cop": float(r["total_value_cop"]),
            }
            for r in table.to_pylist()
        ]
        rows.sort(key=lambda r: (-r["year"], -r["record_count"], r["dimension_label"]))
        return {
            "recipe_id": recipe_id,
            "dataset_id": manifest["dataset_id"],
            "dimension_kind": manifest.get(
                "dimension_kind", ROLLUP_RECIPES[recipe_id].dimension_kind
            ),
            "source_revision": manifest["source_revision"],
            "observed_at": manifest["observed_at"],
            "limitations": manifest["limitations"],
            "rows": rows[:bounded_limit],
        }


def _transport_from_env() -> R2HttpTransport | None:
    bridge_url = os.environ.get("TRAZA_R2_BRIDGE_URL", "").strip()
    if not bridge_url:
        return None
    token_file_raw = os.environ.get("TRAZA_EVIDENCE_TOKEN_FILE", "").strip()
    token_file = Path(token_file_raw) if token_file_raw else None
    token = None if token_file else os.environ.get("TRAZA_CHECKPOINT_TOKEN", "").strip()
    if not token and not (token_file and token_file.is_file()):
        return None
    return R2HttpTransport(bridge_url, token=token, token_file=token_file, timeout_seconds=30.0)


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args or args[0] not in {"publish", "hydrate"}:
        print(
            "Usage: python -m ops.runtime.selective_rollups <publish|hydrate> "
            "[--recipe <id>|all] [--root <path>]",
            file=sys.stderr,
        )
        return 2
    action = args[0]
    recipe_arg = "all"
    root: Path | None = None
    idx = 1
    while idx < len(args):
        if args[idx] == "--recipe" and idx + 1 < len(args):
            recipe_arg = args[idx + 1]
            idx += 2
        elif args[idx] == "--root" and idx + 1 < len(args):
            root = Path(args[idx + 1])
            idx += 2
        else:
            print(f"Unknown argument: {args[idx]}", file=sys.stderr)
            return 2
    if root is None:
        root = Path(os.environ.get("TRAZA_RUNTIME_ROOT", "/app/runtime")) / "state/rollups"
    transport = _transport_from_env()
    if transport is None:
        print(json.dumps({"status": "r2_unconfigured"}, sort_keys=True), flush=True)
        return 0
    recipe_ids = list(ROLLUP_RECIPES) if recipe_arg == "all" else [recipe_arg]
    results: dict[str, Any] = {}
    had_failure = False
    for rid in recipe_ids:
        try:
            if action == "publish":
                results[rid] = asyncio.run(
                    build_and_publish_rollup(rid, transport, local_root=root)
                )
            else:
                results[rid] = hydrate_rollup(rid, root, transport)
        except Exception as exc:
            had_failure = True
            code = (
                exc.to_error_detail().code
                if isinstance(exc, ContractViolation)
                else type(exc).__name__
            )
            results[rid] = {"status": "failed", "recipe_id": rid, "error_code": code}
    print(json.dumps(results, sort_keys=True), flush=True)
    return 1 if had_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())

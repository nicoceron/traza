from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import gzip
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Iterable


USER_AGENT = "col-data-engine-value-audit/1.0"
DATE_RE = re.compile(r"^(19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}")
YEAR_RE = re.compile(r"^(19|20)\d{2}$")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
URL_RE = re.compile(r"^https?://", re.I)
PHONE_RE = re.compile(r"^\+?(?:\d[\s().-]?){7,14}\d$")
INT_RE = re.compile(r"^-?\d+$")
DECIMAL_RE = re.compile(r"^-?(?:\d+\.\d+|\d+,\d+)$")

TOPIC_TERMS = {
    "agriculture_food": ("agric", "agro", "cultivo", "ganad", "alimento", "sipsa", "pecuario"),
    "commerce_industry": ("comerc", "empresa", "industr", "manufact", "establecimiento", "camara"),
    "demography": ("poblacion", "demograf", "censo", "nacimiento", "defunc"),
    "education": ("educa", "colegio", "escuela", "estudiante", "matricula", "univers"),
    "environment": ("ambient", "clima", "agua", "aire", "bosque", "residuo", "emision"),
    "health": ("salud", "hospital", "paciente", "morbil", "mortal", "diagnost", "eps", "ips"),
    "justice_security": ("delito", "judicial", "policia", "seguridad", "victima", "fiscalia"),
    "labor_income": ("empleo", "labor", "ocupacion", "desempleo", "salario", "ingreso"),
    "land_housing": ("predio", "catastr", "vivienda", "suelo", "licencia urban", "inmueble"),
    "macroeconomy_public_finance": ("pib", "producto interno", "presupuesto", "fiscal", "deuda", "finanza"),
    "procurement_public_entities": ("contrat", "proveedor", "secop", "entidad", "adjudic", "convenio"),
    "social_programs": ("subsid", "benefici", "sisben", "programa social", "familias"),
    "territory_infrastructure": ("municip", "departament", "territor", "infraestructura", "obra publica"),
    "transport_mobility": ("transporte", "movilidad", "transito", "vehiculo", "carretera", "aeropuerto"),
}

_PRINT_LOCK = threading.Lock()


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def stable_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    return " ".join(text.lower().split())


def classify_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "decimal"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    text = str(value).strip()
    if not text:
        return "empty_text"
    if EMAIL_RE.match(text):
        return "email"
    if URL_RE.match(text):
        return "url"
    if DATE_RE.match(text):
        return "date"
    if YEAR_RE.match(text):
        return "year"
    if INT_RE.match(text):
        if len(text.lstrip("-")) > 1 and text.lstrip("-").startswith("0"):
            return "digit_code"
        return "integer"
    if DECIMAL_RE.match(text):
        return "decimal"
    if PHONE_RE.match(text):
        return "phone_candidate"
    return "text"


def load_reference_sets(reference_dir: Path) -> dict[str, set[str]]:
    references = {
        "department_code": set(),
        "municipality_code": set(),
        "population_center_code": set(),
        "department_name": set(),
        "municipality_name": set(),
        "population_center_name": set(),
    }
    for path in sorted(reference_dir.glob("*.json")):
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            for key, value in row.items():
                if value is None:
                    continue
                key_norm = normalize_text(key)
                value_norm = normalize_text(value)
                if "codigo_departamento" in key_norm or key_norm == "cod_dpto":
                    references["department_code"].add(value_norm.zfill(2))
                elif "codigo_municipio" in key_norm or key_norm == "cod_mpio":
                    references["municipality_code"].add(value_norm.zfill(5))
                elif "codigo_centro_poblado" in key_norm:
                    references["population_center_code"].add(value_norm.zfill(8))
                elif "nombre_departamento" in key_norm or key_norm == "dpto":
                    references["department_name"].add(value_norm)
                elif "nombre_municipio" in key_norm or key_norm == "nom_mpio":
                    references["municipality_name"].add(value_norm)
                elif "nombre_centro_poblado" in key_norm:
                    references["population_center_name"].add(value_norm)
    return references


def metadata_topic_claims(record: dict[str, Any]) -> list[dict[str, Any]]:
    resource = ((record.get("catalog") or {}).get("resource") or {})
    columns = resource.get("columns_name") or []
    claim_text = " ".join(
        normalize_text(value)
        for value in (resource.get("name"), resource.get("description"), resource.get("attribution"), *columns)
        if value
    )
    claims = []
    for topic, terms in TOPIC_TERMS.items():
        matched = sorted({term for term in terms if term in claim_text})
        if matched:
            claims.append(
                {
                    "topic": topic,
                    "matched_term_hashes": [hashlib.sha256(term.encode()).hexdigest() for term in matched],
                    "evidence_class": "untrusted_source_metadata_or_schema",
                    "auto_usable": False,
                }
            )
    return claims


def request_json(
    url: str,
    *,
    timeout: float,
    retries: int,
    app_token: str | None,
) -> tuple[Any | None, dict[str, Any]]:
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if app_token:
        headers["X-App-Token"] = app_token
    attempts: list[dict[str, Any]] = []
    for attempt in range(1, retries + 2):
        started = time.monotonic()
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                elapsed = round(time.monotonic() - started, 3)
                payload = json.loads(body)
                attempts.append({"attempt": attempt, "http_status": response.status, "elapsed_seconds": elapsed})
                return payload, {"ok": True, "attempts": attempts, "response_sha256": hashlib.sha256(body).hexdigest()}
        except urllib.error.HTTPError as exc:
            elapsed = round(time.monotonic() - started, 3)
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            attempts.append(
                {
                    "attempt": attempt,
                    "http_status": exc.code,
                    "elapsed_seconds": elapsed,
                    "error_kind": "http_error",
                    "message": str(exc)[:300],
                }
            )
            if attempt > retries or exc.code not in {408, 425, 429, 500, 502, 503, 504}:
                break
            delay = float(retry_after) if retry_after and retry_after.isdigit() else min(30.0, 2 ** (attempt - 1))
            time.sleep(delay + random.random() * 0.25)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            attempts.append(
                {
                    "attempt": attempt,
                    "http_status": None,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    "error_kind": type(exc).__name__,
                    "message": str(exc)[:300],
                }
            )
            if attempt > retries:
                break
            time.sleep(min(30.0, 2 ** (attempt - 1)) + random.random() * 0.25)
    return None, {"ok": False, "attempts": attempts, "response_sha256": None}


def profile_rows(rows: list[Any], references: dict[str, set[str]]) -> dict[str, Any]:
    field_values: dict[str, list[Any]] = {}
    non_object_rows = 0
    for row in rows:
        if not isinstance(row, dict):
            non_object_rows += 1
            continue
        for key, value in row.items():
            if key.startswith(":"):
                continue
            field_values.setdefault(key, []).append(value)

    field_profiles: list[dict[str, Any]] = []
    capability_counts: Counter[str] = Counter()
    pii_counts: Counter[str] = Counter()
    for key, values in sorted(field_values.items(), key=lambda item: stable_hash(item[0])):
        types = Counter(classify_scalar(value) for value in values)
        non_null = [value for value in values if value is not None and str(value).strip()]
        value_hashes = {stable_hash(value) for value in non_null}
        normalized_values = [normalize_text(value) for value in non_null]
        distinct_count = len(value_hashes)
        non_null_count = len(non_null)
        dominant_type, dominant_count = types.most_common(1)[0] if types else ("none", 0)
        dominant_ratio = dominant_count / max(1, len(values))

        geo_matches: dict[str, dict[str, Any]] = {}
        for level, reference_values in references.items():
            matched = sum(value in reference_values for value in normalized_values)
            if matched:
                geo_matches[level] = {
                    "matched": matched,
                    "tested": non_null_count,
                    "ratio": round(matched / max(1, non_null_count), 4),
                }
        best_geo = max((entry["ratio"] for entry in geo_matches.values()), default=0.0)
        if best_geo >= 0.5 and non_null_count >= 2:
            capability_counts["territorial_dimension"] += 1

        numeric_like = sum(types[t] for t in ("integer", "decimal"))
        temporal_like = sum(types[t] for t in ("date", "year"))
        numeric_measure = numeric_like / max(1, len(values)) >= 0.7 and distinct_count >= 4 and best_geo < 0.5
        temporal_dimension = temporal_like / max(1, len(values)) >= 0.5
        identifier_candidate = (
            non_null_count >= 5
            and distinct_count / max(1, non_null_count) >= 0.8
            and dominant_type in {"digit_code", "integer", "text"}
            and best_geo < 0.5
        )
        if numeric_measure:
            capability_counts["numeric_measure"] += 1
        if temporal_dimension:
            capability_counts["temporal_dimension"] += 1
        if identifier_candidate:
            capability_counts["identifier_candidate"] += 1

        email_count = types["email"]
        phone_count = types["phone_candidate"]
        if email_count:
            pii_counts["email"] += email_count
        if phone_count:
            pii_counts["phone_candidate"] += phone_count
        if identifier_candidate and dominant_type in {"digit_code", "integer"}:
            pii_counts["unique_numeric_identifier_candidate"] += non_null_count

        dates = sorted(value[:10].replace("/", "-") for value in map(str, non_null) if DATE_RE.match(value))
        years = sorted(value for value in map(str, non_null) if YEAR_RE.match(value))
        field_profiles.append(
            {
                "field_name_sha256": hashlib.sha256(key.encode("utf-8")).hexdigest(),
                "values_present": len(values),
                "non_null_values": non_null_count,
                "distinct_value_hashes": distinct_count,
                "observed_type_counts": dict(sorted(types.items())),
                "dominant_observed_type": dominant_type,
                "dominant_type_ratio": round(dominant_ratio, 4),
                "date_min": dates[0] if dates else (years[0] if years else None),
                "date_max": dates[-1] if dates else (years[-1] if years else None),
                "geo_reference_matches": geo_matches,
                "numeric_measure_candidate": numeric_measure,
                "temporal_dimension_candidate": temporal_dimension,
                "identifier_candidate": identifier_candidate,
            }
        )

    capabilities: list[str] = []
    if capability_counts["temporal_dimension"] and capability_counts["numeric_measure"]:
        capabilities.append("time_series_analysis")
    if capability_counts["territorial_dimension"]:
        capabilities.append("territorial_analysis")
    if capability_counts["identifier_candidate"]:
        capabilities.append("entity_linkage_candidate")
    if capability_counts["identifier_candidate"] and capability_counts["numeric_measure"]:
        capabilities.append("transaction_or_registry_analysis")
    if capability_counts["territorial_dimension"] and capability_counts["numeric_measure"]:
        capabilities.append("territorial_metric_analysis")

    return {
        "sample_row_count": len(rows),
        "object_row_count": len(rows) - non_object_rows,
        "non_object_row_count": non_object_rows,
        "observed_field_count": len(field_profiles),
        "field_profiles": field_profiles,
        "capability_evidence_counts": dict(sorted(capability_counts.items())),
        "capabilities": capabilities,
        "pii_risk_counts": dict(sorted(pii_counts.items())),
    }


def score_profile(row_count: int | None, sample_size: int, profile: dict[str, Any], fully_ok: bool) -> dict[str, Any]:
    score = 10 if fully_ok else 2
    if row_count is not None and row_count > 0:
        score += min(25, int(5 * math.log10(max(1, row_count))))
    score += min(10, round(10 * profile["sample_row_count"] / max(1, sample_size)))
    counts = profile["capability_evidence_counts"]
    score += min(12, counts.get("numeric_measure", 0) * 3)
    score += min(12, counts.get("temporal_dimension", 0) * 6)
    score += min(15, counts.get("territorial_dimension", 0) * 5)
    score += min(10, counts.get("identifier_candidate", 0) * 2)
    if profile["observed_field_count"] >= 3:
        score += 4
    if profile["pii_risk_counts"]:
        score -= 3
    score = max(0, min(100, score))
    if score >= 65:
        tier = "promote_for_materialization_review"
    elif score >= 45:
        tier = "retain_for_use_case_review"
    else:
        tier = "catalog_only_until_more_evidence"
    return {
        "score": score,
        "tier": tier,
        "score_version": 1,
        "interpretation": "evidence_density_and_analytical_shape_not_subject_matter_quality",
        "auto_approve": False,
    }


def merge_retry_result(previous: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Merge a retry without ever discarding a previously successful stage."""
    merged = dict(previous)
    merged["retrieved_at"] = candidate.get("retrieved_at") or previous.get("retrieved_at")
    for stage in ("count_request", "sample_request"):
        old_receipt = previous.get(stage) or {}
        new_receipt = candidate.get(stage) or {}
        chosen = new_receipt if new_receipt.get("ok") else old_receipt
        chosen = dict(chosen)
        old_attempts = [dict(item, retry_run=0) for item in old_receipt.get("attempts") or []]
        new_attempts = [dict(item, retry_run=1) for item in new_receipt.get("attempts") or []]
        chosen["attempts"] = old_attempts + new_attempts
        merged[stage] = chosen
    if (candidate.get("count_request") or {}).get("ok"):
        merged["row_count"] = candidate.get("row_count")
    if (candidate.get("sample_request") or {}).get("ok"):
        merged["sample_response_sha256"] = candidate.get("sample_response_sha256")
        merged["value_profile"] = candidate.get("value_profile")
    count_ok = bool((merged.get("count_request") or {}).get("ok"))
    sample_ok = bool((merged.get("sample_request") or {}).get("ok"))
    merged["status"] = "ok" if count_ok and sample_ok else ("partial" if count_ok or sample_ok else "error")
    profile = merged.get("value_profile") or {}
    sample_size = int((merged.get("request_policy") or {}).get("sample_size") or 100)
    merged["utility_assessment"] = score_profile(merged.get("row_count"), sample_size, profile, count_ok and sample_ok)
    return merged


def audit_one(
    record: dict[str, Any],
    *,
    sample_size: int,
    timeout: float,
    retries: int,
    references: dict[str, set[str]],
    app_token: str | None,
) -> dict[str, Any]:
    dataset_id = record["dataset_id"]
    domain = record.get("domain") or "www.datos.gov.co"
    if domain == "datos.gov.co":
        domain = "www.datos.gov.co"
    base = f"https://{domain}/resource/{dataset_id}.json"
    count_url = base + "?" + urllib.parse.urlencode({"$select": "count(*)"})
    sample_url = base + "?" + urllib.parse.urlencode({"$select": ":*, *", "$limit": str(sample_size), "$order": ":id"})
    count_payload, count_receipt = request_json(count_url, timeout=timeout, retries=retries, app_token=app_token)
    sample_payload, sample_receipt = request_json(sample_url, timeout=timeout, retries=retries, app_token=app_token)

    row_count: int | None = None
    if isinstance(count_payload, list) and count_payload and isinstance(count_payload[0], dict):
        try:
            row_count = int(count_payload[0].get("count"))
        except (TypeError, ValueError):
            row_count = None
    rows = sample_payload if isinstance(sample_payload, list) else []
    profile = profile_rows(rows, references)
    fully_ok = bool(count_receipt["ok"] and sample_receipt["ok"])
    status = "ok" if fully_ok else ("partial" if count_receipt["ok"] or sample_receipt["ok"] else "error")
    resource = ((record.get("catalog") or {}).get("resource") or {})
    declared_fields = resource.get("columns_field_name") or []
    result = {
        "audit_version": 1,
        "dataset_id": dataset_id,
        "domain": domain,
        "retrieved_at": utc_now(),
        "status": status,
        "request_policy": {
            "sample_size": sample_size,
            "sample_order": ":id",
            "sample_select": ":*, *",
            "raw_values_retained": False,
            "authentication": "app_token_from_environment" if app_token else "public_unauthenticated",
        },
        "row_count": row_count,
        "sample_response_sha256": sample_receipt["response_sha256"],
        "count_request": count_receipt,
        "sample_request": sample_receipt,
        "source_claims": {
            "trust": "untrusted",
            "declared_field_count": len(declared_fields),
            "declared_field_names_sha256": stable_hash(declared_fields),
            "metadata_topics": metadata_topic_claims(record),
            "catalog_record_sha256": stable_hash(record.get("catalog")),
        },
        "value_profile": profile,
    }
    result["utility_assessment"] = score_profile(row_count, sample_size, profile, fully_ok)
    return result


def iter_catalog(path: Path) -> Iterable[dict[str, Any]]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                value = json.loads(line)
                if value.get("dataset_id"):
                    yield value


def initialize_database(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS results (dataset_id TEXT PRIMARY KEY, status TEXT NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    connection.commit()
    return connection


def export_results(connection: sqlite3.Connection, output_path: Path) -> dict[str, int]:
    counts: Counter[str] = Counter()
    with gzip.open(output_path, "wt", encoding="utf-8", compresslevel=6) as handle:
        for status, payload in connection.execute("SELECT status, payload FROM results ORDER BY dataset_id"):
            handle.write(payload)
            handle.write("\n")
            counts[status] += 1
    return dict(sorted(counts.items()))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Live value audit of every Socrata dataset in the local catalog export")
    parser.add_argument("--catalog", type=Path, default=Path("datos-gov-co-datasets.jsonl.gz"))
    parser.add_argument("--reference-dir", type=Path, default=Path("outputs/evidence-catalog-20260826-v2/raw_reference"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample-size", type=int, default=100)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--timeout", type=float, default=45.0)
    parser.add_argument("--retries", type=int, default=4)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--retry-errors", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    db_path = args.output / "audit-checkpoint.sqlite"
    output_path = args.output / "socrata-value-audit.jsonl.gz"
    manifest_path = args.output / "manifest.json"
    connection = initialize_database(db_path)
    completed_rows = {row[0]: {"status": row[1], "payload": row[2]} for row in connection.execute("SELECT dataset_id, status, payload FROM results")}
    completed = {dataset_id: row["status"] for dataset_id, row in completed_rows.items()}
    records = list(iter_catalog(args.catalog))
    if args.limit is not None:
        records = records[: args.limit]
    pending = [
        record
        for record in records
        if record["dataset_id"] not in completed or (args.retry_errors and completed[record["dataset_id"]] != "ok")
    ]
    references = load_reference_sets(args.reference_dir)
    app_token = os.environ.get("SOCRATA_APP_TOKEN")
    started_at = utc_now()
    print(
        json.dumps(
            {
                "event": "audit_start",
                "catalog_records": len(records),
                "already_checkpointed": len(records) - len(pending),
                "pending": len(pending),
                "workers": args.workers,
                "sample_size": args.sample_size,
                "authentication": "app_token_from_environment" if app_token else "public_unauthenticated",
            }
        ),
        flush=True,
    )
    status_counts: Counter[str] = Counter(completed.values())
    done_this_run = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                audit_one,
                record,
                sample_size=args.sample_size,
                timeout=args.timeout,
                retries=args.retries,
                references=references,
                app_token=app_token,
            ): record["dataset_id"]
            for record in pending
        }
        for future in concurrent.futures.as_completed(futures):
            dataset_id = futures[future]
            try:
                result = future.result()
            except Exception as exc:  # checkpoint unexpected worker failures too
                result = {
                    "audit_version": 1,
                    "dataset_id": dataset_id,
                    "retrieved_at": utc_now(),
                    "status": "error",
                    "unexpected_worker_error": {"kind": type(exc).__name__, "message": str(exc)[:500]},
                }
            if args.retry_errors and dataset_id in completed_rows:
                result = merge_retry_result(json.loads(completed_rows[dataset_id]["payload"]), result)
            payload = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            connection.execute(
                "INSERT OR REPLACE INTO results(dataset_id,status,payload,updated_at) VALUES(?,?,?,?)",
                (dataset_id, result["status"], payload, utc_now()),
            )
            connection.commit()
            status_counts[result["status"]] += 1
            done_this_run += 1
            if done_this_run % 100 == 0 or done_this_run == len(pending):
                with _PRINT_LOCK:
                    print(
                        json.dumps(
                            {
                                "event": "audit_progress",
                                "done_this_run": done_this_run,
                                "pending_at_start": len(pending),
                                "status_counts": dict(sorted(status_counts.items())),
                            }
                        ),
                        flush=True,
                    )

    exported_counts = export_results(connection, output_path)
    total = sum(exported_counts.values())
    tiers: Counter[str] = Counter()
    row_total = 0
    pii_records = 0
    for (payload,) in connection.execute("SELECT payload FROM results"):
        value = json.loads(payload)
        assessment = value.get("utility_assessment") or {}
        if assessment.get("tier"):
            tiers[assessment["tier"]] += 1
        if isinstance(value.get("row_count"), int):
            row_total += value["row_count"]
        if ((value.get("value_profile") or {}).get("pii_risk_counts") or {}):
            pii_records += 1
    manifest = {
        "audit_version": 1,
        "started_at": started_at,
        "finished_at": utc_now(),
        "catalog": str(args.catalog.resolve()),
        "reference_dir": str(args.reference_dir.resolve()),
        "output": str(output_path.resolve()),
        "checkpoint": str(db_path.resolve()),
        "catalog_records_selected": len(records),
        "records_exported": total,
        "status_counts": exported_counts,
        "utility_tier_counts": dict(sorted(tiers.items())),
        "reported_rows_across_successful_counts": row_total,
        "records_with_pii_risk_candidates": pii_records,
        "sample_size": args.sample_size,
        "workers": args.workers,
        "authentication": "app_token_from_environment" if app_token else "public_unauthenticated",
        "raw_values_retained": False,
        "output_sha256": hashlib.sha256(output_path.read_bytes()).hexdigest(),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"event": "audit_complete", **manifest}, ensure_ascii=False), flush=True)
    connection.close()
    return 0 if exported_counts.get("error", 0) == 0 else 2


if __name__ == "__main__":
    sys.exit(main())

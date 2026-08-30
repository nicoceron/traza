from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import shutil
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

import duckdb


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def stable_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    return " ".join(text.lower().split())


def iter_jsonl_gz(path: Path) -> Iterable[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def load_reference_rows(reference_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(reference_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            rows.extend(row for row in payload if isinstance(row, dict))
    return rows


def first_value(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if row.get(key) not in (None, ""):
            return row[key]
    return None


def territory_objects(reference_dir: Path) -> tuple[list[tuple], list[tuple], list[tuple]]:
    objects: dict[str, tuple] = {}
    links: dict[str, tuple] = {}
    assertions: dict[str, tuple] = {}
    now = utc_now()
    for row in load_reference_rows(reference_dir):
        department = first_value(row, "codigo_departamento", "cod_dpto")
        municipality = first_value(row, "codigo_municipio", "cod_mpio")
        center = first_value(row, "codigo_centro_poblado")
        candidates = [
            ("department", str(department).zfill(2) if department is not None else None, first_value(row, "nombre_departamento", "dpto")),
            ("municipality", str(municipality).zfill(5) if municipality is not None else None, first_value(row, "nombre_municipio", "nom_mpio")),
            ("population_center", str(center).zfill(8) if center is not None else None, first_value(row, "nombre_centro_poblado")),
        ]
        for level, code, label in candidates:
            if not code:
                continue
            object_id = f"territory:{level}:{code}"
            objects[object_id] = (
                object_id,
                "Territory",
                "world",
                f"{level}:{code}",
                "active_reference",
                "reference_snapshot",
                True,
                now,
                json.dumps({"level": level, "code": code, "label_sha256": stable_hash(label) if label else None}, sort_keys=True),
            )
            assertion_id = f"assertion:{stable_hash([object_id, 'reference_identity'])[:32]}"
            assertions[assertion_id] = (
                assertion_id,
                object_id,
                "reference_identity",
                json.dumps({"level": level, "code": code, "label_sha256": stable_hash(label) if label else None}, sort_keys=True),
                "reference_snapshot",
                "accepted_reference",
                True,
                None,
                now,
                None,
            )
        if municipality and department:
            source = f"territory:municipality:{str(municipality).zfill(5)}"
            target = f"territory:department:{str(department).zfill(2)}"
            link_id = f"link:{stable_hash([source, 'LOCATED_IN', target])[:32]}"
            links[link_id] = (link_id, source, "LOCATED_IN", target, "reference_snapshot", "accepted_reference", True, None, now)
        if center and municipality:
            source = f"territory:population_center:{str(center).zfill(8)}"
            target = f"territory:municipality:{str(municipality).zfill(5)}"
            link_id = f"link:{stable_hash([source, 'LOCATED_IN', target])[:32]}"
            links[link_id] = (link_id, source, "LOCATED_IN", target, "reference_snapshot", "accepted_reference", True, None, now)
    return list(objects.values()), list(links.values()), list(assertions.values())


def build_rows(audit_path: Path, reference_dir: Path) -> dict[str, list[tuple]]:
    objects, links, assertions = territory_objects(reference_dir)
    evidence: list[tuple] = []
    reviews: list[tuple] = []
    errors: list[tuple] = []
    now = utc_now()
    for audit in iter_jsonl_gz(audit_path):
        dataset_id = audit["dataset_id"]
        dataset_object_id = f"dataset:socrata:{dataset_id}"
        evidence_id = f"evidence:socrata-audit-v{audit.get('audit_version', 1)}:{dataset_id}"
        status = audit.get("status", "error")
        assessment = audit.get("utility_assessment") or {}
        profile = audit.get("value_profile") or {}
        request_policy = audit.get("request_policy") or {}
        objects.append(
            (
                dataset_object_id,
                "Dataset",
                "catalog",
                f"Socrata dataset {dataset_id}",
                status,
                "source_observation",
                status == "ok",
                audit.get("retrieved_at") or now,
                json.dumps({"source_system": "datos.gov.co", "source_dataset_id": dataset_id}, sort_keys=True),
            )
        )
        objects.append(
            (
                evidence_id,
                "EvidenceProfile",
                "catalog",
                f"Value audit {dataset_id}",
                status,
                "source_observation",
                False,
                audit.get("retrieved_at") or now,
                json.dumps(
                    {
                        "sample_response_sha256": audit.get("sample_response_sha256"),
                        "sample_size": request_policy.get("sample_size"),
                        "raw_values_retained": False,
                    },
                    sort_keys=True,
                ),
            )
        )
        link_id = f"link:{stable_hash([dataset_object_id, 'SUPPORTED_BY', evidence_id])[:32]}"
        links.append((link_id, dataset_object_id, "SUPPORTED_BY", evidence_id, "source_observation", "observed", False, evidence_id, audit.get("retrieved_at") or now))
        evidence.append(
            (
                evidence_id,
                dataset_object_id,
                "socrata_live_value_profile",
                f"datos.gov.co/resource/{dataset_id}",
                audit.get("sample_response_sha256"),
                request_policy.get("sample_size"),
                profile.get("sample_row_count"),
                False,
                status,
                audit.get("retrieved_at") or now,
            )
        )
        base_assertions = [
            ("row_count", audit.get("row_count"), "source_observation", "observed"),
            ("analytical_utility_score", assessment.get("score"), "machine_candidate", "review_required"),
            ("analytical_utility_tier", assessment.get("tier"), "machine_candidate", "review_required"),
            ("pii_risk_counts", profile.get("pii_risk_counts") or {}, "machine_candidate", "review_required"),
        ]
        for predicate, value, trust_class, assertion_status in base_assertions:
            assertion_id = f"assertion:{stable_hash([dataset_object_id, predicate, value])[:32]}"
            assertions.append(
                (
                    assertion_id,
                    dataset_object_id,
                    predicate,
                    json.dumps(value, ensure_ascii=False, sort_keys=True),
                    trust_class,
                    assertion_status,
                    False,
                    evidence_id,
                    audit.get("retrieved_at") or now,
                    None,
                )
            )
        for capability in profile.get("capabilities") or []:
            assertion_id = f"assertion:{stable_hash([dataset_object_id, 'capability_candidate', capability])[:32]}"
            assertions.append(
                (assertion_id, dataset_object_id, "capability_candidate", json.dumps(capability), "machine_candidate", "review_required", False, evidence_id, audit.get("retrieved_at") or now, None)
            )
        for topic in ((audit.get("source_claims") or {}).get("metadata_topics") or []):
            assertion_id = f"assertion:{stable_hash([dataset_object_id, 'topic_claim', topic.get('topic')])[:32]}"
            assertions.append(
                (assertion_id, dataset_object_id, "topic_claim", json.dumps(topic.get("topic")), "source_claim", "untrusted", False, evidence_id, audit.get("retrieved_at") or now, None)
            )

        counts = profile.get("capability_evidence_counts") or {}
        candidate_specs: list[tuple[str, str]] = []
        if counts.get("temporal_dimension") and counts.get("numeric_measure"):
            candidate_specs.append(("MetricSeriesCandidate", "time_series_shape"))
        if counts.get("territorial_dimension") and counts.get("numeric_measure"):
            candidate_specs.append(("TerritorialObservationCandidate", "territorial_metric_shape"))
        if counts.get("identifier_candidate"):
            candidate_specs.append(("EntityRegisterCandidate", "entity_register_shape"))
        for object_type, reason in candidate_specs:
            candidate_id = f"candidate:{object_type}:{dataset_id}"
            objects.append((candidate_id, object_type, "analytical", f"{object_type} {dataset_id}", "review_required", "machine_candidate", False, audit.get("retrieved_at") or now, json.dumps({"reason": reason}, sort_keys=True)))
            for predicate, target in (("DERIVED_FROM", dataset_object_id), ("SUPPORTED_BY", evidence_id)):
                candidate_link_id = f"link:{stable_hash([candidate_id, predicate, target])[:32]}"
                links.append((candidate_link_id, candidate_id, predicate, target, "machine_candidate", "review_required", False, evidence_id, audit.get("retrieved_at") or now))

        if assessment.get("tier") == "promote_for_materialization_review":
            priority = 100 - int(assessment.get("score") or 0)
            review_id = f"review:{stable_hash([dataset_id, 'materialization'])[:32]}"
            reviews.append((review_id, dataset_object_id, "REQUEST_MATERIALIZATION", priority, "pending", "high_evidence_density", evidence_id, now))
        if profile.get("pii_risk_counts"):
            review_id = f"review:{stable_hash([dataset_id, 'pii'])[:32]}"
            reviews.append((review_id, dataset_object_id, "PRIVACY_REVIEW", 0, "pending", "potential_personal_data_detected", evidence_id, now))

        if status != "ok":
            for stage in ("count_request", "sample_request"):
                receipt = audit.get(stage) or {}
                if receipt.get("ok"):
                    continue
                error_id = f"error:{stable_hash([dataset_id, stage, receipt.get('attempts')])[:32]}"
                errors.append((error_id, dataset_object_id, stage, status, json.dumps(receipt.get("attempts") or [], ensure_ascii=False, sort_keys=True), now))
    return {
        "objects": objects,
        "links": links,
        "assertions": assertions,
        "evidence": evidence,
        "review_queue": reviews,
        "audit_errors": errors,
    }


def create_database(output: Path, contract: dict[str, Any], rows: dict[str, list[tuple]]) -> dict[str, int]:
    output.mkdir(parents=True, exist_ok=True)
    database_path = output / "pilot-ontology.duckdb"
    if database_path.exists():
        database_path.unlink()
    connection = duckdb.connect(str(database_path))
    connection.execute("CREATE TABLE ontology_object_types(name VARCHAR, layer VARCHAR, identity_rule VARCHAR, restricted BOOLEAN, definition_json JSON)")
    connection.execute("CREATE TABLE ontology_link_types(name VARCHAR, from_types_json JSON, to_types_json JSON, cardinality VARCHAR, requires_review BOOLEAN, restricted BOOLEAN, definition_json JSON)")
    connection.execute("CREATE TABLE ontology_action_types(name VARCHAR, writes_json JSON, requires_json JSON, restricted BOOLEAN, definition_json JSON)")
    for item in contract["object_types"]:
        connection.execute("INSERT INTO ontology_object_types VALUES (?,?,?,?,?)", [item["name"], item["layer"], item["identity_rule"], bool(item.get("restricted")), json.dumps(item, sort_keys=True)])
    for item in contract["link_types"]:
        connection.execute("INSERT INTO ontology_link_types VALUES (?,?,?,?,?,?,?)", [item["name"], json.dumps(item["from"]), json.dumps(item["to"]), item["cardinality"], bool(item.get("requires_review")), bool(item.get("restricted")), json.dumps(item, sort_keys=True)])
    for item in contract["action_types"]:
        connection.execute("INSERT INTO ontology_action_types VALUES (?,?,?,?,?)", [item["name"], json.dumps(item["writes"]), json.dumps(item["requires"]), bool(item.get("restricted")), json.dumps(item, sort_keys=True)])
    connection.execute("CREATE TABLE objects(object_id VARCHAR PRIMARY KEY, object_type VARCHAR, layer VARCHAR, display_label VARCHAR, state VARCHAR, trust_class VARCHAR, auto_usable BOOLEAN, observed_at TIMESTAMP, properties_json JSON)")
    connection.execute("CREATE TABLE links(link_id VARCHAR PRIMARY KEY, from_object_id VARCHAR, link_type VARCHAR, to_object_id VARCHAR, trust_class VARCHAR, status VARCHAR, auto_usable BOOLEAN, evidence_id VARCHAR, observed_at TIMESTAMP)")
    connection.execute("CREATE TABLE assertions(assertion_id VARCHAR PRIMARY KEY, subject_object_id VARCHAR, predicate VARCHAR, value_json JSON, trust_class VARCHAR, status VARCHAR, auto_usable BOOLEAN, evidence_id VARCHAR, observed_at TIMESTAMP, valid_time_json JSON)")
    connection.execute("CREATE TABLE evidence(evidence_id VARCHAR PRIMARY KEY, subject_object_id VARCHAR, evidence_type VARCHAR, source_locator VARCHAR, response_sha256 VARCHAR, sample_size_requested BIGINT, rows_observed BIGINT, raw_values_retained BOOLEAN, status VARCHAR, observed_at TIMESTAMP)")
    connection.execute("CREATE TABLE review_queue(review_id VARCHAR PRIMARY KEY, subject_object_id VARCHAR, requested_action VARCHAR, priority INTEGER, status VARCHAR, reason VARCHAR, evidence_id VARCHAR, created_at TIMESTAMP)")
    connection.execute("CREATE TABLE audit_errors(error_id VARCHAR PRIMARY KEY, subject_object_id VARCHAR, stage VARCHAR, dataset_status VARCHAR, attempts_json JSON, created_at TIMESTAMP)")
    schemas = {
        "objects": 9,
        "links": 9,
        "assertions": 10,
        "evidence": 10,
        "review_queue": 8,
        "audit_errors": 6,
    }
    for table, values in rows.items():
        if values:
            placeholders = ",".join("?" for _ in range(schemas[table]))
            connection.executemany(f"INSERT INTO {table} VALUES ({placeholders})", values)
    connection.execute("CREATE VIEW promoted_materialization_candidates AS SELECT o.*, r.priority, r.reason FROM objects o JOIN review_queue r ON r.subject_object_id=o.object_id WHERE r.requested_action='REQUEST_MATERIALIZATION' AND r.status='pending'")
    connection.execute("CREATE VIEW unresolved_semantic_candidates AS SELECT * FROM assertions WHERE trust_class IN ('source_claim','machine_candidate') AND auto_usable=false")
    connection.execute("CREATE VIEW privacy_review_queue AS SELECT * FROM review_queue WHERE requested_action='PRIVACY_REVIEW' AND status='pending'")
    tables = ["ontology_object_types", "ontology_link_types", "ontology_action_types", *rows.keys()]
    counts = {table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in tables}
    for table in tables:
        connection.execute(f"COPY {table} TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [str(output / f"{table}.parquet")])
    connection.close()
    return counts


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the Pilot operational ontology from the completed Socrata value audit")
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--reference-dir", type=Path, default=Path("outputs/evidence-catalog-20260826-v2/raw_reference"))
    parser.add_argument("--contract", type=Path, default=Path(__file__).with_name("ontology_contract.json"))
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    rows = build_rows(args.audit, args.reference_dir)
    counts = create_database(args.output, contract, rows)
    shutil.copy2(args.contract, args.output / "ontology_contract.json")
    manifest = {
        "build_version": 1,
        "built_at": utc_now(),
        "audit": str(args.audit.resolve()),
        "audit_sha256": hashlib.sha256(args.audit.read_bytes()).hexdigest(),
        "reference_dir": str(args.reference_dir.resolve()),
        "contract_sha256": hashlib.sha256(args.contract.read_bytes()).hexdigest(),
        "counts": counts,
        "policy": {"raw_values_retained": False, "source_claims_auto_usable": False, "machine_candidates_auto_usable": False},
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

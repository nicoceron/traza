from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import duckdb


def validate(output: Path) -> dict:
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    connection = duckdb.connect(str(output / "pilot-ontology.duckdb"), read_only=True)
    checks: dict[str, object] = {}
    failures: list[str] = []
    for table, expected in manifest["counts"].items():
        actual = connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        parquet = connection.execute("SELECT count(*) FROM read_parquet(?)", [str(output / f"{table}.parquet")]).fetchone()[0]
        checks[f"{table}_rows"] = actual
        checks[f"{table}_parquet_rows"] = parquet
        if actual != expected or parquet != expected:
            failures.append(f"count_mismatch:{table}:manifest={expected}:db={actual}:parquet={parquet}")
    scalar_checks = {
        "orphan_link_sources": "SELECT count(*) FROM links l LEFT JOIN objects o ON o.object_id=l.from_object_id WHERE o.object_id IS NULL",
        "orphan_link_targets": "SELECT count(*) FROM links l LEFT JOIN objects o ON o.object_id=l.to_object_id WHERE o.object_id IS NULL",
        "orphan_assertion_subjects": "SELECT count(*) FROM assertions a LEFT JOIN objects o ON o.object_id=a.subject_object_id WHERE o.object_id IS NULL",
        "orphan_evidence_subjects": "SELECT count(*) FROM evidence e LEFT JOIN objects o ON o.object_id=e.subject_object_id WHERE o.object_id IS NULL",
        "undefined_object_types": "SELECT count(*) FROM objects o LEFT JOIN ontology_object_types t ON t.name=o.object_type WHERE t.name IS NULL",
        "undefined_link_types": "SELECT count(*) FROM links l LEFT JOIN ontology_link_types t ON t.name=l.link_type WHERE t.name IS NULL",
        "auto_usable_untrusted_assertions": "SELECT count(*) FROM assertions WHERE trust_class IN ('source_claim','machine_candidate') AND auto_usable=true",
        "auto_usable_untrusted_links": "SELECT count(*) FROM links WHERE trust_class IN ('source_claim','machine_candidate') AND auto_usable=true",
        "evidence_with_raw_values": "SELECT count(*) FROM evidence WHERE raw_values_retained=true",
        "review_items_without_evidence": "SELECT count(*) FROM review_queue r LEFT JOIN evidence e ON e.evidence_id=r.evidence_id WHERE e.evidence_id IS NULL",
        "audit_errors": "SELECT count(*) FROM audit_errors",
    }
    for name, query in scalar_checks.items():
        value = connection.execute(query).fetchone()[0]
        checks[name] = value
        if name != "audit_errors" and value != 0:
            failures.append(f"{name}:{value}")
    checks["audit_sha256_matches"] = hashlib.sha256(Path(manifest["audit"]).read_bytes()).hexdigest() == manifest["audit_sha256"]
    if not checks["audit_sha256_matches"]:
        failures.append("audit_sha256_mismatch")
    connection.close()
    report = {"status": "pass" if not failures else "fail", "checks": checks, "failures": failures}
    (output / "validation-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = validate(args.output)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())

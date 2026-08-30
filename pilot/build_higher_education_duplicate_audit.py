#!/usr/bin/env python3
"""Find higher-education publishers and connect them to duplicate evidence.

Publisher and title strings remain untrusted source claims. The reviewed owner
mapping is checked against the live MEN/SNIES reference dataset, then joined to
the already captured live duplicate-content fingerprints. No source dataset is
deleted or automatically merged.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


REFERENCE_FIELDS = [
    "c_digo_instituci_n",
    "nombre_instituci_n",
    "principal_seccional",
    "naturaleza_jur_dica",
    "sector",
    "car_cter_acad_mico",
    "departamento_domicilio",
    "municipio_domicilio",
    "estado",
    "fecha_actualizacion",
    "p_gina_web",
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def stable_hash(*parts: Any) -> str:
    return hashlib.sha256(canonical_json(parts).encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalized_name(value: str | None, strip_location: bool = False) -> str:
    text = str(value or "")
    if strip_location:
        text = text.split(",", 1)[0]
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def fetch_json(url: str) -> tuple[Any, dict[str, Any]]:
    requested_at = utc_now()
    request = urllib.request.Request(url, headers={"User-Agent": "col-data-engine/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read()
        status = response.status
        final_url = response.geturl()
    return json.loads(body), {
        "requested_at": requested_at,
        "url": final_url,
        "http_status": status,
        "response_bytes": len(body),
        "response_sha256": hashlib.sha256(body).hexdigest(),
    }


def metadata_map(classification: dict[str, Any]) -> dict[str, str]:
    return {
        str(row.get("key")): str(row.get("value") or "")
        for row in classification.get("domain_metadata") or []
        if isinstance(row, dict) and row.get("key")
    }


def read_catalog(path: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for ordinal, line in enumerate(handle, 1):
            source = json.loads(line)
            catalog = source.get("catalog") or {}
            resource = catalog.get("resource") or {}
            classification = catalog.get("classification") or {}
            owner = catalog.get("owner") or {}
            declared = source.get("metadata") or {}
            domain_metadata = metadata_map(classification)
            dataset_id = str(source.get("dataset_id") or resource.get("id") or declared.get("id") or "")
            row = {
                "catalog_ordinal": ordinal,
                "dataset_id": dataset_id,
                "owner_id": str(owner.get("id") or ""),
                "owner_name_untrusted": str(owner.get("display_name") or ""),
                "title_untrusted": str(resource.get("name") or declared.get("name") or ""),
                "description_untrusted": str(resource.get("description") or declared.get("description") or ""),
                "attribution_untrusted": str(resource.get("attribution") or declared.get("attribution") or ""),
                "entity_name_untrusted": domain_metadata.get("Información-de-la-Entidad_Nombre-de-la-Entidad", ""),
                "entity_sector_untrusted": domain_metadata.get("Información-de-la-Entidad_Sector", ""),
                "category_untrusted": str(classification.get("domain_category") or declared.get("category") or ""),
                "permalink": str(catalog.get("permalink") or source.get("metadata_endpoint") or ""),
                "catalog_record_sha256": hashlib.sha256(canonical_json(source).encode("utf-8")).hexdigest(),
            }
            if not dataset_id or dataset_id in by_id:
                raise ValueError(f"missing or duplicate dataset ID at catalog ordinal {ordinal}: {dataset_id!r}")
            rows.append(row)
            by_id[dataset_id] = row
    return rows, by_id


def load_fingerprints(path: Path) -> list[dict[str, Any]]:
    import duckdb

    connection = duckdb.connect(str(path), read_only=True)
    columns = [row[0] for row in connection.execute("DESCRIBE dataset_fingerprints").fetchall()]
    values = connection.execute("SELECT * FROM dataset_fingerprints ORDER BY dataset_id").fetchall()
    connection.close()
    return [dict(zip(columns, row, strict=True)) for row in values]


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def cluster_fingerprints(
    fingerprints: list[dict[str, Any]],
    catalog_by_id: dict[str, dict[str, Any]],
    publisher_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in fingerprints:
        if row.get("full_content_hash"):
            evidence_kind = "verified_full_content_hash"
            content_hash = row["full_content_hash"]
        elif row.get("combined_sample_hash") and row.get("dataset_status") == "sampled":
            evidence_kind = "three_window_sample_hash"
            content_hash = row["combined_sample_hash"]
        else:
            continue
        key = (
            evidence_kind,
            row.get("duplicate_group_id"),
            row.get("observed_field_signature"),
            row.get("row_count"),
            content_hash,
        )
        grouped[key].append(row)

    output: list[dict[str, Any]] = []
    for key, members in grouped.items():
        evidence_kind, duplicate_group_id, field_signature, row_count, content_hash = key
        if len(members) < 2:
            continue
        member_catalog = [catalog_by_id[row["dataset_id"]] for row in members]
        institution_members = [row for row in member_catalog if row["owner_id"] in publisher_map]
        if not institution_members:
            continue
        owner_ids = sorted({row["owner_id"] for row in member_catalog})
        institutions = sorted({publisher_map[row["owner_id"]]["institution"] for row in institution_members})
        if len(owner_ids) == 1:
            scope = "same_publisher"
        elif len(institutions) == 1 and all(row["owner_id"] in publisher_map for row in member_catalog):
            scope = "same_institution_multiple_accounts"
        elif len(institutions) > 1:
            scope = "cross_institution"
        else:
            scope = "institution_to_external_publisher"

        if evidence_kind == "three_window_sample_hash":
            disposition = "strong_sample_duplicate_review"
        elif scope in {"same_publisher", "same_institution_multiple_accounts"}:
            disposition = "manual_consolidation_candidate"
        else:
            disposition = "do_not_delete_cross_publisher_or_template"

        dataset_ids = sorted(row["dataset_id"] for row in members)
        cluster_id = "higher_ed_duplicate_cluster:" + stable_hash(
            evidence_kind, duplicate_group_id, row_count, content_hash, dataset_ids
        )
        output.append({
            "cluster_id": cluster_id,
            "evidence_kind": evidence_kind,
            "scope": scope,
            "duplicate_group_id": duplicate_group_id,
            "observed_field_signature": field_signature,
            "row_count": row_count,
            "member_count": len(members),
            "institution_member_count": len(institution_members),
            "distinct_owner_count": len(owner_ids),
            "distinct_institution_count": len(institutions),
            "owner_ids_json": canonical_json(owner_ids),
            "institutions_json": canonical_json(institutions),
            "dataset_ids_json": canonical_json(dataset_ids),
            "titles_untrusted_json": canonical_json(sorted({row["title_untrusted"] for row in member_catalog})),
            "content_hash": content_hash,
            "disposition": disposition,
            "review_required": True,
            "auto_merge": False,
            "auto_delete": False,
        })
    return sorted(output, key=lambda row: (-row["member_count"], row["cluster_id"]))


def build_database(output: Path, tables: dict[str, list[dict[str, Any]]]) -> None:
    import duckdb

    database = output / "higher-education-duplicate-audit.duckdb"
    database.unlink(missing_ok=True)
    connection = duckdb.connect(str(database))
    schemas = {
        "snies_reference": "reference_row_id VARCHAR PRIMARY KEY, institution_group_id VARCHAR, snies_code VARCHAR, institution_name VARCHAR, principal_seccional VARCHAR, legal_nature VARCHAR, sector VARCHAR, academic_character VARCHAR, department VARCHAR, municipality VARCHAR, status VARCHAR, updated_claim VARCHAR, website_untrusted VARCHAR",
        "snies_institutions": "institution_group_id VARCHAR PRIMARY KEY, institution_name VARCHAR, grouping_basis VARCHAR, reference_row_count BIGINT, snies_codes_json JSON, principal_seccional_values_json JSON, legal_natures_json JSON, sectors_json JSON, academic_characters_json JSON, departments_json JSON, municipalities_json JSON, statuses_json JSON, websites_untrusted_json JSON, directly_represented_by_catalog_publisher BOOLEAN, publisher_owner_ids_json JSON, review_required BOOLEAN, auto_merge BOOLEAN",
        "publishers": "owner_id VARCHAR PRIMARY KEY, owner_name_untrusted VARCHAR, institution_group_id VARCHAR, institution VARCHAR, institution_type VARCHAR, classification_basis VARCHAR, snies_codes_json JSON, snies_reference_rows BIGINT, source_dataset_count BIGINT, education_category_count BIGINT, structural_duplicate_audit_count BIGINT, full_hashed_count BIGINT, sampled_count BIGINT, duplicate_cluster_count BIGINT, verified_full_duplicate_cluster_count BIGINT, sample_only_duplicate_cluster_count BIGINT, duplicate_member_dataset_count BIGINT, unaudited_unique_structure_count BIGINT, metadata_conflict_count BIGINT, review_required BOOLEAN, auto_merge BOOLEAN, auto_delete BOOLEAN",
        "institution_datasets": "catalog_ordinal BIGINT, dataset_id VARCHAR PRIMARY KEY, owner_id VARCHAR, owner_name_untrusted VARCHAR, institution VARCHAR, institution_type VARCHAR, title_untrusted VARCHAR, description_untrusted VARCHAR, attribution_untrusted VARCHAR, entity_name_untrusted VARCHAR, entity_sector_untrusted VARCHAR, category_untrusted VARCHAR, permalink VARCHAR, catalog_record_sha256 VARCHAR, publisher_match_basis VARCHAR, metadata_conflict BOOLEAN, duplicate_audit_covered BOOLEAN, duplicate_group_id VARCHAR, duplicate_audit_status VARCHAR, observed_row_count BIGINT, duplicate_cluster_ids_json JSON, review_required BOOLEAN, auto_merge BOOLEAN, auto_delete BOOLEAN",
        "duplicate_clusters": "cluster_id VARCHAR PRIMARY KEY, evidence_kind VARCHAR, scope VARCHAR, duplicate_group_id VARCHAR, observed_field_signature VARCHAR, row_count BIGINT, member_count BIGINT, institution_member_count BIGINT, distinct_owner_count BIGINT, distinct_institution_count BIGINT, owner_ids_json JSON, institutions_json JSON, dataset_ids_json JSON, titles_untrusted_json JSON, content_hash VARCHAR, disposition VARCHAR, review_required BOOLEAN, auto_merge BOOLEAN, auto_delete BOOLEAN",
        "metadata_conflicts": "dataset_id VARCHAR PRIMARY KEY, owner_id VARCHAR, mapped_institution VARCHAR, attribution_untrusted VARCHAR, entity_name_untrusted VARCHAR, conflicting_reference_names_json JSON, review_required BOOLEAN",
        "publisher_discovery": "owner_id VARCHAR PRIMARY KEY, owner_name_untrusted VARCHAR, source_dataset_count BIGINT, education_category_count BIGINT, exact_snies_identity_matches_json JSON, direct_institution_identity_signal BOOLEAN, mapped_publisher BOOLEAN, discovery_disposition VARCHAR, review_required BOOLEAN",
    }
    for table, schema in schemas.items():
        connection.execute(f"CREATE TABLE {table}({schema})")
        rows = tables[table]
        if rows:
            fields = [column[0] for column in connection.execute(f"DESCRIBE {table}").fetchall()]
            placeholders = ",".join("?" for _ in fields)
            connection.executemany(
                f"INSERT INTO {table} VALUES ({placeholders})",
                [[row.get(field) for field in fields] for row in rows],
            )
    connection.execute("CREATE VIEW manual_consolidation_review AS SELECT * FROM duplicate_clusters WHERE disposition='manual_consolidation_candidate'")
    connection.execute("CREATE VIEW cross_publisher_template_review AS SELECT * FROM duplicate_clusters WHERE scope IN ('cross_institution','institution_to_external_publisher')")
    connection.execute("CREATE VIEW publisher_review_queue AS SELECT * FROM publishers WHERE review_required=true")
    for table in schemas:
        connection.execute(f"COPY {table} TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [str(output / f"{table}.parquet")])
    connection.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path, default=Path("datos-gov-co-datasets.jsonl.gz"))
    parser.add_argument("--duplicate-db", type=Path, default=Path("outputs/duplicate-content-audit-20260826/merged/duplicate-content-audit.duckdb"))
    parser.add_argument("--contract", type=Path, default=Path(__file__).with_name("higher_education_publisher_contract.json"))
    parser.add_argument("--output", type=Path, default=Path("outputs/higher-education-duplicate-audit-20260827"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    publishers_seed = contract["publishers"]
    publisher_map = {row["owner_id"]: row for row in publishers_seed}
    if len(publisher_map) != len(publishers_seed):
        raise ValueError("duplicate owner_id in publisher contract")

    catalog, catalog_by_id = read_catalog(args.catalog)
    fingerprints = load_fingerprints(args.duplicate_db)
    fingerprint_by_dataset = {row["dataset_id"]: row for row in fingerprints}
    if len(fingerprint_by_dataset) != len(fingerprints):
        raise ValueError("duplicate dataset ID in duplicate fingerprint database")

    select = ",".join(REFERENCE_FIELDS)
    query = urllib.parse.urlencode({"$select": select, "$limit": 500, "$order": "c_digo_instituci_n"})
    reference_url = f"https://www.datos.gov.co/resource/{contract['reference_dataset_id']}.json?{query}"
    reference_source, reference_receipt = fetch_json(reference_url)
    reference_rows: list[dict[str, Any]] = []
    reference_names: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for index, row in enumerate(reference_source):
        name = str(row.get("nombre_instituci_n") or "")
        institution_group_id = "snies_institution:" + stable_hash("exact_reference_name", normalized_name(name))
        normalized = {
            "reference_row_id": "snies_reference:" + stable_hash(index, row),
            "institution_group_id": institution_group_id,
            "snies_code": str(row.get("c_digo_instituci_n") or ""),
            "institution_name": name,
            "principal_seccional": str(row.get("principal_seccional") or ""),
            "legal_nature": str(row.get("naturaleza_jur_dica") or ""),
            "sector": str(row.get("sector") or ""),
            "academic_character": str(row.get("car_cter_acad_mico") or ""),
            "department": str(row.get("departamento_domicilio") or ""),
            "municipality": str(row.get("municipio_domicilio") or ""),
            "status": str(row.get("estado") or ""),
            "updated_claim": str(row.get("fecha_actualizacion") or ""),
            "website_untrusted": str(row.get("p_gina_web") or ""),
        }
        reference_rows.append(normalized)
        reference_names[normalized_name(name)].append(normalized)

    publisher_ids_by_institution: dict[str, list[str]] = defaultdict(list)
    for row in publishers_seed:
        publisher_ids_by_institution[normalized_name(row["institution"])].append(row["owner_id"])
    snies_institutions: list[dict[str, Any]] = []
    for name_key, rows in sorted(reference_names.items()):
        publisher_ids = sorted(publisher_ids_by_institution.get(name_key, []))
        snies_institutions.append({
            "institution_group_id": rows[0]["institution_group_id"],
            "institution_name": rows[0]["institution_name"],
            "grouping_basis": "exact_normalized_reference_name",
            "reference_row_count": len(rows),
            "snies_codes_json": canonical_json(sorted({row["snies_code"] for row in rows})),
            "principal_seccional_values_json": canonical_json(sorted({row["principal_seccional"] for row in rows})),
            "legal_natures_json": canonical_json(sorted({row["legal_nature"] for row in rows})),
            "sectors_json": canonical_json(sorted({row["sector"] for row in rows})),
            "academic_characters_json": canonical_json(sorted({row["academic_character"] for row in rows})),
            "departments_json": canonical_json(sorted({row["department"] for row in rows})),
            "municipalities_json": canonical_json(sorted({row["municipality"] for row in rows})),
            "statuses_json": canonical_json(sorted({row["status"] for row in rows})),
            "websites_untrusted_json": canonical_json(sorted({row["website_untrusted"] for row in rows})),
            "directly_represented_by_catalog_publisher": bool(publisher_ids),
            "publisher_owner_ids_json": canonical_json(publisher_ids),
            "review_required": True,
            "auto_merge": False,
        })

    missing_reference = sorted({row["institution"] for row in publishers_seed if normalized_name(row["institution"]) not in reference_names})
    if missing_reference:
        raise ValueError(f"publisher contract institutions missing from live reference: {missing_reference}")

    selected_catalog = [row for row in catalog if row["owner_id"] in publisher_map]
    missing_publishers = sorted(set(publisher_map) - {row["owner_id"] for row in selected_catalog})
    if missing_publishers:
        raise ValueError(f"contract publisher accounts missing from catalog: {missing_publishers}")

    owners: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in catalog:
        owners[row["owner_id"]].append(row)
    institution_identity_pattern = re.compile(
        r"\b(universidad|institucion universitaria|politecnico colombiano|colegio mayor|"
        r"escuela superior de administracion publica|servicio nacional de aprendizaje|"
        r"instituto de educacion tecnica profesional|unidades tecnologicas|"
        r"instituto tecnologico metropolitano|instituto tecnico nacional de comercio|"
        r"instituto tolimense de formacion tecnica profesional|"
        r"instituto nacional de formacion tecnica profesional|escuela nacional del deporte|"
        r"escuela tecnologica instituto tecnico central|instituto departamental de bellas artes)\b"
    )
    discovery_rows: list[dict[str, Any]] = []
    for owner_id, datasets in sorted(owners.items()):
        exact_matches: set[str] = set()
        identity_claims: set[str] = set()
        for row in datasets:
            identity_claims.update({
                row["owner_name_untrusted"],
                row["attribution_untrusted"],
                row["entity_name_untrusted"],
            })
        for claim in identity_claims:
            claim_name = normalized_name(claim, strip_location=True)
            exact_matches.update(reference["institution_name"] for reference in reference_names.get(claim_name, []))
        identity_blob = normalized_name(" ".join(sorted(identity_claims)))
        direct_signal = bool(institution_identity_pattern.search(identity_blob))
        mapped = owner_id in publisher_map
        if mapped:
            disposition = "mapped_institution_publisher"
        elif exact_matches:
            disposition = "unresolved_exact_snies_identity"
        elif direct_signal:
            disposition = "unresolved_direct_institution_identity"
        else:
            disposition = "no_institution_identity_evidence"
        owner_names = Counter(row["owner_name_untrusted"] for row in datasets)
        discovery_rows.append({
            "owner_id": owner_id,
            "owner_name_untrusted": owner_names.most_common(1)[0][0],
            "source_dataset_count": len(datasets),
            "education_category_count": sum(row["category_untrusted"] == "Educación" for row in datasets),
            "exact_snies_identity_matches_json": canonical_json(sorted(exact_matches)),
            "direct_institution_identity_signal": direct_signal,
            "mapped_publisher": mapped,
            "discovery_disposition": disposition,
            "review_required": mapped or disposition.startswith("unresolved_"),
        })
    unresolved_discovery = [row for row in discovery_rows if row["discovery_disposition"].startswith("unresolved_")]

    clusters = cluster_fingerprints(fingerprints, catalog_by_id, publisher_map)
    cluster_ids_by_dataset: dict[str, list[str]] = defaultdict(list)
    for cluster in clusters:
        for dataset_id in json.loads(cluster["dataset_ids_json"]):
            cluster_ids_by_dataset[dataset_id].append(cluster["cluster_id"])

    institution_datasets: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for row in selected_catalog:
        seed = publisher_map[row["owner_id"]]
        mapped_name = normalized_name(seed["institution"])
        conflicting_names: set[str] = set()
        for claim in (row["attribution_untrusted"], row["entity_name_untrusted"]):
            claim_name = normalized_name(claim, strip_location=True)
            for reference in reference_names.get(claim_name, []):
                if normalized_name(reference["institution_name"]) != mapped_name:
                    conflicting_names.add(reference["institution_name"])
        fingerprint = fingerprint_by_dataset.get(row["dataset_id"])
        metadata_conflict = bool(conflicting_names)
        if metadata_conflict:
            conflicts.append({
                "dataset_id": row["dataset_id"],
                "owner_id": row["owner_id"],
                "mapped_institution": seed["institution"],
                "attribution_untrusted": row["attribution_untrusted"],
                "entity_name_untrusted": row["entity_name_untrusted"],
                "conflicting_reference_names_json": canonical_json(sorted(conflicting_names)),
                "review_required": True,
            })
        institution_datasets.append({
            **row,
            "institution": seed["institution"],
            "institution_type": seed["institution_type"],
            "publisher_match_basis": seed["basis"],
            "metadata_conflict": metadata_conflict,
            "duplicate_audit_covered": fingerprint is not None,
            "duplicate_group_id": fingerprint.get("duplicate_group_id") if fingerprint else None,
            "duplicate_audit_status": fingerprint.get("dataset_status") if fingerprint else None,
            "observed_row_count": fingerprint.get("row_count") if fingerprint else None,
            "duplicate_cluster_ids_json": canonical_json(sorted(cluster_ids_by_dataset.get(row["dataset_id"], []))),
            "review_required": True,
            "auto_merge": False,
            "auto_delete": False,
        })

    publisher_rows: list[dict[str, Any]] = []
    datasets_by_owner: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in institution_datasets:
        datasets_by_owner[row["owner_id"]].append(row)
    for owner_id, seed in sorted(publisher_map.items()):
        datasets = datasets_by_owner[owner_id]
        relevant_clusters = [
            cluster for cluster in clusters
            if owner_id in json.loads(cluster["owner_ids_json"])
        ]
        reference_matches = reference_names[normalized_name(seed["institution"])]
        duplicate_member_ids = {
            dataset_id
            for cluster in relevant_clusters
            for dataset_id in json.loads(cluster["dataset_ids_json"])
            if catalog_by_id[dataset_id]["owner_id"] == owner_id
        }
        owner_names = Counter(row["owner_name_untrusted"] for row in datasets)
        publisher_rows.append({
            "owner_id": owner_id,
            "owner_name_untrusted": owner_names.most_common(1)[0][0],
            "institution_group_id": reference_matches[0]["institution_group_id"],
            "institution": seed["institution"],
            "institution_type": seed["institution_type"],
            "classification_basis": seed["basis"],
            "snies_codes_json": canonical_json(sorted({row["snies_code"] for row in reference_matches})),
            "snies_reference_rows": len(reference_matches),
            "source_dataset_count": len(datasets),
            "education_category_count": sum(row["category_untrusted"] == "Educación" for row in datasets),
            "structural_duplicate_audit_count": sum(row["duplicate_audit_covered"] for row in datasets),
            "full_hashed_count": sum(row["duplicate_audit_status"] == "full_hashed" for row in datasets),
            "sampled_count": sum(row["duplicate_audit_status"] == "sampled" for row in datasets),
            "duplicate_cluster_count": len(relevant_clusters),
            "verified_full_duplicate_cluster_count": sum(row["evidence_kind"] == "verified_full_content_hash" for row in relevant_clusters),
            "sample_only_duplicate_cluster_count": sum(row["evidence_kind"] == "three_window_sample_hash" for row in relevant_clusters),
            "duplicate_member_dataset_count": len(duplicate_member_ids),
            "unaudited_unique_structure_count": sum(not row["duplicate_audit_covered"] for row in datasets),
            "metadata_conflict_count": sum(row["metadata_conflict"] for row in datasets),
            "review_required": True,
            "auto_merge": False,
            "auto_delete": False,
        })

    tables = {
        "snies_reference": reference_rows,
        "snies_institutions": snies_institutions,
        "publishers": publisher_rows,
        "institution_datasets": institution_datasets,
        "duplicate_clusters": clusters,
        "metadata_conflicts": conflicts,
        "publisher_discovery": discovery_rows,
    }
    build_database(args.output, tables)

    write_csv(args.output / "higher-education-publishers.csv", publisher_rows, list(publisher_rows[0]))
    write_csv(args.output / "duplicate-clusters.csv", clusters, list(clusters[0]) if clusters else ["cluster_id"])
    write_csv(args.output / "metadata-conflicts.csv", conflicts, list(conflicts[0]) if conflicts else ["dataset_id"])
    write_csv(args.output / "publisher-discovery.csv", discovery_rows, list(discovery_rows[0]))

    exact_clusters = [row for row in clusters if row["evidence_kind"] == "verified_full_content_hash"]
    sample_clusters = [row for row in clusters if row["evidence_kind"] == "three_window_sample_hash"]
    validations = {
        "catalog_count_is_8387": len(catalog) == 8387,
        "catalog_ids_unique": len(catalog_by_id) == len(catalog),
        "publisher_contract_owner_ids_unique": len(publisher_map) == len(publishers_seed),
        "all_contract_publishers_observed": not missing_publishers,
        "all_mapped_institutions_in_live_snies_reference": not missing_reference,
        "all_catalog_owner_accounts_scanned": len(discovery_rows) == len(owners),
        "no_unresolved_exact_or_direct_institution_publishers": not unresolved_discovery,
        "reference_count_is_361": len(reference_rows) == 361,
        "reference_exact_name_groups_are_300": len(snies_institutions) == 300,
        "all_snies_groups_review_gated": all(row["review_required"] and not row["auto_merge"] for row in snies_institutions),
        "fingerprints_count_is_2141": len(fingerprints) == 2141,
        "fingerprints_unique": len(fingerprint_by_dataset) == len(fingerprints),
        "selected_dataset_ids_unique": len({row["dataset_id"] for row in institution_datasets}) == len(institution_datasets),
        "publisher_totals_reconcile": sum(row["source_dataset_count"] for row in publisher_rows) == len(institution_datasets),
        "all_clusters_have_at_least_two_members": all(row["member_count"] >= 2 for row in clusters),
        "full_clusters_have_full_hash": all(row["content_hash"] and row["evidence_kind"] == "verified_full_content_hash" for row in exact_clusters),
        "sample_clusters_are_labeled_unverified": all(row["disposition"] == "strong_sample_duplicate_review" for row in sample_clusters),
        "all_clusters_touch_institution_scope": all(row["institution_member_count"] >= 1 for row in clusters),
        "no_auto_merge": all(not row["auto_merge"] for row in institution_datasets + clusters + publisher_rows),
        "no_auto_delete": all(not row["auto_delete"] for row in institution_datasets + clusters + publisher_rows),
        "all_outputs_review_required": all(row["review_required"] for row in institution_datasets + clusters + publisher_rows),
    }
    validation_report = {
        "generated_at": utc_now(),
        "passed": all(validations.values()),
        "checks": validations,
        "counts": {
            "source_catalog_datasets": len(catalog),
            "snies_reference_rows": len(reference_rows),
            "snies_exact_name_institution_groups": len(snies_institutions),
            "snies_groups_with_direct_catalog_publishers": sum(row["directly_represented_by_catalog_publisher"] for row in snies_institutions),
            "snies_groups_without_direct_catalog_publishers": sum(not row["directly_represented_by_catalog_publisher"] for row in snies_institutions),
            "publisher_accounts": len(publisher_rows),
            "catalog_owner_accounts_scanned": len(discovery_rows),
            "unresolved_high_confidence_publisher_candidates": len(unresolved_discovery),
            "distinct_mapped_institutions": len({row["institution"] for row in publisher_rows}),
            "institution_datasets": len(institution_datasets),
            "structural_duplicate_audit_covered": sum(row["duplicate_audit_covered"] for row in institution_datasets),
            "outside_structural_duplicate_audit": sum(not row["duplicate_audit_covered"] for row in institution_datasets),
            "duplicate_clusters_touching_institution_scope": len(clusters),
            "verified_full_content_clusters": len(exact_clusters),
            "sample_only_clusters": len(sample_clusters),
            "metadata_conflicts": len(conflicts),
        },
    }
    (args.output / "VALIDATION_REPORT.json").write_text(
        json.dumps(validation_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if not validation_report["passed"]:
        raise ValueError(f"validation failed: {[key for key, value in validations.items() if not value]}")

    institution_totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in publisher_rows:
        summary = institution_totals[row["institution"]]
        summary["accounts"] += 1
        summary["datasets"] += row["source_dataset_count"]
        summary["covered"] += row["structural_duplicate_audit_count"]
        summary["duplicate_members"] += row["duplicate_member_dataset_count"]
        summary["exact_clusters"] += row["verified_full_duplicate_cluster_count"]
        summary["sample_clusters"] += row["sample_only_duplicate_cluster_count"]
    ranking = sorted(institution_totals.items(), key=lambda item: (-item[1]["datasets"], item[0]))
    ranking_lines = [
        f"| {name} | {counts['accounts']:,} | {counts['datasets']:,} | {counts['covered']:,} | {counts['duplicate_members']:,} | {counts['exact_clusters']:,} | {counts['sample_clusters']:,} |"
        for name, counts in ranking
    ]
    scope_counts = Counter(row["scope"] for row in clusters)
    disposition_counts = Counter(row["disposition"] for row in clusters)
    mapped_higher_ed = len({row["institution"] for row in publisher_rows if row["institution_type"] == "higher_education_institution"})
    mapped_postsecondary = len({row["institution"] for row in publisher_rows if row["institution_type"] == "postsecondary_training_institution"})
    report = f"""# Higher-education publisher and duplicate audit

Generated: {validation_report['generated_at']}

## Result

- Full Datos.gov.co catalog inspected: **{len(catalog):,} datasets**.
- Live MEN/SNIES reference: **{len(reference_rows):,} principal/seccional rows**, normalized conservatively into **{len(snies_institutions):,} exact-name institution groups**.
- Institution publisher accounts found: **{len(publisher_rows):,}**, mapping to **{len(institution_totals):,} institutions**.
- Type split: **{mapped_higher_ed:,} higher-education institutions** plus **{mapped_postsecondary:,} postsecondary training institution (SENA)**.
- SNIES exact-name groups without a direct Datos.gov.co publisher account in this catalog: **{sum(not row['directly_represented_by_catalog_publisher'] for row in snies_institutions):,}**. They still exist in the normalized SNIES spine and can be linked to MEN/SNIES observations.
- Catalog owner accounts checked for exact SNIES identity or direct institution identity: **{len(discovery_rows):,}**; unresolved high-confidence candidates: **{len(unresolved_discovery):,}**.
- Datasets published by those accounts: **{len(institution_datasets):,}**.
- Already covered by the live 327-group structural duplicate audit: **{validation_report['counts']['structural_duplicate_audit_covered']:,}**.
- Outside that duplicate audit because their observed normalized structure was unique: **{validation_report['counts']['outside_structural_duplicate_audit']:,}**.
- Duplicate clusters touching institution scope: **{len(clusters):,}** ({len(exact_clusters):,} verified full-content; {len(sample_clusters):,} matching three-window samples only).
- Metadata conflicts against the mapped institution: **{len(conflicts):,} datasets**.

The earlier result was not evidence that only Universidad del Quindío publishes data. It was evidence that Universidad del Quindío dominates the repeated-schema subset. This wider pass resolves institution publishers against the live MEN/SNIES reference and then connects them to the existing value-level duplicate fingerprints.

All **{len(exact_clusters):,} verified full-content clusters** and all **{len(sample_clusters):,} sample-only clusters** touching the mapped institution scope belong to the Universidad del Quindío publisher account. The other institutions either did not enter a repeated-schema group or had different live content despite sharing structure.

## Institution coverage

| Institution | Publisher accounts | Catalog datasets | Duplicate-audit covered | Datasets in matching clusters | Full-hash clusters | Sample-only clusters |
|---|---:|---:|---:|---:|---:|---:|
{chr(10).join(ranking_lines)}

## Duplicate interpretation

- Cluster scopes: `{canonical_json(dict(sorted(scope_counts.items())))}`.
- Dispositions: `{canonical_json(dict(sorted(disposition_counts.items())))}`.
- `verified_full_content_hash` requires equal normalized structure, equal live row count, and equal full-content hash under the audit cap.
- `three_window_sample_hash` is strong but incomplete evidence and is never called a verified duplicate.
- Same-publisher full duplicates are manual consolidation candidates. Cross-publisher matches are retained as template/provenance review and are explicitly `do_not_delete`.
- Every publisher, dataset, and cluster remains `review_required=true`, `auto_merge=false`, and `auto_delete=false`.

## Important conflict

The Datos.gov.co account `a9dx-9ijy` identifies itself and all five titles as Universidad del Valle, while its attribution/entity metadata says Universidad de Caldas. The mapping follows the repeated account/title evidence and preserves the five conflicting metadata claims in `metadata_conflicts` for review.

Dataset `jwxp-kjrp` sits under the Universidad del Quindío owner account but claims Universidad de Antioquia in both attribution and entity metadata. It remains mapped by publisher account for this audit and is separately flagged; ownership/provenance must be reviewed before consolidation.

## Files

- `higher-education-duplicate-audit.duckdb`: queryable registry and review views.
- `higher-education-publishers.csv`: account-by-account coverage.
- `institution_datasets.parquet`: all institution datasets with duplicate coverage and conflict flags.
- `duplicate-clusters.csv` and `duplicate_clusters.parquet`: exact and sample-only matching clusters.
- `metadata-conflicts.csv`: contradictory institution claims.
- `publisher-discovery.csv`: receipt for every catalog owner account, including identity signals and mapping disposition.
- `snies_reference.parquet`: the live 361-row reference snapshot.
- `snies_institutions.parquet`: 300 review-gated exact-name institution groups, including the 255 without direct publisher accounts.
- `VALIDATION_REPORT.json`: independent invariants and reconciled counts.

## Reference receipt

- Dataset: `https://www.datos.gov.co/d/{contract['reference_dataset_id']}`
- API request: `{reference_receipt['url']}`
- HTTP status: `{reference_receipt['http_status']}`
- Response bytes: `{reference_receipt['response_bytes']:,}`
- Response SHA-256: `{reference_receipt['response_sha256']}`
"""
    (args.output / "REPORT.md").write_text(report, encoding="utf-8")

    artifact_names = [
        "higher-education-duplicate-audit.duckdb",
        "higher-education-publishers.csv",
        "duplicate-clusters.csv",
        "metadata-conflicts.csv",
        "snies_reference.parquet",
        "snies_institutions.parquet",
        "publishers.parquet",
        "institution_datasets.parquet",
        "duplicate_clusters.parquet",
        "metadata_conflicts.parquet",
        "publisher_discovery.parquet",
        "publisher-discovery.csv",
        "VALIDATION_REPORT.json",
        "REPORT.md",
    ]
    manifest = {
        "generated_at": validation_report["generated_at"],
        "contract_version": contract["contract_version"],
        "contract_sha256": sha256_file(args.contract),
        "source_catalog": str(args.catalog.resolve()),
        "source_catalog_sha256": sha256_file(args.catalog),
        "duplicate_database": str(args.duplicate_db.resolve()),
        "duplicate_database_sha256": sha256_file(args.duplicate_db),
        "reference_receipt": reference_receipt,
        "counts": validation_report["counts"],
        "policies": contract["policies"],
        "artifacts": {name: sha256_file(args.output / name) for name in artifact_names},
    }
    (args.output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(validation_report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

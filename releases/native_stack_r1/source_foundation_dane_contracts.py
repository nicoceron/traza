"""Bind the existing DANE aggregate projections into the product ontology.

This is an offline bridge for a hash-pinned public aggregate artifact, not a
new raw-source mapping, live download, or whole-workbook semantic approval.
Every normalized column and grain is checked; URL links are locator matches,
never proof that two revisions contain the same data.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import re
import tempfile
from collections import Counter
from pathlib import Path

from cpdi_contracts import canonical_json_hash
from cpdi_geography import DaneMarketProfileProvider
from releases.native_stack_r1.build_dane_market_profile import (
    ACTIVITY_CODES,
    SOURCE_SPECS,
    _metric_definitions,
)

VERSION = "dane-aggregate-ontology/1"
PREFIX = "dane-aggregate:"
MAX_BYTES = 20 * 1024 * 1024

# These are explicit reviewed output columns, not heuristics over source names.
UNITS = {
    "current_price_cop_billions": "COP_1e9_current_prices",
    "chained_volume_cop_billions": "COP_1e9_chained_volume",
    "current_price_per_capita_cop": "COP_per_person_current_prices",
    "per_capita_income_cop": "COP_per_person_current_prices",
    "primary_activity_cop_billions": "COP_1e9_current_prices",
    "secondary_activity_cop_billions": "COP_1e9_current_prices",
    "tertiary_activity_cop_billions": "COP_1e9_current_prices",
    "annual_real_growth_percent": "percent_real_growth",
    "department_gdp_share_percent": "percent_share",
    "department_value_added_share_percent": "percent_share",
    "total_population": "projected_people",
    "urban_population": "projected_people",
    "rural_population": "projected_people",
    "business_unit_count": "economic_units",
    "business_units_per_1000_people": "economic_units_per_1000_projected_people",
    "monetary_poverty_percent": "percent_population",
    "extreme_poverty_percent": "percent_population",
    "gini": "coefficient_0_1",
    "participation_rate_percent": "percent_rate",
    "employment_rate_percent": "percent_rate",
    "unemployment_rate_percent": "percent_rate",
    "monthly_variation_percent": "percent_month_over_month",
    "year_to_date_variation_percent": "percent_year_to_date",
    "annual_variation_percent": "percent_twelve_month",
    "weight_percent": "percent_weight",
    "annual_contribution_points": "percentage_points",
    "median_market_change_percent": "percent_median_matched_market_change",
    "comparable_markets": "matched_markets",
}
DIMENSIONS = {
    "period": "IndicatorObservation.reference_period",
    "population_denominator_period": "IndicatorObservation.denominator_period",
    "previous_period": "IndicatorObservation.comparison_start_period",
    "latest_period": "IndicatorObservation.comparison_end_period",
    "activity_code": "IndicatorObservation.published_activity_group_code",
    "activity_name": "IndicatorObservation.source_activity_label",
    "period_basis": "Evidence.period_assignment_basis",
    "city_name": "Geography.source_city_label",
    "municipality_code": "Geography.municipality_code",
    "scope": "IndicatorObservation.statistical_scope",
    "division": "IndicatorObservation.expenditure_division",
    "product": "IndicatorObservation.source_product_label",
    "group": "IndicatorObservation.source_product_group",
}
GRAINS = {
    "gdp": ("period",),
    "gdp_by_activity": ("period", "activity_code"),
    "population": ("period",),
    "cenu": ("period", "population_denominator_period"),
    "poverty": ("period",),
    "capital_city_ipc": ("period", "municipality_code"),
    "value_added": ("period",),
    "ipc": ("period",),
    "labor_geih": ("period", "scope"),
    "ipc_monthly": ("period",),
    "ipc_snapshot": ("period",),
    "ipc_divisions": ("period", "division"),
    "sipsa_market_pulse": ("product", "group", "previous_period", "latest_period"),
}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_profile(data: Path) -> tuple[dict, str]:
    path = data / "dane-decision-backbone-2026-09-04.json.gz"
    evidence = json.loads((data / "dane-market-profile-evidence.json").read_text())
    expected = evidence["provider_artifact_sha256"]
    if digest(path) != expected:
        raise ValueError("DANE_ONTOLOGY_PROVIDER_HASH_MISMATCH")
    with gzip.open(path, "rb") as stream:
        body = stream.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("DANE_ONTOLOGY_PROVIDER_BYTE_CAP")
    payload = json.loads(body)
    DaneMarketProfileProvider(path)
    geography = json.loads((data / "geography/divipola-observed-2024-12-30.json").read_text())
    expected_revisions = {s["source_revision_id"] for s in payload["sources"].values()}
    expected_revisions.add(geography["version"]["source_revision_id"])
    if (
        evidence["provider_version"] != payload["provider_version"]
        or evidence["geography_version_id"] != payload["geography_version_id"]
        or payload["geography_version_id"] != geography["version"]["geography_version_id"]
        or set(evidence["source_revision_ids"]) != expected_revisions
        or len(evidence["source_revision_ids"]) != len(expected_revisions)
    ):
        raise ValueError("DANE_ONTOLOGY_EVIDENCE_IDENTITY_MISMATCH")
    if payload["metric_definitions"] != _metric_definitions():
        raise ValueError("DANE_ONTOLOGY_DEFINITION_DRIFT")
    if set(payload["sources"]) != set(SOURCE_SPECS):
        raise ValueError("DANE_ONTOLOGY_SOURCE_SET_DRIFT")
    for key, source in payload["sources"].items():
        revision = f"revision-{key.replace('_', '-')}-{source['body_sha256'][:24]}"
        if source["url"] != SOURCE_SPECS[key]["url"] or source["source_revision_id"] != revision:
            raise ValueError("DANE_ONTOLOGY_SOURCE_LOCATOR_DRIFT")
    if digest(path) != expected:
        raise ValueError("DANE_ONTOLOGY_PROVIDER_CHANGED_DURING_READ")
    return payload, expected


def metric_rows(payload: dict, definition: dict):
    scope = definition["scope"]
    roots = (
        payload["departments"].items()
        if scope == "department"
        else payload["municipalities"].items()
        if scope == "municipality"
        else (("CO", payload["national"]),)
    )
    for geography, root in roots:
        value = root
        for key in definition["data_path"]:
            value = value.get(key, {})
        values = [value] if isinstance(value, dict) and value else value
        for row in values:
            yield geography, row


def validate_rows(payload: dict, definition: dict) -> dict:
    columns = {column["name"]: column for column in definition["columns"]}
    if (
        len(columns) != len(definition["columns"])
        or not set(columns) <= UNITS.keys() | DIMENSIONS.keys()
    ):
        raise ValueError("DANE_ONTOLOGY_COLUMN_UNMAPPED")
    grain = GRAINS[definition["data_path"][0]]
    seen = set()
    geography_counts = Counter()
    nulls = Counter()
    omitted_nullable = Counter()
    for geography, row in metric_rows(payload, definition):
        if set(row) - set(columns) or any(
            not columns[name]["nullable"] for name in set(columns) - set(row)
        ):
            raise ValueError("DANE_ONTOLOGY_ROW_FIELD_SET_MISMATCH")
        for name, column in columns.items():
            if name not in row:
                omitted_nullable[name] += 1
            value = row.get(name)
            if value is None:
                if not column["nullable"]:
                    raise ValueError("DANE_ONTOLOGY_REQUIRED_VALUE_MISSING")
                year = str(row.get("period", ""))[:4]
                if (
                    (name in {"urban_population", "rural_population"} and year <= "2045")
                    or (name == "annual_real_growth_percent" and year != "2005")
                    or (definition["data_path"] == ["value_added"] and year == "2024")
                ):
                    raise ValueError("DANE_ONTOLOGY_UNEXPECTED_PERIOD_NULL")
                nulls[name] += 1
                continue
            kind = column["logical_type"]
            if kind in {"decimal", "integer"}:
                if type(value) not in {float, int} or not math.isfinite(value):
                    raise ValueError("DANE_ONTOLOGY_MEASURE_TYPE_INVALID")
                if kind == "integer" and value != int(value):
                    raise ValueError("DANE_ONTOLOGY_COUNT_NOT_INTEGER")
                unit = UNITS.get(name)
                if (
                    (unit in {"projected_people", "economic_units"} and value < 0)
                    or (unit == "matched_markets" and value <= 0)
                    or (
                        unit
                        in {"percent_population", "percent_rate", "percent_share", "percent_weight"}
                        and not 0 <= value <= 100
                    )
                    or (unit == "coefficient_0_1" and not 0 <= value <= 1)
                ):
                    raise ValueError("DANE_ONTOLOGY_MEASURE_DOMAIN_INVALID")
            elif not isinstance(value, str):
                raise ValueError("DANE_ONTOLOGY_DIMENSION_TYPE_INVALID")
            elif not value.strip():
                raise ValueError("DANE_ONTOLOGY_BLANK_DIMENSION")
            elif kind == "year" and not re.fullmatch(
                r"(?:19[0-9]{2}|20[0-9]{2}|2100)(?:pr|p)?", value
            ):
                raise ValueError("DANE_ONTOLOGY_YEAR_INVALID")
            elif kind == "month" and not re.fullmatch(
                r"(?:19[0-9]{2}|20[0-9]{2}|2100)-(?:0[1-9]|1[0-2])", value
            ):
                raise ValueError("DANE_ONTOLOGY_MONTH_INVALID")
            elif name == "activity_code" and value not in ACTIVITY_CODES:
                raise ValueError("DANE_ONTOLOGY_ACTIVITY_CODE_INVALID")
            elif name == "municipality_code" and not re.fullmatch(r"[0-9]{5}", value):
                raise ValueError("DANE_ONTOLOGY_MUNICIPALITY_CODE_INVALID")
        if "previous_period" in row and row["previous_period"] >= row["latest_period"]:
            raise ValueError("DANE_ONTOLOGY_COMPARISON_PERIOD_REVERSED")
        key = (geography, *(row[name] for name in grain))
        if key in seen:
            raise ValueError("DANE_ONTOLOGY_DUPLICATE_GRAIN")
        seen.add(key)
        geography_counts[geography] += 1
    if not seen:
        raise ValueError("DANE_ONTOLOGY_NO_OBSERVATIONS")
    return {
        "observations_checked": len(seen),
        "geographic_scopes": len(geography_counts),
        "nullable_value_counts": dict(nulls),
        "omitted_nullable_counts": dict(omitted_nullable),
        "unique_within_declared_grain": True,
    }


def catalog_links(data: Path, sources: dict) -> dict:
    """Only exact URLs bind to inventory objects; never title or fuzzy matching."""
    by_url = {source["url"]: [] for source in sources.values()}
    file = data / "source-foundation/coverage-matrix/resource-records.jsonl.gz"
    manifest = json.loads(file.with_name("manifest.json").read_text())
    expected = manifest["artifacts"][file.name]
    if digest(file) != expected["sha256"]:
        raise ValueError("DANE_ONTOLOGY_CATALOG_HASH_MISMATCH")
    identities = set()
    with gzip.open(file, "rt") as stream:
        for line in stream:
            row = json.loads(line)
            identity = row["source_identity"]
            if identity in identities:
                raise ValueError("DANE_ONTOLOGY_CATALOG_DUPLICATE_IDENTITY")
            identities.add(identity)
            locator = row.get("canonical_locator")
            if locator in by_url:
                by_url[locator].append(identity)
    if len(identities) != expected["records"] or digest(file) != expected["sha256"]:
        raise ValueError("DANE_ONTOLOGY_CATALOG_CHANGED_OR_INCOMPLETE")
    return by_url


def build(data: Path, output: Path | None = None) -> dict:
    payload, profile_sha = read_profile(data)
    links = catalog_links(data, payload["sources"])
    bindings = []
    validation = []
    for definition in payload["metric_definitions"]:
        counts = validate_rows(payload, definition)
        field_maps = []
        for column in definition["columns"]:
            name = column["name"]
            field_maps.append(
                {
                    "source": name,
                    "target": DIMENSIONS.get(name, "IndicatorObservation.measure"),
                    "measure_identity": definition["metric_version_id"] + ":" + name
                    if name in UNITS
                    else None,
                    "source_layer": "normalized_public_aggregate_not_raw_workbook_column",
                    "logical_type": column["logical_type"],
                    "nullable": column["nullable"],
                    "unit": UNITS.get(name),
                    "rule": column["description"]
                    + " Null is not zero; preserve the pinned metric, geography and period scope.",
                }
            )
        sources = [
            {
                "source_key": key,
                **payload["sources"][key],
                "exact_locator_resource_ids": links[payload["sources"][key]["url"]],
                "locator_match_proves_revision_identity": False,
            }
            for key in definition["source_keys"]
        ]
        name = definition["metric_version_id"]
        binding = {
            "mapping_id": PREFIX + name,
            "source_identity": "dane-backbone:" + name,
            "state": "executable_pinned_aggregate_projection_not_whole_source_approval",
            "inventory_scope": (
                "product projection; exact locator references do not merge catalog records"
            ),
            "grain": definition["scope"] + " + " + ", ".join(GRAINS[definition["data_path"][0]]),
            "fields": field_maps,
            "data_path": definition["data_path"],
            "geography_key_binding": (
                "enclosing department/municipality code, or CO for national serving context; "
                "statistical scope is separate"
            ),
            "source_spec": sources[0]["url"],
            "sources": sources,
            "geography_version_id": payload["geography_version_id"],
            "metric_version_id": name,
            "serving_scope": definition["scope"],
            "statistical_scope": (
                "municipality"
                if definition["data_path"] == ["capital_city_ipc"]
                else "matched_markets_not_national_estimate"
                if definition["data_path"][0] == "sipsa_market_pulse"
                else definition["scope"]
            ),
            "warnings": definition["warnings"],
            "provider_caveats": payload["caveats"],
            "derivation_method": (
                payload["national"]["sipsa_market_pulse"]["method"]
                if definition["data_path"][0] == "sipsa_market_pulse"
                else "pinned builder projection; preserve source status and period-specific nulls"
            ),
            "join_policy": (
                "Join only explicitly compatible statistical universe, geographic level/version "
                "and reference period. National or city comparators are not department estimates. "
                "Label or URL equality is not entity/revision identity. Rates and chained-volume "
                "components are not freely additive."
            ),
            "implementation": "packages/cpdi-geography/src/cpdi_geography/dane_profile.py",
            "tests": "tests/e2e/test_source_foundation_dane_contracts.py",
            "provider_artifact_sha256": profile_sha,
            "whole_resource_usable": False,
            "current_source_verified": False,
            "auto_create_canonical_entities": False,
            "auto_clearance": False,
        }
        bindings.append(binding)
        validation.append(
            {
                "mapping_id": binding["mapping_id"],
                "contract_sha256": canonical_json_hash(binding),
                **counts,
            }
        )
    document = {
        "version": VERSION,
        "source_extensions": bindings,
        "validation": validation,
        "source_count": len(payload["sources"]),
        "projection_count": len(bindings),
        "normalized_field_bindings": sum(len(x["fields"]) for x in bindings),
        "source_artifact_sha256": profile_sha,
        "catalog_locator_evidence_sha256": digest(
            data / "source-foundation/coverage-matrix/resource-records.jsonl.gz"
        ),
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "whole_dataset_approval": False,
        "all_known_datasets_mapped": False,
    }
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        (output / "dane-projection-contracts.json").write_text(
            json.dumps(document, indent=2) + "\n"
        )
    return document


def register(data: Path, document: dict) -> None:
    """Register only verified generated aggregate contracts; preserve other mappings."""
    if canonical_json_hash(document) != canonical_json_hash(build(data)):
        raise ValueError("DANE_ONTOLOGY_REGISTRATION_EVIDENCE_MISMATCH")
    mappings_file = data / "ontology-mappings.json"
    original_mappings = mappings_file.read_bytes()
    mappings = json.loads(original_mappings)
    current = mappings.get("source_extensions", [])
    mappings["source_extensions"] = [
        x for x in current if not x["mapping_id"].startswith(PREFIX)
    ] + document["source_extensions"]
    manifest_file = data / "ontology-coverage-manifest.json"
    manifest = json.loads(manifest_file.read_text())
    mappings_bytes = (json.dumps(mappings, ensure_ascii=False, indent=2) + "\n").encode()
    manifest["mapping_sha256"] = hashlib.sha256(mappings_bytes).hexdigest()
    # Prepare both files before publication. Readers between replacements fail
    # the hash check rather than accepting a mixed bundle. Not a live deploy.
    with tempfile.TemporaryDirectory(prefix=".dane-ontology-", dir=data) as directory:
        stage = Path(directory)
        (stage / mappings_file.name).write_bytes(mappings_bytes)
        (stage / manifest_file.name).write_text(json.dumps(manifest, indent=2) + "\n")
        rollback = stage / "original-mappings.json"
        rollback.write_bytes(original_mappings)
        os.replace(stage / mappings_file.name, mappings_file)
        try:
            os.replace(stage / manifest_file.name, manifest_file)
        except OSError:
            # Restore consistency on an ordinary publication failure. A process
            # crash still fails closed on hash mismatch; release deployment is
            # a separate immutable snapshot, never this two-file operation.
            os.replace(rollback, mappings_file)
            raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("releases/native_stack_r1/data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--register", action="store_true")
    args = parser.parse_args()
    result = build(args.data, args.output)
    if args.register:
        register(args.data, result)
    print(
        json.dumps(
            {
                key: result[key]
                for key in (
                    "projection_count",
                    "source_count",
                    "normalized_field_bindings",
                    "whole_dataset_approval",
                )
            }
        )
    )


if __name__ == "__main__":
    main()

"""Read-only capture of the already reviewed DANE release projection."""

from __future__ import annotations

import hashlib
import os
import stat

from cpdi_contracts import ContractViolation, canonical_json_dumps, canonical_json_hash
from cpdi_contracts.profile_briefs import (
    PROFILE_ARTIFACT_SHA256,
    PROFILE_GEOGRAPHY_VERSION,
    PROFILE_PROVIDER_VERSION,
    PROJECTIONS,
    ProfileCatalog,
    ProfileGroupSnapshot,
    ProfileSnapshot,
    profile_measures,
    reviewed_records,
)


def verify_artifact(path):
    """Positive proof over one stable ordinary descriptor; no late normalization."""
    if path.resolve(strict=True) != path:
        raise ValueError("PROFILE_ARTIFACT_PATH_CHANGED")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= 20 * 1024 * 1024:
            raise ValueError("PROFILE_ARTIFACT_INVALID")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        after = os.fstat(stream.fileno())
    def identity(value):
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    if digest != PROFILE_ARTIFACT_SHA256 or identity(before) != identity(after) or identity(after) != identity(path.stat()) or path.resolve(strict=True) != path:
        raise ValueError("PROFILE_ARTIFACT_CHANGED")
    return identity(after)


def rows_at(root, path):
    for part in path:
        root = root.get(part) if isinstance(root, dict) else None
    return [root] if isinstance(root, dict) else root if isinstance(root, list) else []


def verified_definitions(payload, meanings):
    definitions = {d["metric_version_id"]: d for d in payload.get("metric_definitions", [])}
    if (
        payload.get("provider_version") != PROFILE_PROVIDER_VERSION
        or payload.get("geography_version_id") != PROFILE_GEOGRAPHY_VERSION
        or set(definitions) != set(PROJECTIONS)
        or len(payload["metric_definitions"]) != len(definitions)
        or len(meanings) != len(PROJECTIONS)
    ):
        raise ValueError("PROFILE_BRIEF_PRODUCER_INVALID")
    contracts = {}
    for meaning in meanings:
        key = meaning.get("metric_version_id")
        if key not in PROJECTIONS or key in contracts:
            raise ValueError("PROFILE_BRIEF_MEANING_INVALID")
        definition = definitions[key]
        reviewed_records(key, canonical_json_dumps(definition), canonical_json_dumps(meaning))
        expected = {s["source_key"]: {k: v for k, v in s.items() if k not in {"source_key", "exact_locator_resource_ids", "locator_match_proves_revision_identity"}} for s in meaning["sources"]}
        if any(payload["sources"].get(source) != metadata for source, metadata in expected.items()):
            raise ValueError("PROFILE_BRIEF_SOURCE_METADATA_CHANGED")
        contracts[key] = meaning
    return definitions, contracts


def profile_catalog(payload, path, geography, version, as_of, meanings):
    try:
        identity = verify_artifact(path)
        definitions, contracts = verified_definitions(payload, meanings)
        if geography.scheme != "DIVIPOLA" or geography.geography_version_id != PROFILE_GEOGRAPHY_VERSION or geography.level not in {"department", "municipality"} or version.geography_version_id != geography.geography_version_id:
            raise ValueError("PROFILE_BRIEF_GEOGRAPHY_INVALID")
        collection = payload["departments" if geography.level == "department" else "municipalities"]
        root = collection[geography.code]
        groups = []
        for key, spec in PROJECTIONS.items():
            definition, meaning = definitions[key], contracts[key]
            scope = definition["scope"]
            if scope not in {geography.level, "national"}:
                continue
            all_roots = [payload["national"]] if scope == "national" else list(collection.values())
            universe = [row for item in all_roots for row in rows_at(item, definition["data_path"])]
            def cutoff(row):
                return as_of is None or str(row[spec.period]) <= as_of.isoformat()[:len(str(row[spec.period]))]
            rows = [row for row in rows_at(payload["national"] if scope == "national" else root, definition["data_path"]) if cutoff(row)]
            dimensions = {}
            if spec.dimension:
                for row in universe:
                    dimension, label = row[spec.dimension], row[spec.dimension_label]
                    if dimension in dimensions and dimensions[dimension] != label:
                        raise ValueError("PROFILE_BRIEF_DIMENSION_AMBIGUOUS")
                    dimensions[dimension] = label
            supplement = {k: v for k, v in payload["national"]["sipsa_market_pulse"].items() if k != "signals"} if key == "profile-dane-national-sipsa-pulse-v2" else {}
            groups.append(dict(
                projection_id=key, label=spec.label, serving_scope=scope,
                statistical_scope=meaning["statistical_scope"],
                definition_sha256=spec.definition_sha256, meaning_sha256=spec.meaning_sha256,
                measures=[m.model_dump(mode="json") for m in profile_measures(meaning)],
                periods=sorted({row[spec.period] for row in universe if cutoff(row)}),
                supplement_sha256=canonical_json_hash(supplement),
                dimensions=[dict(value=value, label=label) for value, label in sorted(dimensions.items())],
                available_rows=len(rows), row_identities=[dict(period=row[spec.period], dimension=row.get(spec.dimension) if spec.dimension else None, sha256=canonical_json_hash(row)) for row in rows],
            ))
        result = ProfileCatalog.build(geography=geography.model_dump(mode="json"), geography_version_json=canonical_json_dumps(version), as_of=as_of.isoformat() if as_of else None, groups=groups)
        if verify_artifact(path) != identity:
            raise ValueError("PROFILE_ARTIFACT_CHANGED")
        return result
    except (OSError, KeyError, TypeError, ValueError):
        raise ContractViolation("Retained DANE projection cannot be verified.", code="PROFILE_BRIEF_SOURCE_UNAVAILABLE") from None


def profile_snapshot(payload, path, geography, version, selector, groups, meanings):
    catalog = profile_catalog(payload, path, geography, version, selector.as_of, meanings)
    if selector.catalog_sha256 != catalog.sha256 or selector.geography_id != geography.geography_id:
        raise ContractViolation("Reviewed DANE descriptor changed.", code="PROFILE_BRIEF_DESCRIPTOR_CHANGED")
    definitions, contracts = verified_definitions(payload, meanings)
    captured = []
    try:
        for selected in groups:
            key = selected.projection_id
            definition, spec = definitions[key], PROJECTIONS[key]
            if definition["scope"] not in {geography.level, "national"}:
                raise ValueError("PROFILE_BRIEF_SCOPE_INVALID")
            root = payload["national"] if definition["scope"] == "national" else payload["departments" if geography.level == "department" else "municipalities"][geography.code]
            rows = [row for row in rows_at(root, definition["data_path"]) if row[spec.period] in selected.periods and (not spec.dimension or row[spec.dimension] in selected.dimensions)]
            supplement = {k: v for k, v in payload["national"]["sipsa_market_pulse"].items() if k != "signals"} if key == "profile-dane-national-sipsa-pulse-v2" else {}
            text = [canonical_json_dumps(row) for row in rows]
            captured.append(ProfileGroupSnapshot(
                projection_id=key, definition_json=canonical_json_dumps(definition),
                meaning_json=canonical_json_dumps(contracts[key]), rows_json=text,
                rows_sha256=canonical_json_hash(text),
                supplement_json=canonical_json_dumps(supplement),
            ))
        result = ProfileSnapshot(selector=selector, catalog=catalog, groups=captured)
        verify_artifact(path)
        return result
    except (OSError, KeyError, TypeError, ValueError):
        raise ContractViolation("Selected DANE observations cannot be captured.", code="PROFILE_BRIEF_SELECTION_INVALID") from None

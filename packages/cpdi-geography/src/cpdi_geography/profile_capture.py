"""Read-only capture of the reviewed DANE release projection; no network or writes.

Each descriptor and capture re-verifies the configured file against the reviewed
artifact digest through one no-follow descriptor, then confirms its identity again
after reading. The in-memory payload is trusted only because the provider parsed
exactly those reviewed bytes; a replaced, linked or edited file refuses capture.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    GeographyUnit,
    GeographyVersion,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.profile_briefs import (
    PROFILE_ARTIFACT_SHA256,
    PROFILE_GEOGRAPHY_VERSION,
    PROFILE_PROVIDER_VERSION,
    PROJECTIONS,
    SIPSA_PROJECTION,
    ProfileCatalog,
    ProfileGroupSelection,
    ProfileGroupSnapshot,
    ProfileSelection,
    ProfileSnapshot,
    expected_groups,
    profile_failure,
    profile_measures,
    reviewed_contract,
    text_sha256,
)

from .dane_profile import _MAX_PROFILE_BYTES, DaneMarketProfileProvider, RetainedProfile, _rows_at

# Ontology-only locator facts; every other source field must equal the artifact's.
_LOCATOR_KEYS = frozenset(
    {"source_key", "exact_locator_resource_ids", "locator_match_proves_revision_identity"}
)


def _unavailable() -> DependencyUnavailable:
    return DependencyUnavailable(
        "The retained DANE projection cannot be verified.",
        code="PROFILE_BRIEF_SOURCE_UNAVAILABLE",
    )


def verify_artifact(retained: RetainedProfile) -> tuple[int, ...]:
    """Positive proof over one stable regular file; no late path normalization."""

    def identity(value: os.stat_result) -> tuple[int, ...]:
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)

    try:
        if retained.path.resolve(strict=True) != retained.path:
            raise ValueError("PROFILE_ARTIFACT_PATH_CHANGED")
        with os.fdopen(os.open(retained.path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= _MAX_PROFILE_BYTES:
                raise ValueError("PROFILE_ARTIFACT_INVALID")
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            after = os.fstat(stream.fileno())
        if (
            retained.sha256 != PROFILE_ARTIFACT_SHA256
            or digest != PROFILE_ARTIFACT_SHA256
            or identity(before) != identity(after)
            or identity(after) != identity(retained.path.stat(follow_symlinks=False))
        ):
            raise ValueError("PROFILE_ARTIFACT_CHANGED")
    except (OSError, ValueError):
        raise _unavailable() from None
    return identity(after)


def _confirm(retained: RetainedProfile, identity: tuple[int, ...]) -> None:
    if verify_artifact(retained) != identity:
        raise _unavailable()


def verified_contracts(
    payload: Mapping[str, Any], meanings: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Reconcile the thirteen definitions, reviewed extensions and ten source bindings."""

    try:
        definitions = {item["metric_version_id"]: item for item in payload["metric_definitions"]}
        contracts = {item["metric_version_id"]: item for item in meanings}
        used: set[str] = set()
        if (
            payload["provider_version"] != PROFILE_PROVIDER_VERSION
            or payload["geography_version_id"] != PROFILE_GEOGRAPHY_VERSION
            or list(definitions) != list(PROJECTIONS)
            or len(payload["metric_definitions"]) != len(PROJECTIONS)
            or set(contracts) != set(PROJECTIONS)
            or len(meanings) != len(PROJECTIONS)
        ):
            raise ValueError("PROFILE_BRIEF_PRODUCER_INVALID")
        for key, definition in definitions.items():
            meaning = contracts[key]
            reviewed_contract(key, canonical_json_dumps(definition), canonical_json_dumps(meaning))
            sources = {item["source_key"]: item for item in meaning["sources"]}
            if (
                meaning["mapping_id"] != f"dane-aggregate:{key}"
                or meaning["source_identity"] != f"dane-backbone:{key}"
                or list(sources) != definition["source_keys"]
                or any(
                    payload["sources"][name]
                    != {field: value for field, value in item.items() if field not in _LOCATOR_KEYS}
                    for name, item in sources.items()
                )
            ):
                raise ValueError("PROFILE_BRIEF_SOURCE_METADATA_CHANGED")
            used.update(sources)
        if used != set(payload["sources"]):
            raise ValueError("PROFILE_BRIEF_SOURCE_METADATA_CHANGED")
    except (KeyError, TypeError, ValueError):
        raise _unavailable() from None
    return definitions, contracts


def _territory(payload: Mapping[str, Any], geography: GeographyUnit) -> Mapping[str, Any]:
    collection = payload["departments" if geography.level == "department" else "municipalities"]
    value = collection.get(geography.code, {})
    return value if isinstance(value, Mapping) else {}


def _key(projection_id: str, row: Mapping[str, Any]) -> tuple[str, str | None]:
    spec = PROJECTIONS[projection_id]
    return row[spec.period], row[spec.dimension] if spec.dimension else None


def _supplement(payload: Mapping[str, Any], projection_id: str) -> dict:
    """SIPSA keeps its enclosing pulse method; other projections have no supplement."""

    if projection_id != SIPSA_PROJECTION:
        return {}
    pulse = payload["national"]["sipsa_market_pulse"]
    return {key: value for key, value in pulse.items() if key != "signals"}


def _rows(root, definition, as_of: date | None) -> list[Mapping[str, Any]]:
    return [
        row
        for row in _rows_at(root, definition["data_path"])
        # The provider's own observation-period cutoff, not a data-vintage claim.
        if DaneMarketProfileProvider._within_as_of(row, as_of)
    ]


def _group_catalog(payload, key: str, definition, meaning, territory, as_of) -> dict:
    spec = PROJECTIONS[key]
    if spec.scope == "national":
        roots, own = [payload["national"]], payload["national"]
    else:
        roots = list(
            payload["departments" if spec.scope == "department" else "municipalities"].values()
        )
        own = territory
    universe = [row for root in roots for row in _rows(root, definition, as_of)]
    labels: dict[str, str] = {}
    for row in universe:
        if spec.dimension and (
            labels.setdefault(row[spec.dimension], row[spec.dimension_label])
            != row[spec.dimension_label]
        ):
            raise ValueError("PROFILE_BRIEF_DIMENSION_AMBIGUOUS")
    observations = [_key(key, row) for row in _rows(own, definition, as_of)]
    return dict(
        projection_id=key,
        label=spec.label,
        serving_scope=spec.scope,
        statistical_scope=meaning["statistical_scope"],
        definition_sha256=spec.definition_sha256,
        meaning_sha256=spec.meaning_sha256,
        supplement_sha256=text_sha256(canonical_json_dumps(_supplement(payload, key))),
        measures=[item.model_dump(mode="json") for item in profile_measures(meaning)],
        periods=sorted({row[spec.period] for row in universe}),
        dimensions=[{"value": value, "label": label} for value, label in sorted(labels.items())],
        observations=sorted(observations, key=lambda item: (item[0], item[1] or "")),
    )


def profile_catalog(
    retained: RetainedProfile,
    geography: GeographyUnit,
    version: GeographyVersion,
    as_of: date | None,
    meanings: Sequence[Mapping[str, Any]],
) -> ProfileCatalog:
    identity = verify_artifact(retained)
    definitions, contracts = verified_contracts(retained.payload, meanings)
    if (
        geography.scheme != "DIVIPOLA"
        or geography.level not in {"department", "municipality"}
        or geography.geography_version_id != PROFILE_GEOGRAPHY_VERSION
        or version.geography_version_id != geography.geography_version_id
    ):
        raise ContractViolation(
            "Profiles cover DIVIPOLA departments and municipalities of the reviewed version.",
            code="PROFILE_BRIEF_GEOGRAPHY_INVALID",
        )
    try:
        territory = _territory(retained.payload, geography)
        catalog = ProfileCatalog.build(
            geography=geography.model_dump(mode="json"),
            geography_version_json=canonical_json_dumps(version),
            as_of=as_of.isoformat() if as_of else None,
            groups=[
                _group_catalog(
                    retained.payload, key, definitions[key], contracts[key], territory, as_of
                )
                for key in expected_groups(geography.level)
            ],
        )
    except (KeyError, TypeError, ValueError):
        raise _unavailable() from None
    _confirm(retained, identity)
    return catalog


def profile_snapshot(
    retained: RetainedProfile,
    geography: GeographyUnit,
    version: GeographyVersion,
    selector: ProfileSelection,
    groups: Sequence[ProfileGroupSelection],
    meanings: Sequence[Mapping[str, Any]],
) -> ProfileSnapshot:
    """Exactly the selected rows under the reviewed descriptor; no current-head swap."""

    catalog = profile_catalog(retained, geography, version, selector.as_of, meanings)
    if selector.catalog_sha256 != catalog.sha256 or selector.geography_id != geography.geography_id:
        raise Conflict(
            "The retained profile descriptor changed after review; review it again.",
            code="PROFILE_BRIEF_DESCRIPTOR_CHANGED",
        )
    identity = verify_artifact(retained)
    definitions, contracts = verified_contracts(retained.payload, meanings)
    territory = _territory(retained.payload, geography)
    captured = []
    try:
        for selected in groups:
            key = selected.projection_id
            root = (
                retained.payload["national"] if PROJECTIONS[key].scope == "national" else territory
            )
            wanted = {
                (period, dimension)
                for period in selected.periods
                for dimension in selected.dimensions or [None]
            }
            rows = [
                canonical_json_dumps(row)
                for row in _rows(root, definitions[key], selector.as_of)
                if _key(key, row) in wanted
            ]
            captured.append(
                ProfileGroupSnapshot(
                    projection_id=key,
                    definition_json=canonical_json_dumps(definitions[key]),
                    meaning_json=canonical_json_dumps(contracts[key]),
                    supplement_json=canonical_json_dumps(_supplement(retained.payload, key)),
                    rows_json=rows,
                    rows_sha256=canonical_json_hash(rows),
                )
            )
        snapshot = ProfileSnapshot(selector=selector, catalog=catalog, groups=captured)
    except ValueError as error:
        raise profile_failure(error) from None
    _confirm(retained, identity)
    return snapshot


def profile_proof(retained: RetainedProfile, meanings: Sequence[Mapping[str, Any]]) -> dict:
    """Positive verification of the configured file, definitions and source bindings."""

    identity = verify_artifact(retained)
    _definitions, contracts = verified_contracts(retained.payload, meanings)
    _confirm(retained, identity)
    return {
        "provider_version": PROFILE_PROVIDER_VERSION,
        "artifact_sha256": PROFILE_ARTIFACT_SHA256,
        "geography_version_id": PROFILE_GEOGRAPHY_VERSION,
        "contracts": {key: canonical_json_hash(contracts[key]) for key in PROJECTIONS},
        "sources": {
            key: source["source_revision_id"]
            for key, source in sorted(retained.payload["sources"].items())
        },
    }

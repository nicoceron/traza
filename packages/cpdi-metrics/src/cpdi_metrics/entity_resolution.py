"""Bounded, review-only legal-entity candidate generation with Splink.

Literal names and identifiers exist only in an in-memory Arrow table while the
model scores candidate pairs.  Persisted rows contain opaque observation
references, comparison evidence, model provenance, and source lineage.  This
module never mutates canonical entities and never emits an auto-usable match.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
from collections.abc import Iterable
from dataclasses import dataclass
from importlib.metadata import version as distribution_version
from importlib.resources import files
from typing import Any, Literal

import pyarrow as pa
from splink import DuckDBAPI, Linker
from splink.blocking_analysis import (
    cumulative_comparisons_to_be_scored_from_blocking_rules_data,
)

from cpdi_contracts import (
    ContractViolation,
    canonical_json_dumps,
    canonical_json_hash,
)

from .entities import normalize_entity_name

ENTITY_RESOLUTION_MODEL_ID = "cpdi.legal_entity.splink.bootstrap"
ENTITY_RESOLUTION_MODEL_VERSION = "1.0.0"
ENTITY_RESOLUTION_SPLINK_VERSION = "4.0.16"
ENTITY_RESOLUTION_CALIBRATION_STATUS = "bootstrap_unvalidated"
ENTITY_RESOLUTION_DEFAULT_MIN_PROBABILITY = 0.02
ENTITY_RESOLUTION_DEFAULT_MAX_COMPARISONS = 2_000_000

_MODEL_RESOURCE = "model_artifacts/legal_entity_splink_v1.json"
_BLOCKING_RULE_IDS = (
    "exact_identifier_token",
    "exact_normalized_legal_name",
    "exact_legal_name_prefix_10",
)
_FEATURE_COLUMNS = (
    "normalized_name",
    "department",
    "city",
    "ciiu",
    "identifier",
)
_RELEASABLE_QUALITY = frozenset({"pass", "warning"})
_LEGAL_SUFFIXES = (
    ("sociedad", "por", "acciones", "simplificada"),
    ("empresa", "unipersonal"),
    ("s", "a", "s"),
    ("s", "en", "c"),
    ("s", "a"),
    ("e", "u"),
    ("sas",),
    ("ltda",),
    ("limitada",),
    ("sa",),
    ("eu",),
)


@dataclass(frozen=True, slots=True)
class EntityResolutionObservation:
    """One source-scoped legal-entity observation used transiently for matching."""

    source_system_id: str
    source_asset_id: str
    source_revision_id: str
    source_record_id: str
    evidence_id: str
    legal_name: str
    identifier_scheme: str | None = None
    identifier_value: str | None = None
    department: str | None = None
    city: str | None = None
    ciiu: str | None = None
    quality_status: Literal["pass", "warning"] = "pass"
    access_class: Literal["PUBLIC"] = "PUBLIC"


@dataclass(frozen=True, slots=True)
class EntityResolutionModelReceipt:
    """Pinned model identity attached to every candidate batch."""

    model_id: str
    model_version: str
    model_hash: str
    splink_version: str
    calibration_status: Literal["bootstrap_unvalidated"]
    blocking_rule_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "model_id": self.model_id,
            "model_version": self.model_version,
            "model_hash": self.model_hash,
            "splink_version": self.splink_version,
            "calibration_status": self.calibration_status,
            "blocking_rule_ids": list(self.blocking_rule_ids),
        }


@dataclass(frozen=True, slots=True)
class EntityMatchCandidate:
    """Opaque proposed pair; never a canonical identity decision."""

    candidate_pair_id: str
    left_observation_ref: str
    right_observation_ref: str
    source_system_ids: tuple[str, ...]
    source_asset_ids: tuple[str, ...]
    source_revision_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    blocking_rule_id: str
    match_probability: float
    match_weight: float
    feature_bayes_factors: dict[str, float]
    identifier_signal: Literal["exact_agreement", "conflict", "not_comparable"]
    candidate_status: Literal["proposed", "blocked_identifier_conflict"]
    decision_constraint: Literal["probabilistic_review_only", "exact_identifier_conflict"]
    model_receipt: EntityResolutionModelReceipt
    review_status: Literal["review_required"] = "review_required"
    promotion_status: Literal["not_promoted"] = "not_promoted"
    auto_usable: Literal[False] = False

    def to_row(self) -> dict[str, object]:
        return {
            "candidate_pair_id": self.candidate_pair_id,
            "left_observation_ref": self.left_observation_ref,
            "right_observation_ref": self.right_observation_ref,
            "source_system_ids": list(self.source_system_ids),
            "source_asset_ids": list(self.source_asset_ids),
            "source_revision_ids": list(self.source_revision_ids),
            "evidence_ids": list(self.evidence_ids),
            "blocking_rule_id": self.blocking_rule_id,
            "match_probability": self.match_probability,
            "match_weight": self.match_weight,
            "feature_bayes_factors": canonical_json_dumps(self.feature_bayes_factors),
            "identifier_signal": self.identifier_signal,
            "candidate_status": self.candidate_status,
            "decision_constraint": self.decision_constraint,
            "review_status": self.review_status,
            "promotion_status": self.promotion_status,
            "auto_usable": self.auto_usable,
            "model_id": self.model_receipt.model_id,
            "model_version": self.model_receipt.model_version,
            "model_hash": self.model_receipt.model_hash,
            "splink_version": self.model_receipt.splink_version,
            "calibration_status": self.model_receipt.calibration_status,
        }


@dataclass(frozen=True, slots=True)
class EntityMatchCandidateBatch:
    """Deterministic candidate output and bounded-comparison receipt."""

    candidates: tuple[EntityMatchCandidate, ...]
    model_receipt: EntityResolutionModelReceipt
    observation_count: int
    comparison_count: int
    minimum_match_probability: float
    result_hash: str

    def candidate_rows(self) -> tuple[dict[str, object], ...]:
        return tuple(candidate.to_row() for candidate in self.candidates)


@dataclass(frozen=True, slots=True)
class _PreparedObservation:
    observation: EntityResolutionObservation
    observation_ref: str
    normalized_name: str
    name_prefix: str
    department: str | None
    city: str | None
    ciiu: str | None
    identifier_scheme: str | None
    identifier_token: str | None

    def splink_row(self) -> dict[str, object]:
        return {
            "unique_id": self.observation_ref,
            "normalized_name": self.normalized_name,
            "name_prefix": self.name_prefix,
            "department": self.department,
            "city": self.city,
            "ciiu": self.ciiu,
            "identifier_scheme": self.identifier_scheme,
            "identifier_token": self.identifier_token,
        }


def normalize_legal_entity_name(value: str) -> str:
    """Normalize a Colombian organization name and remove only terminal legal forms."""

    normalized = normalize_entity_name(value)
    tokens = normalized.split()
    changed = True
    while tokens and changed:
        changed = False
        for suffix in _LEGAL_SUFFIXES:
            if len(tokens) >= len(suffix) and tuple(tokens[-len(suffix) :]) == suffix:
                del tokens[-len(suffix) :]
                changed = True
                break
    result = " ".join(tokens)
    if not result:
        raise ContractViolation(
            "Legal-entity name has no usable content after normalization.",
            code="ENTITY_RESOLUTION_NAME_INVALID",
        )
    return result


def _required(value: str, *, field: str) -> str:
    result = value.strip()
    if not result:
        raise ContractViolation(
            "Entity-resolution observation field is required.",
            code="ENTITY_RESOLUTION_FIELD_REQUIRED",
            field=field,
        )
    return result


def _optional_normalized(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    normalized = normalize_entity_name(value)
    return normalized or None


def _hmac_token(key: bytes, domain: str, *parts: str) -> str:
    if len(key) < 16:
        raise ContractViolation(
            "Entity-resolution token key must contain at least 16 bytes.",
            code="ENTITY_RESOLUTION_KEY_WEAK",
        )
    material = "\x1f".join((domain, *parts)).encode("utf-8")
    return hmac.new(key, material, hashlib.sha256).hexdigest()


def _prepare(observation: EntityResolutionObservation, key: bytes) -> _PreparedObservation:
    if observation.access_class != "PUBLIC":
        raise ContractViolation(
            "Only public legal-entity observations may enter this model.",
            code="ENTITY_RESOLUTION_ACCESS_FORBIDDEN",
        )
    if observation.quality_status not in _RELEASABLE_QUALITY:
        raise ContractViolation(
            "Entity-resolution observation quality is not releasable.",
            code="ENTITY_RESOLUTION_QUALITY_FORBIDDEN",
        )
    source_system_id = _required(observation.source_system_id, field="source_system_id")
    source_asset_id = _required(observation.source_asset_id, field="source_asset_id")
    source_revision_id = _required(observation.source_revision_id, field="source_revision_id")
    source_record_id = _required(observation.source_record_id, field="source_record_id")
    _required(observation.evidence_id, field="evidence_id")
    normalized_name = normalize_legal_entity_name(observation.legal_name)
    has_scheme = observation.identifier_scheme is not None and bool(
        observation.identifier_scheme.strip()
    )
    has_value = observation.identifier_value is not None and bool(
        observation.identifier_value.strip()
    )
    if has_scheme != has_value:
        raise ContractViolation(
            "Identifier scheme and value must be supplied together.",
            code="ENTITY_RESOLUTION_IDENTIFIER_INCOMPLETE",
        )
    scheme = observation.identifier_scheme.strip().upper() if has_scheme else None
    identifier_token = (
        _hmac_token(
            key,
            "cpdi-entity-resolution-identifier-v1",
            str(scheme),
            str(observation.identifier_value).strip().casefold(),
        )
        if has_value
        else None
    )
    observation_ref = "entity_observation_" + _hmac_token(
        key,
        "cpdi-entity-resolution-observation-v1",
        source_system_id,
        source_asset_id,
        source_revision_id,
        source_record_id,
    )
    compact_name = "".join(normalized_name.split())
    return _PreparedObservation(
        observation=observation,
        observation_ref=observation_ref,
        normalized_name=normalized_name,
        name_prefix=compact_name[:10],
        department=_optional_normalized(observation.department),
        city=_optional_normalized(observation.city),
        ciiu=_optional_normalized(observation.ciiu),
        identifier_scheme=scheme,
        identifier_token=identifier_token,
    )


def _model() -> tuple[dict[str, Any], EntityResolutionModelReceipt]:
    installed = distribution_version("splink")
    if installed != ENTITY_RESOLUTION_SPLINK_VERSION:
        raise ContractViolation(
            "Installed Splink version does not match the reviewed model runtime.",
            code="ENTITY_RESOLUTION_SPLINK_VERSION_MISMATCH",
            details={"expected": ENTITY_RESOLUTION_SPLINK_VERSION, "observed": installed},
        )
    resource = files("cpdi_metrics").joinpath(_MODEL_RESOURCE)
    settings = json.loads(resource.read_text(encoding="utf-8"))
    if (
        settings.get("link_type") != "dedupe_only"
        or settings.get("linker_uid") != "cpdi-legal-entity-bootstrap-v1"
        or len(settings.get("blocking_rules_to_generate_predictions", []))
        != len(_BLOCKING_RULE_IDS)
    ):
        raise ContractViolation(
            "Packaged entity-resolution model is not the reviewed configuration.",
            code="ENTITY_RESOLUTION_MODEL_INVALID",
        )
    receipt = EntityResolutionModelReceipt(
        model_id=ENTITY_RESOLUTION_MODEL_ID,
        model_version=ENTITY_RESOLUTION_MODEL_VERSION,
        model_hash=canonical_json_hash(settings),
        splink_version=installed,
        calibration_status=ENTITY_RESOLUTION_CALIBRATION_STATUS,
        blocking_rule_ids=_BLOCKING_RULE_IDS,
    )
    return settings, receipt


def _empty_batch(
    prepared: list[_PreparedObservation],
    receipt: EntityResolutionModelReceipt,
    minimum_match_probability: float,
) -> EntityMatchCandidateBatch:
    result_hash = canonical_json_hash(
        {
            "model": receipt.to_dict(),
            "observation_refs": [item.observation_ref for item in prepared],
            "comparison_count": 0,
            "minimum_match_probability": minimum_match_probability,
            "candidates": [],
        }
    )
    return EntityMatchCandidateBatch(
        candidates=(),
        model_receipt=receipt,
        observation_count=len(prepared),
        comparison_count=0,
        minimum_match_probability=minimum_match_probability,
        result_hash=result_hash,
    )


def _identifier_signal(
    left: _PreparedObservation, right: _PreparedObservation
) -> Literal["exact_agreement", "conflict", "not_comparable"]:
    if (
        left.identifier_scheme is None
        or right.identifier_scheme is None
        or left.identifier_scheme != right.identifier_scheme
    ):
        return "not_comparable"
    if left.identifier_token == right.identifier_token:
        return "exact_agreement"
    return "conflict"


def resolve_entity_match_candidates(
    observations: Iterable[EntityResolutionObservation],
    *,
    token_key: bytes,
    minimum_match_probability: float = ENTITY_RESOLUTION_DEFAULT_MIN_PROBABILITY,
    max_comparisons: int = ENTITY_RESOLUTION_DEFAULT_MAX_COMPARISONS,
) -> EntityMatchCandidateBatch:
    """Score bounded candidate pairs without merging or retaining literal values."""

    if not 0 <= minimum_match_probability <= 1:
        raise ContractViolation(
            "Entity-resolution probability threshold is invalid.",
            code="ENTITY_RESOLUTION_THRESHOLD_INVALID",
        )
    if not 1 <= max_comparisons <= 20_000_000:
        raise ContractViolation(
            "Entity-resolution comparison bound is invalid.",
            code="ENTITY_RESOLUTION_COMPARISON_BOUND_INVALID",
        )
    prepared = sorted(
        (_prepare(observation, token_key) for observation in observations),
        key=lambda item: item.observation_ref,
    )
    refs = [item.observation_ref for item in prepared]
    if len(refs) != len(set(refs)):
        raise ContractViolation(
            "Entity-resolution observation identity is duplicated.",
            code="ENTITY_RESOLUTION_OBSERVATION_DUPLICATE",
        )
    settings, receipt = _model()
    if len(prepared) < 2:
        return _empty_batch(prepared, receipt, minimum_match_probability)

    table = pa.Table.from_pylist([item.splink_row() for item in prepared])
    blocking_rules = settings["blocking_rules_to_generate_predictions"]
    try:
        analysis = cumulative_comparisons_to_be_scored_from_blocking_rules_data(
            table_or_tables=[table],
            blocking_rules=blocking_rules,
            link_type="dedupe_only",
            db_api=DuckDBAPI(),
            unique_id_column_name="unique_id",
            max_rows_limit=max_comparisons,
        )
    except ValueError as error:
        raise ContractViolation(
            "Entity-resolution blocking rules exceed the configured comparison bound.",
            code="ENTITY_RESOLUTION_COMPARISON_LIMIT_EXCEEDED",
            details={"maximum": max_comparisons},
        ) from error
    analysis_rows = analysis.to_dict("records")
    comparison_count = int(analysis_rows[-1]["cumulative_rows"]) if analysis_rows else 0
    if comparison_count > max_comparisons:
        raise ContractViolation(
            "Entity-resolution candidate comparisons exceed the configured bound.",
            code="ENTITY_RESOLUTION_COMPARISON_LIMIT_EXCEEDED",
            details={"maximum": max_comparisons},
        )
    if comparison_count == 0:
        return _empty_batch(prepared, receipt, minimum_match_probability)

    linker = Linker(
        table,
        copy.deepcopy(settings),
        db_api=DuckDBAPI(),
        set_up_basic_logging=False,
    )
    prediction_rows = linker.inference.predict().as_record_dict(limit=max_comparisons + 1)
    if len(prediction_rows) > max_comparisons:
        raise ContractViolation(
            "Entity-resolution prediction output exceeds the configured bound.",
            code="ENTITY_RESOLUTION_COMPARISON_LIMIT_EXCEEDED",
            details={"maximum": max_comparisons},
        )

    by_ref = {item.observation_ref: item for item in prepared}
    candidates: list[EntityMatchCandidate] = []
    for row in prediction_rows:
        left_ref, right_ref = sorted((str(row["unique_id_l"]), str(row["unique_id_r"])))
        left = by_ref[left_ref]
        right = by_ref[right_ref]
        probability = float(row["match_probability"])
        signal = _identifier_signal(left, right)
        if (
            signal not in {"exact_agreement", "conflict"}
            and probability < minimum_match_probability
        ):
            continue
        try:
            blocking_rule_id = _BLOCKING_RULE_IDS[int(str(row["match_key"]))]
        except (IndexError, TypeError, ValueError) as error:
            raise ContractViolation(
                "Splink prediction references an unknown blocking rule.",
                code="ENTITY_RESOLUTION_BLOCKING_RULE_UNKNOWN",
            ) from error
        pair_hash = canonical_json_hash(
            [ENTITY_RESOLUTION_MODEL_ID, receipt.model_hash, left_ref, right_ref]
        )
        feature_bayes_factors = {
            feature: float(row[f"bf_{feature}"]) for feature in _FEATURE_COLUMNS
        }
        observations_for_pair = (left.observation, right.observation)
        candidates.append(
            EntityMatchCandidate(
                candidate_pair_id=f"entity_match_candidate_{pair_hash}",
                left_observation_ref=left_ref,
                right_observation_ref=right_ref,
                source_system_ids=tuple(
                    sorted({item.source_system_id for item in observations_for_pair})
                ),
                source_asset_ids=tuple(
                    sorted({item.source_asset_id for item in observations_for_pair})
                ),
                source_revision_ids=tuple(
                    sorted({item.source_revision_id for item in observations_for_pair})
                ),
                evidence_ids=tuple(sorted({item.evidence_id for item in observations_for_pair})),
                blocking_rule_id=blocking_rule_id,
                match_probability=probability,
                match_weight=float(row["match_weight"]),
                feature_bayes_factors=feature_bayes_factors,
                identifier_signal=signal,
                candidate_status=(
                    "blocked_identifier_conflict" if signal == "conflict" else "proposed"
                ),
                decision_constraint=(
                    "exact_identifier_conflict"
                    if signal == "conflict"
                    else "probabilistic_review_only"
                ),
                model_receipt=receipt,
            )
        )
    candidates.sort(key=lambda item: (-item.match_probability, item.candidate_pair_id))
    rows = [item.to_row() for item in candidates]
    result_hash = canonical_json_hash(
        {
            "model": receipt.to_dict(),
            "observation_refs": refs,
            "comparison_count": comparison_count,
            "minimum_match_probability": minimum_match_probability,
            "candidates": rows,
        }
    )
    return EntityMatchCandidateBatch(
        candidates=tuple(candidates),
        model_receipt=receipt,
        observation_count=len(prepared),
        comparison_count=comparison_count,
        minimum_match_probability=minimum_match_probability,
        result_hash=result_hash,
    )


__all__ = [
    "ENTITY_RESOLUTION_CALIBRATION_STATUS",
    "ENTITY_RESOLUTION_DEFAULT_MAX_COMPARISONS",
    "ENTITY_RESOLUTION_DEFAULT_MIN_PROBABILITY",
    "ENTITY_RESOLUTION_MODEL_ID",
    "ENTITY_RESOLUTION_MODEL_VERSION",
    "ENTITY_RESOLUTION_SPLINK_VERSION",
    "EntityMatchCandidate",
    "EntityMatchCandidateBatch",
    "EntityResolutionModelReceipt",
    "EntityResolutionObservation",
    "normalize_legal_entity_name",
    "resolve_entity_match_candidates",
]

"""Load and validate evidence-backed whole-resource semantic reviews.

Review files are immutable inputs to source-foundation acceptance.  This
module does not create, repair, or infer a review.  It verifies the review's
resource pins, hashes its evidence and test receipts, and then delegates the
semantic gate to :mod:`source_foundation_acceptance`.

The hashes and PASS statuses are integrity receipts only.  A self-written
PASS plus a matching hash does not establish independent mapping truth or
reviewer intent; the main integration path must keep human promotion/review
authority outside this loader.

Reviews are valid only for the exact source revision observed by the resource
ledger.  The ledger must provide ``source_revision_observed_at``,
``revision_verification_scope=at_recorded_observation_time_only`` and
``response_identity_verified=true``.  The review must repeat that observation,
set ``runtime_recheck_required=true`` and supply ``recheck_by`` no more than
24 hours later.  The default ``current_source`` freshness scope uses expiry as
an offline fail-closed gate for claiming the current source or retrieving new
rows; it does not refetch the inventory.  Explicit ``pinned_revision`` scope
preserves historical reuse of an immutable retained snapshot/report after that
window, without claiming currentness.  Neither scope claims that the source
cannot change before a runtime recheck.

The review artifact format is intentionally small and strict::

    {
        "contract_version": "source-foundation-review/2",
        "artifact_id": "review:source:dataset:revision",
        "resource_pin": {
            "source_identity": "source:dataset",
            "catalog_record_sha256": "...",
            "source_revision_sha256": "...",
            "field_keys": ["a", "b"],
            "field_set_sha256": "...",
        },
        "review": {
            "...": "the source_foundation_acceptance review",
            "source_observation": {
                "source_revision_observed_at": "2026-09-07T00:00:00+00:00",
                "revision_verified_as_of": "2026-09-07T00:00:00+00:00",
                "source_revision_sha256": "...",
                "field_set_sha256": "...",
                "recheck_by": "2026-09-08T00:00:00+00:00",
                "runtime_recheck_required": true,
            },
        },
        "evidence_file": {"path": "evidence.jsonl.gz", "sha256": "...", "records": 1},
        "test_receipts": [{"path": "mapping-tests.json", "sha256": "..."}],
    }

Evidence rows are hash-addressed by their canonical JSON content.  Test
receipt paths and all evidence paths are resolved below the supplied root;
absolute paths, traversal, symlink escapes, missing files, hash mismatches,
stale pins, and failed receipts all fail closed.
"""

from __future__ import annotations

import copy
import gzip
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from cpdi_contracts import canonical_json_hash
from releases.native_stack_r1.source_foundation_acceptance import (
    FRESHNESS_CURRENT_SOURCE,
    FRESHNESS_PINNED_REVISION,
    SOURCE_OBSERVATION_KEYS,
    acceptance_summary as _acceptance_summary,
    digest,
    evidence_row_hash,
    readiness as _readiness,
    semantic_review_errors,
    verify_artifact,
)
from releases.native_stack_r1.source_foundation_verify import validate_retention_shape

REVIEW_CONTRACT_VERSION = "source-foundation-review/2"
REGISTRY_CONTRACT_VERSION = "source-foundation-review-registry/1"
TEST_RECEIPT_CONTRACT_VERSION = "source-foundation-review-test/1"
VALIDATION_SCOPE = "artifact_integrity_and_acceptance_shape_only"

_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_MAX_JSON_BYTES = 8 * 1024 * 1024
_PIN_KEYS = frozenset(
    {
        "source_identity",
        "catalog_record_sha256",
        "source_revision_sha256",
        "field_keys",
        "field_set_sha256",
    }
)
_ARTIFACT_KEYS = frozenset(
    {
        "contract_version",
        "artifact_id",
        "resource_pin",
        "review",
        "evidence_file",
        "test_receipts",
        "retention",
    }
)
_EVIDENCE_FILE_KEYS = frozenset({"path", "sha256", "records"})
_RECEIPT_REF_KEYS = frozenset({"path", "sha256"})


class ReviewRegistryError(ValueError):
    """A stable, fail-closed review or evidence validation error."""

    def __init__(self, code: str, errors: Iterable[str] = ()) -> None:
        self.code = code
        self.errors = tuple(dict.fromkeys(errors))
        suffix = f":{','.join(self.errors)}" if self.errors else ""
        # Deliberately do not include local paths, raw evidence, or payloads.
        super().__init__(f"{code}{suffix}")


@dataclass(frozen=True, slots=True)
class ValidatedReview:
    """A review whose pins, evidence rows, and test receipts were verified.

    Verification is not an independent semantic adjudication.  In
    particular, a self-authored PASS receipt and its hash prove only that the
    referenced file has the declared bytes and shape.
    """

    artifact_id: str
    artifact_path: str
    artifact_sha256: str
    source_identity: str
    catalog_record_sha256: str
    source_revision_sha256: str
    field_keys: tuple[str, ...]
    field_set_sha256: str
    source_revision_observed_at: str
    revision_verified_as_of: str
    recheck_by: str
    _review: dict[str, Any]
    evidence_file_path: str
    evidence_file_sha256: str
    evidence_record_sha256: tuple[str, ...]
    test_receipt_sha256: tuple[str, ...]
    receipts: tuple[ValidatedReceipt, ...]

    @property
    def review(self) -> dict[str, Any]:
        """Return a defensive copy suitable for the acceptance API."""

        return copy.deepcopy(self._review)

    @property
    def evidence_sha256(self) -> tuple[str, ...]:
        """All verified hashes that may be added to the acceptance index."""

        return tuple(
            sorted(
                {
                    self.evidence_file_sha256,
                    *self.evidence_record_sha256,
                    *self.test_receipt_sha256,
                }
            )
        )

    @property
    def validation_scope(self) -> str:
        return VALIDATION_SCOPE

    @property
    def source_observation(self) -> Mapping[str, Any]:
        """The bounded as-of/recheck envelope, without evidence rows."""

        return MappingProxyType(
            {
                "source_revision_observed_at": self.source_revision_observed_at,
                "revision_verified_as_of": self.revision_verified_as_of,
                "source_revision_sha256": self.source_revision_sha256,
                "field_set_sha256": self.field_set_sha256,
                "recheck_by": self.recheck_by,
                "runtime_recheck_required": True,
            }
        )

    def resource_for_readiness(self, resource: Mapping[str, Any]) -> dict[str, Any]:
        """Add only verified evidence hashes to an exact matching resource."""

        return _resource_with_evidence(resource, self)


@dataclass(frozen=True, slots=True)
class ValidatedReceipt:
    """Hash and safe metadata for one independently loaded test receipt."""

    path: str
    sha256: str
    evidence_sha256: tuple[str, ...]
    test_count: int
    status: str = "passed"


@dataclass(frozen=True, slots=True)
class ReviewRegistry:
    """Validated reviews keyed by exact source identity.

    The registry stores review metadata and hashes only; it never retains the
    evidence file rows.  It does not establish independent mapping truth or
    replace human review.  Use :meth:`readiness` or
    :func:`acceptance_summary_with_reviews` as the integration boundary.
    """

    _entries: Mapping[str, ValidatedReview]

    def __post_init__(self) -> None:
        object.__setattr__(self, "_entries", MappingProxyType(dict(self._entries)))

    @property
    def reviews(self) -> Mapping[str, ValidatedReview]:
        """Read-only view of validated entries keyed by source identity."""

        return self._entries

    @property
    def validated_reviews(self) -> Mapping[str, ValidatedReview]:
        """Alias named for main-integration consumers."""

        return self._entries

    @property
    def evidence_hashes(self) -> Mapping[str, tuple[str, ...]]:
        """Verified evidence-file, evidence-row, and receipt hashes by identity."""

        return MappingProxyType(
            {identity: entry.evidence_sha256 for identity, entry in self._entries.items()}
        )

    @property
    def receipt_info(self) -> Mapping[str, tuple[ValidatedReceipt, ...]]:
        """Verified receipt paths, hashes, evidence refs, and test counts."""

        return MappingProxyType(
            {identity: entry.receipts for identity, entry in self._entries.items()}
        )

    @property
    def validation_scope(self) -> str:
        return VALIDATION_SCOPE

    def get(self, source_identity: str) -> ValidatedReview | None:
        return self._entries.get(source_identity)

    def readiness_inputs(
        self, resource: Mapping[str, Any]
    ) -> tuple[dict[str, Any], Mapping[str, Any] | None]:
        """Prepare acceptance inputs without allowing a stale review to apply."""

        identity = _resource_identity(resource)
        entry = self._entries.get(identity)
        if entry is None:
            return copy.deepcopy(dict(resource)), None
        prepared = entry.resource_for_readiness(resource)
        return prepared, entry.review

    def readiness(
        self,
        resource: Mapping[str, Any],
        *,
        as_of: Any = None,
        freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
    ) -> dict[str, Any]:
        """Run readiness for current-source use or pinned historical reuse."""

        prepared, review = self.readiness_inputs(resource)
        return _readiness(
            prepared,
            review,
            as_of=as_of,
            freshness_scope=freshness_scope,
        )


def _reject(code: str, errors: Iterable[str] = ()) -> None:
    raise ReviewRegistryError(code, errors)


def _root_path(root: Path) -> Path:
    if not isinstance(root, Path):
        _reject("REVIEW_ROOT_INVALID")
    try:
        resolved = root.resolve(strict=True)
    except (OSError, RuntimeError):
        _reject("REVIEW_ROOT_INVALID")
    if not resolved.is_dir():
        _reject("REVIEW_ROOT_INVALID")
    return resolved


def _safe_file(root: Path, value: str | Path, code: str) -> tuple[Path, str]:
    if not isinstance(value, (str, Path)) or isinstance(value, bool):
        _reject(code)
    raw = str(value)
    if not raw or "\x00" in raw:
        _reject(code)
    relative = Path(raw)
    if relative.is_absolute() or relative in {Path("."), Path("..")}:  # no absolute/empty path
        _reject(code)
    if any(part in {".", ".."} for part in relative.parts):
        _reject(code)
    candidate = root / relative
    try:
        current = root
        for part in relative.parts:
            current /= part
            if current.is_symlink():
                _reject(code)
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        _reject(code)
    if not resolved.is_relative_to(root) or resolved == root or not resolved.is_file():
        _reject(code)
    return resolved, raw


def _strict_json(value: bytes, code: str) -> Any:
    if len(value) > _MAX_JSON_BYTES:
        _reject(code)

    def duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                _reject(code)
            result[key] = item
        return result

    def reject_constant(_: str) -> None:
        _reject(code)

    try:
        return json.loads(
            value.decode("utf-8"),
            object_pairs_hook=duplicate_keys,
            parse_constant=reject_constant,
        )
    except ReviewRegistryError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        _reject(code)


def _read_json(path: Path, code: str) -> Any:
    try:
        return _strict_json(path.read_bytes(), code)
    except ReviewRegistryError:
        raise
    except OSError:
        _reject(code)


def _hash(value: Any, code: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        _reject(code)
    return value


def _hash_list(value: Any, code: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or (not allow_empty and not value):
        _reject(code)
    result = tuple(_hash(item, code) for item in value)
    if len(set(result)) != len(result):
        _reject(code)
    return result


def _field_keys(value: Any, code: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        _reject(code)
    result = tuple(value)
    if len(set(result)) != len(result):
        _reject(code)
    return result


def _field_set_hash(field_keys: Iterable[str]) -> str:
    return canonical_json_hash(sorted(field_keys))


@dataclass(frozen=True, slots=True)
class _ResourcePin:
    source_identity: str
    catalog_record_sha256: str
    source_revision_sha256: str
    field_keys: tuple[str, ...]
    field_set_sha256: str
    verified_evidence_sha256: tuple[str, ...]


def _resource_pin(resource: Mapping[str, Any]) -> _ResourcePin:
    if not isinstance(resource, Mapping):
        _reject("RESOURCE_INVALID")
    identity = resource.get("source_identity")
    if not isinstance(identity, str) or not identity:
        _reject("RESOURCE_IDENTITY_INVALID")
    catalog = _hash(resource.get("catalog_record_sha256"), "RESOURCE_CATALOG_HASH_INVALID")
    revision = _hash(resource.get("source_revision_sha256"), "RESOURCE_REVISION_HASH_INVALID")
    fields = _field_keys(resource.get("field_keys"), "RESOURCE_FIELD_SET_INVALID")
    available = _hash_list(
        resource.get("verified_evidence_sha256"),
        "RESOURCE_EVIDENCE_INDEX_INVALID",
        allow_empty=True,
    )
    return _ResourcePin(
        source_identity=identity,
        catalog_record_sha256=catalog,
        source_revision_sha256=revision,
        field_keys=fields,
        field_set_sha256=_field_set_hash(fields),
        verified_evidence_sha256=available,
    )


def _resource_identity(resource: Mapping[str, Any]) -> str:
    if not isinstance(resource, Mapping):
        _reject("RESOURCE_INVALID")
    identity = resource.get("source_identity")
    if not isinstance(identity, str) or not identity:
        _reject("RESOURCE_IDENTITY_INVALID")
    return identity


def _artifact_pin(value: Any) -> _ResourcePin:
    if not isinstance(value, Mapping) or set(value) != _PIN_KEYS:
        _reject("REVIEW_RESOURCE_PIN_INVALID")
    identity = value.get("source_identity")
    if not isinstance(identity, str) or not identity:
        _reject("REVIEW_RESOURCE_PIN_INVALID")
    fields = _field_keys(value.get("field_keys"), "REVIEW_FIELD_SET_INVALID")
    catalog = _hash(value.get("catalog_record_sha256"), "REVIEW_CATALOG_HASH_INVALID")
    revision = _hash(value.get("source_revision_sha256"), "REVIEW_REVISION_HASH_INVALID")
    field_set = _hash(value.get("field_set_sha256"), "REVIEW_FIELD_SET_HASH_INVALID")
    if field_set != _field_set_hash(fields):
        _reject("REVIEW_FIELD_SET_HASH_MISMATCH")
    return _ResourcePin(
        source_identity=identity,
        catalog_record_sha256=catalog,
        source_revision_sha256=revision,
        field_keys=fields,
        field_set_sha256=field_set,
        verified_evidence_sha256=(),
    )


def _observation_pin(review: Mapping[str, Any]) -> dict[str, Any]:
    observation = review.get("source_observation")
    if not isinstance(observation, Mapping) or set(observation) != SOURCE_OBSERVATION_KEYS:
        _reject("REVIEW_SOURCE_OBSERVATION_INVALID")
    for key in (
        "source_revision_observed_at",
        "revision_verified_as_of",
        "recheck_by",
    ):
        if not isinstance(observation.get(key), str) or not observation[key]:
            _reject("REVIEW_SOURCE_OBSERVATION_INVALID")
    _hash(observation.get("source_revision_sha256"), "REVIEW_SOURCE_OBSERVATION_INVALID")
    _hash(observation.get("field_set_sha256"), "REVIEW_SOURCE_OBSERVATION_INVALID")
    if observation.get("runtime_recheck_required") is not True:
        _reject("REVIEW_SOURCE_OBSERVATION_INVALID")
    return dict(observation)


def _assert_pin_matches(resource: _ResourcePin, artifact: _ResourcePin) -> None:
    if artifact.source_identity != resource.source_identity:
        _reject("REVIEW_RESOURCE_IDENTITY_MISMATCH")
    if artifact.catalog_record_sha256 != resource.catalog_record_sha256:
        _reject("REVIEW_CATALOG_REVISION_MISMATCH")
    if artifact.source_revision_sha256 != resource.source_revision_sha256:
        _reject("REVIEW_SOURCE_REVISION_MISMATCH")
    if set(artifact.field_keys) != set(resource.field_keys):
        _reject("REVIEW_FIELD_SET_MISMATCH")
    if artifact.field_set_sha256 != resource.field_set_sha256:
        _reject("REVIEW_FIELD_SET_HASH_MISMATCH")


def _retention_check(value: Any, code: str) -> None:
    try:
        validate_retention_shape(value)
    except (TypeError, ValueError):
        _reject(code)


def _read_evidence_rows(
    root: Path,
    declaration: Mapping[str, Any],
    pin: _ResourcePin,
    observation: Mapping[str, Any],
) -> tuple[str, tuple[str, ...]]:
    if set(declaration) != _EVIDENCE_FILE_KEYS:
        _reject("EVIDENCE_FILE_DECLARATION_INVALID")
    path_value = declaration.get("path")
    if not isinstance(path_value, str) or not path_value.endswith(".jsonl.gz"):
        _reject("EVIDENCE_FILE_DECLARATION_INVALID")
    expected_hash = _hash(declaration.get("sha256"), "EVIDENCE_FILE_HASH_INVALID")
    records = declaration.get("records")
    if type(records) is not int or records <= 0:
        _reject("EVIDENCE_FILE_COUNT_INVALID")
    path, relative = _safe_file(root, path_value, "EVIDENCE_PATH_INVALID")
    try:
        verify_artifact(root, relative, expected_hash, records)
    except ReviewRegistryError:
        raise
    except OSError:
        _reject("EVIDENCE_FILE_INVALID")
    except ValueError as error:
        message = str(error)
        if "HASH_MISMATCH" in message:
            _reject("EVIDENCE_FILE_HASH_MISMATCH")
        if "COUNT_MISMATCH" in message:
            _reject("EVIDENCE_FILE_COUNT_MISMATCH")
        if "REFERENCE_INVALID" in message:
            _reject("EVIDENCE_PATH_INVALID")
        if "FRAMING" in message:
            _reject("EVIDENCE_JSONL_FRAMING")
        _reject("EVIDENCE_FILE_INVALID")

    hashes: list[str] = []
    try:
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            for _ordinal in range(1, records + 1):
                line = stream.readline()
                if not line or not line.endswith("\n") or not line.strip():
                    _reject("EVIDENCE_JSONL_FRAMING")
                parsed = _strict_json(line.encode("utf-8"), "EVIDENCE_JSON_INVALID")
                if not isinstance(parsed, dict):
                    _reject("EVIDENCE_RECORD_INVALID")
                _validate_evidence_record(parsed, pin, observation)
                try:
                    record_hash = evidence_row_hash(parsed)
                except (TypeError, ValueError):
                    _reject("EVIDENCE_RECORD_HASH_INVALID")
                if record_hash in hashes:
                    _reject("EVIDENCE_DUPLICATE_RECORD")
                hashes.append(record_hash)
            if stream.readline():
                _reject("EVIDENCE_FILE_COUNT_MISMATCH")
    except ReviewRegistryError:
        raise
    except (OSError, EOFError, UnicodeError):
        _reject("EVIDENCE_FILE_INVALID")
    if len(hashes) != records:
        _reject("EVIDENCE_FILE_COUNT_MISMATCH")
    return expected_hash, tuple(hashes)


def _validate_evidence_record(
    record: Mapping[str, Any], pin: _ResourcePin, observation: Mapping[str, Any]
) -> None:
    _retention_check(record, "EVIDENCE_RETENTION_INVALID")
    if "evidence_sha256" in record or "record_sha256" in record:
        _reject("EVIDENCE_SELF_HASH_FORBIDDEN")
    if record.get("source_identity") != pin.source_identity:
        _reject("EVIDENCE_RESOURCE_IDENTITY_MISMATCH")
    if record.get("catalog_record_sha256") != pin.catalog_record_sha256:
        _reject("EVIDENCE_CATALOG_REVISION_MISMATCH")
    if record.get("source_revision_sha256") != pin.source_revision_sha256:
        _reject("EVIDENCE_SOURCE_REVISION_MISMATCH")
    if record.get("source_revision_observed_at") != observation["source_revision_observed_at"]:
        _reject("EVIDENCE_SOURCE_OBSERVATION_MISMATCH")
    if record.get("revision_verified_as_of") != observation["revision_verified_as_of"]:
        _reject("EVIDENCE_SOURCE_OBSERVATION_MISMATCH")
    kind = record.get("evidence_kind")
    if not isinstance(kind, str) or not kind:
        _reject("EVIDENCE_KIND_MISSING")
    if "source_field_key" in record:
        field_key = record.get("source_field_key")
        if not isinstance(field_key, str) or field_key not in pin.field_keys:
            _reject("EVIDENCE_FIELD_KEY_INVALID")
    if "field_keys" in record:
        fields = _field_keys(record.get("field_keys"), "EVIDENCE_FIELD_SET_INVALID")
        field_set = record.get("field_set_sha256")
        if _hash(field_set, "EVIDENCE_FIELD_SET_HASH_INVALID") != _field_set_hash(fields):
            _reject("EVIDENCE_FIELD_SET_HASH_MISMATCH")
        if set(fields) != set(pin.field_keys):
            _reject("EVIDENCE_FIELD_SET_MISMATCH")


def _review_evidence_refs(review: Mapping[str, Any]) -> tuple[str, ...]:
    references: list[str] = []
    dispositions = review.get("field_dispositions")
    if isinstance(dispositions, list):
        values: Iterable[Any] = dispositions
        for item in values:
            if isinstance(item, Mapping) and isinstance(item.get("evidence_sha256"), list):
                references.extend(item["evidence_sha256"])
    aspects = review.get("aspects")
    if isinstance(aspects, Mapping):
        for item in aspects.values():
            if isinstance(item, Mapping) and isinstance(item.get("evidence_sha256"), list):
                references.extend(item["evidence_sha256"])
    return tuple(references)


def _validate_review_evidence_refs(
    review: Mapping[str, Any], evidence_hashes: set[str]
) -> tuple[str, ...]:
    references = _review_evidence_refs(review)
    for reference in references:
        if not isinstance(reference, str) or _SHA256.fullmatch(reference) is None:
            _reject("REVIEW_EVIDENCE_REFERENCE_INVALID")
    missing = sorted(set(references) - evidence_hashes)
    if missing:
        _reject("REVIEW_EVIDENCE_REFERENCE_MISSING")
    return references


def _receipt_pin(
    receipt: Mapping[str, Any],
    artifact_id: str,
    pin: _ResourcePin,
    observation: Mapping[str, Any],
) -> None:
    if receipt.get("contract_version") != TEST_RECEIPT_CONTRACT_VERSION:
        _reject("TEST_RECEIPT_CONTRACT_INVALID")
    if receipt.get("artifact_id") != artifact_id:
        _reject("TEST_RECEIPT_ARTIFACT_MISMATCH")
    if receipt.get("source_identity") != pin.source_identity:
        _reject("TEST_RECEIPT_RESOURCE_IDENTITY_MISMATCH")
    if receipt.get("catalog_record_sha256") != pin.catalog_record_sha256:
        _reject("TEST_RECEIPT_CATALOG_REVISION_MISMATCH")
    if receipt.get("source_revision_sha256") != pin.source_revision_sha256:
        _reject("TEST_RECEIPT_SOURCE_REVISION_MISMATCH")
    if receipt.get("source_revision_observed_at") != observation["source_revision_observed_at"]:
        _reject("TEST_RECEIPT_SOURCE_OBSERVATION_MISMATCH")
    if receipt.get("revision_verified_as_of") != observation["revision_verified_as_of"]:
        _reject("TEST_RECEIPT_SOURCE_OBSERVATION_MISMATCH")
    fields = _field_keys(receipt.get("field_keys"), "TEST_RECEIPT_FIELD_SET_INVALID")
    if set(fields) != set(pin.field_keys):
        _reject("TEST_RECEIPT_FIELD_SET_MISMATCH")
    if _hash(receipt.get("field_set_sha256"), "TEST_RECEIPT_FIELD_SET_HASH_INVALID") != (
        pin.field_set_sha256
    ):
        _reject("TEST_RECEIPT_FIELD_SET_HASH_MISMATCH")
    if receipt.get("status") != "passed":
        _reject("TEST_RECEIPT_FAILED")
    tests = receipt.get("tests")
    if not isinstance(tests, list) or not tests:
        _reject("TEST_RECEIPT_TESTS_MISSING")
    _retention_check(receipt, "TEST_RECEIPT_RETENTION_INVALID")
    for test in tests:
        if not isinstance(test, Mapping) or test.get("status") != "passed":
            _reject("TEST_RECEIPT_FAILED")
        if "passed" in test and test.get("passed") is not True:
            _reject("TEST_RECEIPT_FAILED")
        if any(test.get(key) not in (None, "", [], {}) for key in ("error", "failure")):
            _reject("TEST_RECEIPT_FAILED")


def _receipt_evidence_refs(receipt: Mapping[str, Any]) -> tuple[str, ...]:
    references: list[str] = []
    top_level = receipt.get("evidence_sha256")
    if not isinstance(top_level, list):
        _reject("TEST_RECEIPT_EVIDENCE_MISSING")
    references.extend(top_level)
    tests = receipt.get("tests")
    if not isinstance(tests, list):
        _reject("TEST_RECEIPT_TESTS_MISSING")
    for test in tests:
        if not isinstance(test, Mapping):
            _reject("TEST_RECEIPT_FAILED")
        refs = test.get("evidence_sha256")
        if refs is not None:
            if not isinstance(refs, list):
                _reject("TEST_RECEIPT_EVIDENCE_INVALID")
            references.extend(refs)
    if not references:
        _reject("TEST_RECEIPT_EVIDENCE_MISSING")
    for reference in references:
        if not isinstance(reference, str) or _SHA256.fullmatch(reference) is None:
            _reject("TEST_RECEIPT_EVIDENCE_INVALID")
    return tuple(references)


def _load_test_receipts(
    root: Path,
    declarations: Any,
    artifact_id: str,
    pin: _ResourcePin,
    evidence_hashes: set[str],
    observation: Mapping[str, Any],
) -> tuple[ValidatedReceipt, ...]:
    if not isinstance(declarations, list) or not declarations:
        _reject("TEST_RECEIPTS_MISSING")
    receipts: list[ValidatedReceipt] = []
    declared_paths: set[str] = set()
    for declaration in declarations:
        if not isinstance(declaration, Mapping) or set(declaration) != _RECEIPT_REF_KEYS:
            _reject("TEST_RECEIPT_DECLARATION_INVALID")
        path_value = declaration.get("path")
        if not isinstance(path_value, str) or path_value in declared_paths:
            _reject("TEST_RECEIPT_DECLARATION_INVALID")
        declared_paths.add(path_value)
        expected_hash = _hash(declaration.get("sha256"), "TEST_RECEIPT_HASH_INVALID")
        if expected_hash in {receipt.sha256 for receipt in receipts}:
            _reject("TEST_RECEIPT_DECLARATION_INVALID")
        path, _ = _safe_file(root, path_value, "TEST_RECEIPT_PATH_INVALID")
        try:
            actual_hash = digest(path)
        except OSError:
            _reject("TEST_RECEIPT_INVALID")
        if actual_hash != expected_hash:
            _reject("TEST_RECEIPT_HASH_MISMATCH")
        payload = _read_json(path, "TEST_RECEIPT_INVALID")
        if not isinstance(payload, dict):
            _reject("TEST_RECEIPT_INVALID")
        _receipt_pin(payload, artifact_id, pin, observation)
        refs = _receipt_evidence_refs(payload)
        missing = sorted(set(refs) - evidence_hashes)
        if missing:
            _reject("TEST_RECEIPT_EVIDENCE_REFERENCE_MISSING")
        receipts.append(
            ValidatedReceipt(
                path=path_value,
                sha256=expected_hash,
                evidence_sha256=tuple(sorted(set(refs))),
                test_count=len(payload["tests"]),
            )
        )
    return tuple(receipts)


def _validate_artifact(
    root: Path,
    artifact_path: str | Path,
    resource: Mapping[str, Any],
    expected_artifact_sha256: str | None = None,
    *,
    as_of: Any = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> ValidatedReview:
    resource_pin = _resource_pin(resource)
    path, relative = _safe_file(root, artifact_path, "REVIEW_ARTIFACT_PATH_INVALID")
    try:
        artifact_sha256 = digest(path)
    except OSError:
        _reject("REVIEW_ARTIFACT_INVALID")
    if expected_artifact_sha256 is not None:
        expected_artifact_sha256 = _hash(expected_artifact_sha256, "REVIEW_ARTIFACT_HASH_INVALID")
        if artifact_sha256 != expected_artifact_sha256:
            _reject("REVIEW_ARTIFACT_HASH_MISMATCH")
    payload = _read_json(path, "REVIEW_ARTIFACT_INVALID")
    if not isinstance(payload, dict) or set(payload) - _ARTIFACT_KEYS:
        _reject("REVIEW_ARTIFACT_SCHEMA_INVALID")
    if payload.get("contract_version") != REVIEW_CONTRACT_VERSION:
        _reject("REVIEW_CONTRACT_INVALID")
    artifact_id = payload.get("artifact_id")
    if not isinstance(artifact_id, str) or not artifact_id:
        _reject("REVIEW_ARTIFACT_ID_INVALID")
    _retention_check(payload, "REVIEW_RETENTION_INVALID")
    artifact_pin = _artifact_pin(payload.get("resource_pin"))
    _assert_pin_matches(resource_pin, artifact_pin)
    review = payload.get("review")
    if not isinstance(review, Mapping):
        _reject("REVIEW_PAYLOAD_INVALID")
    _retention_check(review, "REVIEW_RETENTION_INVALID")
    observation = _observation_pin(review)

    evidence_declaration = payload.get("evidence_file")
    if not isinstance(evidence_declaration, Mapping):
        _reject("EVIDENCE_FILE_DECLARATION_INVALID")
    evidence_file_sha256, evidence_record_hashes = _read_evidence_rows(
        root, evidence_declaration, resource_pin, observation
    )
    evidence_hashes = set(evidence_record_hashes)
    _validate_review_evidence_refs(review, evidence_hashes)

    receipts = _load_test_receipts(
        root,
        payload.get("test_receipts"),
        artifact_id,
        resource_pin,
        evidence_hashes,
        observation,
    )
    receipt_hashes = tuple(receipt.sha256 for receipt in receipts)
    review_receipts = _hash_list(review.get("test_receipt_sha256"), "REVIEW_TEST_RECEIPTS_INVALID")
    if set(review_receipts) != set(receipt_hashes):
        _reject("REVIEW_TEST_RECEIPT_REFERENCE_MISMATCH")

    available = set(resource_pin.verified_evidence_sha256)
    available.update(evidence_record_hashes)
    available.add(evidence_file_sha256)
    available.update(receipt_hashes)
    review_resource = dict(resource)
    review_resource["verified_evidence_sha256"] = sorted(available)
    errors = semantic_review_errors(
        review_resource,
        review,
        as_of=as_of,
        freshness_scope=freshness_scope,
    )
    if errors:
        _reject("REVIEW_ACCEPTANCE_FAILED", errors)
    return ValidatedReview(
        artifact_id=artifact_id,
        artifact_path=relative,
        artifact_sha256=artifact_sha256,
        source_identity=resource_pin.source_identity,
        catalog_record_sha256=resource_pin.catalog_record_sha256,
        source_revision_sha256=resource_pin.source_revision_sha256,
        field_keys=resource_pin.field_keys,
        field_set_sha256=resource_pin.field_set_sha256,
        source_revision_observed_at=observation["source_revision_observed_at"],
        revision_verified_as_of=observation["revision_verified_as_of"],
        recheck_by=observation["recheck_by"],
        _review=copy.deepcopy(dict(review)),
        evidence_file_path=str(evidence_declaration["path"]),
        evidence_file_sha256=evidence_file_sha256,
        evidence_record_sha256=tuple(sorted(evidence_record_hashes)),
        test_receipt_sha256=tuple(sorted(receipt_hashes)),
        receipts=receipts,
    )


def _resource_index(
    resources: Iterable[Mapping[str, Any]] | Mapping[str, Any],
) -> dict[str, Mapping[str, Any]]:
    keyed = isinstance(resources, Mapping) and "source_identity" not in resources
    if isinstance(resources, Mapping) and not keyed:
        values: Iterable[tuple[str | None, Mapping[str, Any]]] = ((None, resources),)
    elif keyed:
        try:
            values = resources.items()
        except AttributeError:
            _reject("RESOURCE_COLLECTION_INVALID")
    else:
        values = ((None, resource) for resource in resources)
    index: dict[str, Mapping[str, Any]] = {}
    try:
        for mapping_key, resource in values:
            identity = _resource_identity(resource)
            if mapping_key is not None and mapping_key != identity:
                _reject("RESOURCE_MAPPING_KEY_MISMATCH")
            if identity in index:
                _reject("FOUNDATION_DUPLICATE_RESOURCE")
            index[identity] = resource
    except TypeError:
        _reject("RESOURCE_COLLECTION_INVALID")
    return index


def _load_review_paths(
    root: Path,
    review_paths: Iterable[str | Path] | str | Path,
    resources: Iterable[Mapping[str, Any]] | Mapping[str, Any],
    *,
    expected_artifact_sha256: Mapping[str, str] | None = None,
    as_of: Any = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> ReviewRegistry:
    """Load review artifacts and return only entries that pass every gate.

    ``resources`` is the current source-foundation resource ledger (or one
    resource).  Review artifacts for absent resources, duplicate identities,
    stale revisions, missing evidence, failed tests, and unsafe paths are
    rejected.  A missing review is not synthesized.
    """

    resolved_root = _root_path(root)
    index = _resource_index(resources)
    if isinstance(review_paths, (str, Path)):
        paths: Sequence[str | Path] = (review_paths,)
    else:
        try:
            paths = tuple(review_paths)
        except TypeError:
            _reject("REVIEW_COLLECTION_INVALID")
    expected = expected_artifact_sha256 or {}
    entries: dict[str, ValidatedReview] = {}
    seen_paths: set[str] = set()
    for artifact_path in paths:
        path, relative = _safe_file(resolved_root, artifact_path, "REVIEW_ARTIFACT_PATH_INVALID")
        if relative in seen_paths:
            _reject("REVIEW_ARTIFACT_DUPLICATE")
        seen_paths.add(relative)
        try:
            artifact_document = _read_json(path, "REVIEW_ARTIFACT_INVALID")
        except ReviewRegistryError:
            raise
        if not isinstance(artifact_document, Mapping):
            _reject("REVIEW_ARTIFACT_INVALID")
        artifact_pin = _artifact_pin(artifact_document.get("resource_pin"))
        resource = index.get(artifact_pin.source_identity)
        if resource is None:
            _reject("FOUNDATION_REVIEW_FOR_ABSENT_RESOURCE")
        entry = _validate_artifact(
            resolved_root,
            relative,
            resource,
            expected_artifact_sha256=expected.get(relative),
            as_of=as_of,
            freshness_scope=freshness_scope,
        )
        if entry.source_identity in entries:
            _reject("FOUNDATION_DUPLICATE_REVIEW")
        entries[entry.source_identity] = entry
    return ReviewRegistry(entries)


def _discovered_review_paths(root: Path) -> tuple[str, ...]:
    candidates: set[str] = set()
    for pattern in ("review.json", "review-*.json", "*.review.json"):
        candidates.update(path.name for path in root.glob(pattern) if path.is_file())
    return tuple(sorted(candidates))


def load_reviews(
    root: Path,
    resources: Mapping[str, dict[str, Any]],
    *,
    review_paths: Iterable[str | Path] | str | Path | None = None,
    as_of: Any = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> ReviewRegistry:
    """Load validated reviews and independently verified evidence metadata.

    ``resources`` must be keyed by ``source_identity``.  With no keyword
    override, ``root/review-registry.json`` is used when present; otherwise
    only ``review.json``, ``review-*.json`` and ``*.review.json`` are loaded.
    Evidence and test-receipt paths inside each artifact remain relative to
    ``root`` and are hash-verified before a review is returned.

    The returned registry exposes ``validated_reviews``, ``evidence_hashes``,
    and ``receipt_info``.  These are integrity/shape receipts, not independent
    proof that a mapping is true.  A self-written PASS plus a matching hash
    proves only artifact integrity and receipt shape, not independent mapping
    truth.  The caller retains human review and promotion authority.  The
    default ``current_source`` scope expires at ``recheck_by``; pass the
    explicit ``pinned_revision`` scope only when reusing the retained pinned
    snapshot historically, not to claim the source is current.
    """

    resolved_root = _root_path(root)
    if review_paths is not None:
        return _load_review_paths(
            resolved_root,
            review_paths,
            resources,
            as_of=as_of,
            freshness_scope=freshness_scope,
        )
    manifest = resolved_root / "review-registry.json"
    if manifest.is_file():
        return load_registry_manifest(
            resolved_root,
            manifest.name,
            resources,
            as_of=as_of,
            freshness_scope=freshness_scope,
        )
    return _load_review_paths(
        resolved_root,
        _discovered_review_paths(resolved_root),
        resources,
        as_of=as_of,
        freshness_scope=freshness_scope,
    )


def load_registry_manifest(
    root: Path,
    registry_path: str | Path,
    resources: Iterable[Mapping[str, Any]] | Mapping[str, Any],
    *,
    as_of: Any = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> ReviewRegistry:
    """Load a hash-pinned review registry manifest and its review artifacts."""

    resolved_root = _root_path(root)
    manifest_path, _ = _safe_file(resolved_root, registry_path, "REVIEW_REGISTRY_PATH_INVALID")
    payload = _read_json(manifest_path, "REVIEW_REGISTRY_INVALID")
    if not isinstance(payload, dict) or set(payload) != {"contract_version", "reviews"}:
        _reject("REVIEW_REGISTRY_INVALID")
    if payload.get("contract_version") != REGISTRY_CONTRACT_VERSION:
        _reject("REVIEW_REGISTRY_CONTRACT_INVALID")
    declarations = payload.get("reviews")
    if not isinstance(declarations, list):
        _reject("REVIEW_REGISTRY_INVALID")
    paths: list[str] = []
    hashes: dict[str, str] = {}
    for declaration in declarations:
        if not isinstance(declaration, Mapping) or set(declaration) != _RECEIPT_REF_KEYS:
            _reject("REVIEW_REGISTRY_ENTRY_INVALID")
        path = declaration.get("path")
        if not isinstance(path, str) or path in hashes:
            _reject("REVIEW_REGISTRY_ENTRY_INVALID")
        expected_hash = _hash(declaration.get("sha256"), "REVIEW_ARTIFACT_HASH_INVALID")
        paths.append(path)
        hashes[path] = expected_hash
    return _load_review_paths(
        resolved_root,
        paths,
        resources,
        expected_artifact_sha256=hashes,
        as_of=as_of,
        freshness_scope=freshness_scope,
    )


def _resource_with_evidence(resource: Mapping[str, Any], entry: ValidatedReview) -> dict[str, Any]:
    pin = _resource_pin(resource)
    expected = _ResourcePin(
        source_identity=entry.source_identity,
        catalog_record_sha256=entry.catalog_record_sha256,
        source_revision_sha256=entry.source_revision_sha256,
        field_keys=entry.field_keys,
        field_set_sha256=entry.field_set_sha256,
        verified_evidence_sha256=(),
    )
    _assert_pin_matches(pin, expected)
    prepared = copy.deepcopy(dict(resource))
    available = set(pin.verified_evidence_sha256)
    available.update(entry.evidence_sha256)
    prepared["verified_evidence_sha256"] = sorted(available)
    return prepared


def readiness_with_review(
    resource: Mapping[str, Any],
    review: ValidatedReview,
    *,
    as_of: Any = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> dict[str, Any]:
    """Run readiness using one validated review and its evidence."""

    if not isinstance(review, ValidatedReview):
        _reject("VALIDATED_REVIEW_REQUIRED")
    return _readiness(
        review.resource_for_readiness(resource),
        review.review,
        as_of=as_of,
        freshness_scope=freshness_scope,
    )


def readiness_with_reviews(
    resource: Mapping[str, Any],
    registry: ReviewRegistry,
    *,
    as_of: Any = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> dict[str, Any]:
    """Main-integration API for one resource plus a validated review registry."""

    if not isinstance(registry, ReviewRegistry):
        _reject("REVIEW_REGISTRY_REQUIRED")
    return registry.readiness(
        resource,
        as_of=as_of,
        freshness_scope=freshness_scope,
    )


def acceptance_summary_with_reviews(
    resources: Iterable[Mapping[str, Any]] | Mapping[str, Any],
    registry: ReviewRegistry,
    *,
    nondata_dispositions: Iterable[Mapping[str, Any]] = (),
    as_of: Any = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> dict[str, Any]:
    """Feed validated reviews and evidence into the canonical summary gate."""

    if not isinstance(registry, ReviewRegistry):
        _reject("REVIEW_REGISTRY_REQUIRED")
    if isinstance(resources, Mapping) and "source_identity" not in resources:
        resource_list = list(resources.values())
    elif isinstance(resources, Mapping):
        resource_list = [resources]
    else:
        resource_list = list(resources)
    identities = {_resource_identity(resource) for resource in resource_list}
    if set(registry.reviews) - identities:
        _reject("FOUNDATION_REVIEW_FOR_ABSENT_RESOURCE")
    prepared: list[dict[str, Any]] = []
    reviews: list[Mapping[str, Any]] = []
    for resource in resource_list:
        ready_resource, review = registry.readiness_inputs(resource)
        prepared.append(ready_resource)
        if review is not None:
            reviews.append(review)
    return _acceptance_summary(
        prepared,
        reviews,
        nondata_dispositions=nondata_dispositions,
        as_of=as_of,
        freshness_scope=freshness_scope,
    )


__all__ = [
    "FRESHNESS_CURRENT_SOURCE",
    "FRESHNESS_PINNED_REVISION",
    "REGISTRY_CONTRACT_VERSION",
    "REVIEW_CONTRACT_VERSION",
    "TEST_RECEIPT_CONTRACT_VERSION",
    "VALIDATION_SCOPE",
    "ReviewRegistry",
    "ReviewRegistryError",
    "ValidatedReceipt",
    "ValidatedReview",
    "acceptance_summary_with_reviews",
    "load_registry_manifest",
    "load_reviews",
    "readiness_with_review",
    "readiness_with_reviews",
]

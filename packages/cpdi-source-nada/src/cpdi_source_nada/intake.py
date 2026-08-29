"""P10 GEIH package descriptors and human-assisted local intake.

This module deliberately models the public NADA metadata page and the
download descriptors without attempting to fetch package bytes.  DANE's
current microdata page presents the public ZIPs behind a human reCAPTCHA;
the connector must preserve that boundary rather than automate or imply a
successful download.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cpdi_contracts import FetchRequest, HashRef
from cpdi_source_nada.contracts import NADA_HOST_POLICY_ID, NADA_SOURCE_SYSTEM_ID

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_HTTPS_HOST = "microdatos.dane.gov.co"
_MAX_PACKAGE_BYTES = 512 * 1024 * 1024


class NadaIntakeValidationError(ValueError):
    """A caller-supplied local package failed a deterministic intake check."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class NadaRelatedMaterial:
    """A documentation distribution advertised by the official study page."""

    resource_id: str
    title: str
    official_url: str
    filename: str
    extension: str
    media_type_hint: str
    size_display: str | None
    author: str | None
    date: str | None
    language: str | None


@dataclass(frozen=True, slots=True)
class NadaPackageDescriptor:
    """A public monthly ZIP descriptor, not a downloaded package."""

    study_idno: str
    numeric_study_id: int
    period: str
    label: str
    resource_id: str
    official_filename: str
    official_url: str
    size_display: str
    expected_size_bytes: int | None
    media_type: str
    access_class: str
    automated_retrieval_status: str
    blocking_reason: str
    source_page_url: str

    @classmethod
    def from_record(
        cls, record: Mapping[str, Any], *, study_idno: str, numeric_id: int
    ) -> NadaPackageDescriptor:
        """Validate and normalize one fixture record without retaining rows."""
        required = ("period", "label", "resource_id", "filename", "url", "size_display")
        missing = [key for key in required if not str(record.get(key) or "").strip()]
        if missing:
            raise NadaIntakeValidationError(
                f"GEIH package descriptor is missing {', '.join(missing)}",
                code="NADA_PACKAGE_DESCRIPTOR",
            )
        url = _official_url(record["url"])
        filename = str(record["filename"]).strip()
        if not filename.lower().endswith(".zip"):
            raise NadaIntakeValidationError(
                "GEIH package descriptor filename is not a ZIP", code="NADA_PACKAGE_FILENAME"
            )
        expected_size = record.get("expected_size_bytes")
        if expected_size is not None and (not isinstance(expected_size, int) or expected_size < 0):
            raise NadaIntakeValidationError(
                "GEIH package descriptor size must be a non-negative integer",
                code="NADA_PACKAGE_SIZE",
            )
        status = str(record.get("automated_retrieval_status") or "").strip()
        reason = str(record.get("blocking_reason") or "").strip()
        if status != "blocked" or reason != "human_recaptcha_required":
            raise NadaIntakeValidationError(
                "GEIH package retrieval must remain blocked by human reCAPTCHA",
                code="NADA_RECAPTCHA_BOUNDARY",
            )
        return cls(
            study_idno=study_idno,
            numeric_study_id=numeric_id,
            period=str(record["period"]).strip(),
            label=str(record["label"]).strip(),
            resource_id=str(record["resource_id"]).strip(),
            official_filename=filename,
            official_url=url,
            size_display=str(record["size_display"]).strip(),
            expected_size_bytes=expected_size,
            media_type=str(record.get("media_type") or "application/zip").strip(),
            access_class=str(record.get("access_class") or "PUBLIC").strip(),
            automated_retrieval_status=status,
            blocking_reason=reason,
            source_page_url=_official_url(record.get("source_page_url") or ""),
        )


@dataclass(frozen=True, slots=True)
class NadaStudyDescriptor:
    """Normalized, source-linked metadata for one NADA study."""

    numeric_id: int
    idno: str
    title: str
    catalog_url: str
    related_materials_url: str
    package_page_url: str
    metadata: Mapping[str, Any]
    related_materials: tuple[NadaRelatedMaterial, ...]
    monthly_packages: tuple[NadaPackageDescriptor, ...]
    observed_at: str

    @classmethod
    def from_fixture(cls, payload: Mapping[str, Any]) -> NadaStudyDescriptor:
        study = payload.get("study")
        if not isinstance(study, Mapping):
            raise NadaIntakeValidationError(
                "GEIH fixture has no study object", code="NADA_FIXTURE_SHAPE"
            )
        numeric_id = study.get("numeric_id")
        if numeric_id != 900:
            raise NadaIntakeValidationError(
                "GEIH fixture must identify numeric study 900", code="NADA_GEIH_ID"
            )
        idno = str(study.get("idno") or "").strip()
        if idno != "DANE-DIMPE-GEIH-2026":
            raise NadaIntakeValidationError(
                "GEIH fixture has an unexpected IDNo", code="NADA_GEIH_IDNO"
            )
        title = str(study.get("title") or "").strip()
        if not title:
            raise NadaIntakeValidationError(
                "GEIH fixture has no title", code="NADA_FIXTURE_METADATA"
            )
        catalog_url = _official_url(study.get("catalog_url") or "")
        related_url = _official_url(study.get("related_materials_url") or "")
        package_url = _official_url(study.get("package_page_url") or "")

        materials_raw = payload.get("related_materials")
        if not isinstance(materials_raw, list):
            raise NadaIntakeValidationError(
                "GEIH fixture related materials must be a list", code="NADA_FIXTURE_SHAPE"
            )
        materials = tuple(_related_material(record) for record in materials_raw)

        packages_raw = payload.get("monthly_packages")
        if not isinstance(packages_raw, list) or len(packages_raw) != 6:
            raise NadaIntakeValidationError(
                "GEIH fixture must contain exactly six monthly packages",
                code="NADA_GEIH_PACKAGE_COUNT",
            )
        packages = tuple(
            NadaPackageDescriptor.from_record(record, study_idno=idno, numeric_id=numeric_id)
            for record in packages_raw
            if isinstance(record, Mapping)
        )
        if len(packages) != 6:
            raise NadaIntakeValidationError(
                "GEIH fixture contains a malformed monthly package", code="NADA_FIXTURE_SHAPE"
            )
        periods = tuple(package.period for package in packages)
        if periods != ("2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"):
            raise NadaIntakeValidationError(
                "GEIH monthly packages must cover January through June 2026",
                code="NADA_GEIH_PERIODS",
            )
        metadata = study.get("metadata")
        if not isinstance(metadata, Mapping):
            raise NadaIntakeValidationError(
                "GEIH fixture metadata must be an object", code="NADA_FIXTURE_METADATA"
            )
        return cls(
            numeric_id=numeric_id,
            idno=idno,
            title=title,
            catalog_url=catalog_url,
            related_materials_url=related_url,
            package_page_url=package_url,
            metadata=dict(metadata),
            related_materials=materials,
            monthly_packages=packages,
            observed_at=str(payload.get("observed_at") or "").strip(),
        )


@dataclass(frozen=True, slots=True)
class NadaLocalIntakeDescriptor:
    """Hash-verified local bytes plus bounded source-fetch provenance.

    P01 has no local-file FetchRequest/SnapshotPlan variant: an ObjectRef is
    only valid after P03 chooses a bucket/key.  This P10 descriptor is thus
    intentionally consumed by ops later.  ``source_request`` is provenance,
    not permission to re-fetch the CAPTCHA-protected URL.
    """

    package: NadaPackageDescriptor
    local_path: Path
    size_bytes: int
    sha256: HashRef
    hash_verification: str
    execution_mode: str
    source_request: FetchRequest
    zip_valid: bool


def load_geih_2026_descriptor(payload: Mapping[str, Any]) -> NadaStudyDescriptor:
    """Build the checked-in current GEIH 2026 descriptor."""
    return NadaStudyDescriptor.from_fixture(payload)


def validate_local_package(
    package: NadaPackageDescriptor,
    local_path: str | Path,
    expected_sha256: str | None = None,
    *,
    max_package_bytes: int = _MAX_PACKAGE_BYTES,
) -> NadaLocalIntakeDescriptor:
    """Validate a manually downloaded ZIP in bounded chunks.

    No ZIP member is read or extracted.  The function computes a SHA-256 of
    the supplied bytes, rejects filename/size/hash/ZIP mismatches, and keeps
    the local path runtime-only.  A caller-provided digest is optional; when
    absent, the result explicitly says ``computed_only`` rather than
    pretending that an external digest was verified.
    """
    if max_package_bytes < 1:
        raise NadaIntakeValidationError(
            "maximum GEIH package size must be positive", code="NADA_LOCAL_SIZE_BOUND"
        )
    path = Path(local_path)
    if not path.is_file():
        raise NadaIntakeValidationError(
            "local GEIH package does not exist", code="NADA_LOCAL_NOT_FOUND"
        )
    if path.name != package.official_filename:
        raise NadaIntakeValidationError(
            "local GEIH package filename does not match the official descriptor",
            code="NADA_LOCAL_FILENAME_MISMATCH",
        )
    size = path.stat().st_size
    if size > max_package_bytes:
        raise NadaIntakeValidationError(
            "local GEIH package exceeds the bounded intake size", code="NADA_LOCAL_TOO_LARGE"
        )
    if package.expected_size_bytes is not None and size != package.expected_size_bytes:
        raise NadaIntakeValidationError(
            "local GEIH package size does not match the official descriptor",
            code="NADA_LOCAL_SIZE_MISMATCH",
        )
    expected = _optional_digest(expected_sha256)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    if expected is not None and actual != expected:
        raise NadaIntakeValidationError(
            "local GEIH package SHA-256 does not match the supplied digest",
            code="NADA_LOCAL_HASH_MISMATCH",
        )
    if not zipfile.is_zipfile(path):
        raise NadaIntakeValidationError(
            "local GEIH package is not a valid ZIP", code="NADA_LOCAL_NOT_ZIP"
        )

    asset_id = f"nada-geih-2026-package-{package.period}"
    source_request = FetchRequest(
        source_system_id=NADA_SOURCE_SYSTEM_ID,
        asset_id=asset_id,
        url=package.official_url,
        method="GET",
        headers={"Accept": "application/zip"},
        host_policy_id=NADA_HOST_POLICY_ID,
        expected_content_types=["application/zip"],
        max_response_bytes=max_package_bytes,
        idempotency_key=f"nada:{asset_id}:manual-local-intake",
    )
    return NadaLocalIntakeDescriptor(
        package=package,
        local_path=path,
        size_bytes=size,
        sha256=HashRef(hex_digest=actual),
        hash_verification="verified" if expected is not None else "computed_only",
        execution_mode="local_only",
        source_request=source_request,
        zip_valid=True,
    )


def plan_local_intake(
    package: NadaPackageDescriptor,
    local_path: str | Path,
    expected_sha256: str | None = None,
    *,
    max_package_bytes: int = _MAX_PACKAGE_BYTES,
) -> NadaLocalIntakeDescriptor:
    """Plan the ops handoff after validating a user-supplied local ZIP."""
    return validate_local_package(
        package,
        local_path,
        expected_sha256,
        max_package_bytes=max_package_bytes,
    )


def _official_url(value: object) -> str:
    url = str(value or "").strip()
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != _HTTPS_HOST or not parsed.path:
        raise NadaIntakeValidationError(
            "NADA URL is outside the approved official host", code="NADA_URL_POLICY"
        )
    return url


def _optional_digest(value: str | None) -> str | None:
    if value is None:
        return None
    digest = value.strip().lower()
    if _SHA256.fullmatch(digest) is None:
        raise NadaIntakeValidationError(
            "expected SHA-256 is malformed", code="NADA_LOCAL_HASH_FORMAT"
        )
    return digest


def _related_material(record: Mapping[str, Any]) -> NadaRelatedMaterial:
    required = ("resource_id", "title", "url", "filename", "extension")
    missing = [key for key in required if not str(record.get(key) or "").strip()]
    if missing:
        raise NadaIntakeValidationError(
            f"GEIH related material is missing {', '.join(missing)}",
            code="NADA_MATERIAL_DESCRIPTOR",
        )
    return NadaRelatedMaterial(
        resource_id=str(record["resource_id"]).strip(),
        title=str(record["title"]).strip(),
        official_url=_official_url(record["url"]),
        filename=str(record["filename"]).strip(),
        extension=str(record["extension"]).strip().lower(),
        media_type_hint=str(record.get("media_type_hint") or "application/octet-stream").strip(),
        size_display=(str(record["size_display"]).strip() if record.get("size_display") else None),
        author=(str(record["author"]).strip() if record.get("author") else None),
        date=(str(record["date"]).strip() if record.get("date") else None),
        language=(str(record["language"]).strip() if record.get("language") else None),
    )


__all__ = [
    "NadaIntakeValidationError",
    "NadaLocalIntakeDescriptor",
    "NadaPackageDescriptor",
    "NadaRelatedMaterial",
    "NadaStudyDescriptor",
    "load_geih_2026_descriptor",
    "plan_local_intake",
    "validate_local_package",
]

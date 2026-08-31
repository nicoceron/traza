"""Versioned report-template registry with closed schemas and pinned assets."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

from cpdi_contracts import HashRef, JsonValue, NotFound, PolicyRejected, canonical_json_hash
from cpdi_reports.models import LoadedReportTemplate, ReportParameterSpec, ReportTemplateDefinition

CSS_MARKER = "/*__CPDI_PINNED_STYLESHEET__*/"
COMPANY_REVIEW_SIGNAL_SECTION_KEY = "review-required-signals"
COMPANY_REVIEW_SIGNAL_STATUS = "review_required"
COMPANY_REVIEW_SIGNAL_MARKER = f'data-section="{COMPANY_REVIEW_SIGNAL_SECTION_KEY}"'
MAX_TEMPLATE_BYTES = 512_000
MAX_STYLESHEET_BYTES = 256_000


def _read_pinned(path: Path, expected_sha256: str, *, max_bytes: int, code: str) -> bytes:
    resolved = path.resolve(strict=True)
    if resolved.is_symlink() or not resolved.is_file():
        raise PolicyRejected("Pinned report asset is invalid.", code=code)
    data = resolved.read_bytes()
    if len(data) > max_bytes or hashlib.sha256(data).hexdigest() != expected_sha256:
        raise PolicyRejected("Pinned report asset failed integrity validation.", code=code)
    return data


def _validate_company_review_contract(template: str) -> None:
    if template.count(COMPANY_REVIEW_SIGNAL_MARKER) != 1 or (
        COMPANY_REVIEW_SIGNAL_STATUS not in template
    ):
        raise ValueError("REPORT_COMPANY_REVIEW_SIGNAL_CONTRACT_INVALID")


class ReportTemplateRegistry:
    def __init__(self, definitions: list[ReportTemplateDefinition]) -> None:
        self._templates: dict[tuple[str, int], LoadedReportTemplate] = {}
        for definition in definitions:
            key = (definition.template_code, definition.template_version)
            if key in self._templates:
                raise ValueError("REPORT_TEMPLATE_DUPLICATE")
            if definition.template_version < 1 or definition.input_schema_version != "1.0":
                raise ValueError("REPORT_TEMPLATE_VERSION_INVALID")
            parameter_names = [item.name for item in definition.parameters]
            if len(parameter_names) != len(set(parameter_names)):
                raise ValueError("REPORT_PARAMETER_DUPLICATE")
            query_keys = [item.section_key for item in definition.queries]
            claim_ids = [item.claim_id for item in definition.queries]
            if len(query_keys) != len(set(query_keys)) or len(claim_ids) != len(set(claim_ids)):
                raise ValueError("REPORT_QUERY_KEY_DUPLICATE")
            template = _read_pinned(
                definition.template_path,
                definition.template_sha256,
                max_bytes=MAX_TEMPLATE_BYTES,
                code="REPORT_TEMPLATE_INTEGRITY_FAILURE",
            ).decode("utf-8")
            stylesheet = _read_pinned(
                definition.stylesheet_path,
                definition.stylesheet_sha256,
                max_bytes=MAX_STYLESHEET_BYTES,
                code="REPORT_STYLESHEET_INTEGRITY_FAILURE",
            ).decode("utf-8")
            if template.count(CSS_MARKER) != 1:
                raise ValueError("REPORT_STYLESHEET_MARKER_INVALID")
            if definition.template_code == "company-counterparty-review":
                _validate_company_review_contract(template)
            source = template.replace(CSS_MARKER, stylesheet)
            composite_hash = canonical_json_hash(
                {
                    "template_code": definition.template_code,
                    "template_version": definition.template_version,
                    "input_schema_version": definition.input_schema_version,
                    "template_sha256": definition.template_sha256,
                    "stylesheet_sha256": definition.stylesheet_sha256,
                    "parameters": [asdict(item) for item in definition.parameters],
                    "queries": [asdict(item) for item in definition.queries],
                }
            )
            self._templates[key] = LoadedReportTemplate(
                definition=definition,
                source=source,
                composite_hash=composite_hash,
            )

    def get(self, template_code: str, template_version: int) -> LoadedReportTemplate:
        try:
            return self._templates[(template_code, template_version)]
        except KeyError:
            raise NotFound(
                "Report template was not found.", code="REPORT_TEMPLATE_NOT_FOUND"
            ) from None

    def validate_parameters(
        self, template: LoadedReportTemplate, parameters: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        specs = {item.name: item for item in template.definition.parameters}
        unknown = sorted(set(parameters) - set(specs))
        missing = sorted(
            name for name, spec in specs.items() if spec.required and name not in parameters
        )
        if unknown or missing:
            raise PolicyRejected(
                "Report parameters do not match the closed template schema.",
                code="REPORT_PARAMETER_SET_MISMATCH",
            )
        validated: dict[str, JsonValue] = {}
        for name, spec in specs.items():
            if name not in parameters:
                continue
            value = parameters[name]
            if not self._valid_value(spec, value):
                raise PolicyRejected(
                    "Report parameter has the wrong type or size.",
                    code="REPORT_PARAMETER_TYPE_MISMATCH",
                    field=name,
                )
            validated[name] = value
        return validated

    @staticmethod
    def _valid_value(spec: ReportParameterSpec, value: Any) -> bool:
        if spec.kind == "string":
            valid = isinstance(value, str)
        elif spec.kind == "integer":
            valid = isinstance(value, int) and not isinstance(value, bool)
        elif spec.kind == "number":
            valid = isinstance(value, (int, float)) and not isinstance(value, bool)
        elif spec.kind == "boolean":
            valid = isinstance(value, bool)
        elif spec.kind == "date":
            if not isinstance(value, str):
                return False
            try:
                date.fromisoformat(value)
            except ValueError:
                return False
            valid = True
        elif spec.kind == "string_list":
            valid = isinstance(value, list) and all(isinstance(item, str) for item in value)
        else:
            valid = False
        if not valid:
            return False
        size = len(value) if isinstance(value, (str, list)) else None
        return not (
            size is not None
            and (
                (spec.min_length is not None and size < spec.min_length)
                or (spec.max_length is not None and size > spec.max_length)
            )
        )

    @staticmethod
    def hash_ref(template: LoadedReportTemplate) -> HashRef:
        return HashRef(hex_digest=template.composite_hash)


__all__ = [
    "COMPANY_REVIEW_SIGNAL_MARKER",
    "COMPANY_REVIEW_SIGNAL_SECTION_KEY",
    "COMPANY_REVIEW_SIGNAL_STATUS",
    "CSS_MARKER",
    "ReportTemplateRegistry",
]

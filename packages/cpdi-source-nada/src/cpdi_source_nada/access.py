"""Conservative access classification for NADA studies and packages."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, Literal

type NadaAccessClass = Literal[
    "PUBLIC",
    "REGISTERED",
    "LICENSED",
    "CONTROLLED",
    "RESTRICTED",
    "REMOTE",
    "METADATA_ONLY",
]

_ACCESS_RANK: dict[NadaAccessClass, int] = {
    "PUBLIC": 0,
    "REMOTE": 1,
    "REGISTERED": 2,
    "LICENSED": 3,
    "CONTROLLED": 4,
    "RESTRICTED": 5,
    "METADATA_ONLY": 6,
}


@dataclass(frozen=True, slots=True)
class NadaAccessDecision:
    """Explicit result required before any NADA distribution request is planned."""

    access_class: NadaAccessClass
    source_codes: tuple[str, ...]
    allow_metadata: bool
    allow_package_inventory: bool
    allow_data_bytes: bool
    authorization_required: bool
    contradictory: bool
    rationale_codes: tuple[str, ...]


def _walk_strings(value: Any) -> list[str]:
    strings: list[str] = []
    if isinstance(value, str):
        strings.append(value)
    elif isinstance(value, Mapping):
        for child in value.values():
            strings.extend(_walk_strings(child))
    elif isinstance(value, list):
        for child in value:
            strings.extend(_walk_strings(child))
    return strings


class NadaAccessClassifier:
    """Choose the most restrictive explicit source signal; unknown never opens bytes."""

    _CODE_MAP: ClassVar[dict[str, NadaAccessClass]] = {
        "open": "PUBLIC",
        "direct": "PUBLIC",
        "public": "PUBLIC",
        "registered": "REGISTERED",
        "registration": "REGISTERED",
        "licensed": "LICENSED",
        "license": "LICENSED",
        "enclave": "CONTROLLED",
        "data_enclave": "CONTROLLED",
        "controlled": "CONTROLLED",
        "restricted": "RESTRICTED",
        "remote": "REMOTE",
        "data_na": "METADATA_ONLY",
        "metadata_only": "METADATA_ONLY",
        "other": "METADATA_ONLY",
        "unknown": "METADATA_ONLY",
    }

    @staticmethod
    def _metadata(asset_metadata: Mapping[str, Any]) -> Mapping[str, Any]:
        literal = asset_metadata.get("literal")
        metadata = literal if isinstance(literal, Mapping) else asset_metadata
        dataset = metadata.get("dataset")
        return dataset if isinstance(dataset, Mapping) else metadata

    def classify(self, asset_metadata: Mapping[str, Any]) -> NadaAccessDecision:
        metadata = self._metadata(asset_metadata)
        raw_codes: list[str] = []
        for key in ("data_access_type", "form_model", "access_policy", "access_class"):
            value = metadata.get(key)
            if isinstance(value, str) and value.strip():
                raw_codes.append(value.strip().lower())
        normalized = asset_metadata.get("normalized")
        if isinstance(normalized, Mapping):
            value = normalized.get("access_code")
            if isinstance(value, str) and value.strip():
                raw_codes.append(value.strip().lower())

        classes = [self._CODE_MAP.get(code, "METADATA_ONLY") for code in raw_codes]
        rationale: list[str] = []
        text = "\n".join(_walk_strings(metadata)).casefold()
        if metadata.get("is_embargoed") in {True, "1", "true"}:
            classes.append("RESTRICTED")
            rationale.append("NADA_EMBARGOED")
        explicit_text_signals = (
            ("access restricted", "RESTRICTED", "NADA_TEXT_RESTRICTED"),
            ("acceso restringido", "RESTRICTED", "NADA_TEXT_RESTRICTED"),
            ("only in data enclave", "CONTROLLED", "NADA_TEXT_ENCLAVE"),
            ("solo en sala de procesamiento", "CONTROLLED", "NADA_TEXT_ENCLAVE"),
            ("approval required", "LICENSED", "NADA_TEXT_APPROVAL_REQUIRED"),
            ("requiere aprobación", "LICENSED", "NADA_TEXT_APPROVAL_REQUIRED"),
            ("registration required", "REGISTERED", "NADA_TEXT_REGISTRATION_REQUIRED"),
            ("requiere registro", "REGISTERED", "NADA_TEXT_REGISTRATION_REQUIRED"),
            ("data not available", "METADATA_ONLY", "NADA_TEXT_DATA_UNAVAILABLE"),
            ("datos no disponibles", "METADATA_ONLY", "NADA_TEXT_DATA_UNAVAILABLE"),
        )
        for phrase, access_class, code in explicit_text_signals:
            if phrase in text:
                classes.append(access_class)
                rationale.append(code)
        if not classes:
            classes = ["METADATA_ONLY"]
            rationale.append("NADA_ACCESS_UNKNOWN")
        selected = max(classes, key=_ACCESS_RANK.__getitem__)
        contradictory = len(set(classes)) > 1
        if contradictory:
            rationale.append("NADA_ACCESS_CONTRADICTION")
        authorization_required = selected in {
            "REGISTERED",
            "LICENSED",
            "CONTROLLED",
            "RESTRICTED",
        }
        allow_data = selected == "PUBLIC"
        return NadaAccessDecision(
            access_class=selected,
            source_codes=tuple(dict.fromkeys(raw_codes)),
            allow_metadata=True,
            allow_package_inventory=True,
            allow_data_bytes=allow_data,
            authorization_required=authorization_required,
            contradictory=contradictory,
            rationale_codes=tuple(dict.fromkeys(rationale)),
        )


__all__ = ["NadaAccessClass", "NadaAccessClassifier", "NadaAccessDecision"]

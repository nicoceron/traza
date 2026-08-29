"""Validated source descriptors consumed without source-specific branching."""

from __future__ import annotations

import importlib
import re
from collections.abc import Iterable

from cpdi_contracts import ContractViolation, SourceOrchestrationDescriptor
from cpdi_source_arcgis import ARCGIS_ORCHESTRATION_DESCRIPTOR
from cpdi_source_nada import NADA_ORCHESTRATION_DESCRIPTOR
from cpdi_source_socrata import SOCRATA_ORCHESTRATION_DESCRIPTOR
from cpdi_source_web import OFFICIAL_SOURCE_DESCRIPTORS, WEB_ORCHESTRATION_DESCRIPTOR

_BASE_SOURCE_DESCRIPTORS = (
    SOCRATA_ORCHESTRATION_DESCRIPTOR,
    NADA_ORCHESTRATION_DESCRIPTOR,
    ARCGIS_ORCHESTRATION_DESCRIPTOR,
    WEB_ORCHESTRATION_DESCRIPTOR,
)

SOURCE_DESCRIPTORS = tuple(
    sorted(
        _BASE_SOURCE_DESCRIPTORS,
        key=lambda item: str(item.source_system_id),
    )
)
ALL_SOURCE_DESCRIPTORS = tuple(
    sorted(
        (*SOURCE_DESCRIPTORS, *OFFICIAL_SOURCE_DESCRIPTORS),
        key=lambda item: str(item.source_system_id),
    )
)

_ALLOWED_MODULES = {
    "P09": "cpdi_source_socrata",
    "P10": "cpdi_source_nada",
    "P11": "cpdi_source_arcgis",
    "P12": "cpdi_source_web",
}
_FACTORY_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def validate_descriptors(
    descriptors: Iterable[SourceOrchestrationDescriptor] = SOURCE_DESCRIPTORS,
) -> tuple[SourceOrchestrationDescriptor, ...]:
    values = tuple(descriptors)
    if len({str(item.source_system_id) for item in values}) != len(values):
        raise ContractViolation(
            "Source orchestration IDs must be unique.", code="SOURCE_DESCRIPTOR_DUPLICATE"
        )
    for item in values:
        expected_module = _ALLOWED_MODULES.get(item.package_id)
        if expected_module is None:
            raise ContractViolation(
                "Source descriptor package is not approved.",
                code="SOURCE_DESCRIPTOR_PACKAGE_FORBIDDEN",
            )
        for value in (
            item.discoverer_factory,
            item.planner_factory,
            item.interpreter_factory,
        ):
            module, separator, name = value.partition(":")
            if separator != ":" or module != expected_module or not _FACTORY_NAME.fullmatch(name):
                raise ContractViolation(
                    "Source descriptor factory is outside the approved package.",
                    code="SOURCE_DESCRIPTOR_FACTORY_FORBIDDEN",
                )
            exported = getattr(importlib.import_module(module), name, None)
            if not callable(exported):
                raise ContractViolation(
                    "Source descriptor factory is not exported.",
                    code="SOURCE_DESCRIPTOR_FACTORY_MISSING",
                )
    return values


def descriptor_for(source_system_id: str) -> SourceOrchestrationDescriptor:
    for descriptor in ALL_SOURCE_DESCRIPTORS:
        if str(descriptor.source_system_id) == source_system_id:
            return descriptor
    raise ContractViolation(
        "Source orchestration descriptor was not found.", code="SOURCE_DESCRIPTOR_NOT_FOUND"
    )


__all__ = [
    "ALL_SOURCE_DESCRIPTORS",
    "SOURCE_DESCRIPTORS",
    "descriptor_for",
    "validate_descriptors",
]

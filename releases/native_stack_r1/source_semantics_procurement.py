"""Compatibility imports for the installed Socrata procurement semantics adapter."""

from cpdi_contracts import canonical_json_hash as canonical_json_hash
from cpdi_source_socrata import (
    PROCUREMENT_CONTRACT_DOCUMENT as CONTRACT_DOCUMENT,
    PROCUREMENT_CONTRACTS_SOURCE as CONTRACTS_SOURCE,
    PROCUREMENT_MAX_KEY_GROUPS as MAX_KEY_GROUPS,
    PROCUREMENT_PROCESS_DOCUMENT as PROCESS_DOCUMENT,
    PROCUREMENT_PROCESSES_SOURCE as PROCESSES_SOURCE,
    PROCUREMENT_SCHEMA_PINS as SCHEMA_PINS,
    PROCUREMENT_VERSION as VERSION,
    export_procurement_contracts as export_procurement_contracts,
    export_procurement_mappings as export_procurement_mappings,
    procurement_canonical_json_bytes as canonical_json_bytes,
    procurement_schema_fingerprint as schema_fingerprint,
    validate_contract_count as validate_contract_count,
    validate_procurement_join as validate_procurement_join,
)

__all__ = [
    "CONTRACTS_SOURCE",
    "CONTRACT_DOCUMENT",
    "MAX_KEY_GROUPS",
    "PROCESSES_SOURCE",
    "PROCESS_DOCUMENT",
    "SCHEMA_PINS",
    "VERSION",
    "canonical_json_bytes",
    "canonical_json_hash",
    "export_procurement_contracts",
    "export_procurement_mappings",
    "schema_fingerprint",
    "validate_contract_count",
    "validate_procurement_join",
]

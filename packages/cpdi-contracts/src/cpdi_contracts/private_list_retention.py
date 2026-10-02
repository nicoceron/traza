"""Exact-plan removal of expired private-list entry content, with retained lineage."""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.private_lists import Digest, Identifier, ListId, ListModel

MAX_PURGE_ENTRIES = 20_000
MAX_PURGE_KEYS = 100_000
MAX_PURGE_USES = 100_000
MAX_PURGE_BYTES = 32 * 1024 * 1024
Count = Annotated[int, Field(ge=0)]
Blocker = Literal[
    "LIST_NOT_RETIRED",
    "RETENTION_NOT_DUE",
    "ACTIVE_CASE_HOLD",
    "INVENTORY_LIMIT",
    "ALREADY_PURGED",
]


class PrivateListPurgePlan(ListModel):
    schema_version: Literal["private-list-purge-plan/1"] = "private-list-purge-plan/1"
    tenant_id: Identifier
    list_id: ListId
    list_revision: Annotated[int, Field(ge=1)]
    list_sha256: Digest
    content_version: Count
    evaluated_on: date
    retain_until: date
    entry_revisions: Count
    match_keys: Count
    entry_payload_bytes: Count
    linked_cases: Count
    case_uses: Count
    active_holds: Count
    inventory_sha256: Digest | None
    eligible: bool
    blockers: Annotated[list[Blocker], Field(max_length=5)]
    prior_receipt_sha256: Digest | None = None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if self.eligible != (not self.blockers) or (
            self.eligible and self.inventory_sha256 is None
        ):
            raise ValueError("PRIVATE_LIST_PURGE_PLAN_INVALID")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("PRIVATE_LIST_PURGE_HASH_INVALID")
        return self


class PurgePrivateList(ListModel):
    expected_revision: Annotated[int, Field(ge=1)]
    confirm_list_id: ListId
    plan_sha256: Digest
    entry_content_only_acknowledged: Literal[True]


class PrivateListPurgeReceipt(ListModel):
    schema_version: Literal["private-list-purge-receipt/1"] = "private-list-purge-receipt/1"
    tenant_id: Identifier
    list_id: ListId
    list_revision: Annotated[int, Field(ge=1)]
    list_sha256: Digest
    plan_sha256: Digest
    inventory_sha256: Digest
    entry_payloads_removed: Count
    match_keys_removed: Count
    removed_at: AwareDatetime
    removed_by: Identifier
    scope: Literal["current_sqlite_entry_payloads_and_match_keys"] = (
        "current_sqlite_entry_payloads_and_match_keys"
    )
    secure_delete_enabled: Literal[True] = True
    wal_scrub_verified: Literal[False] = False
    backups_erased: Literal[False] = False
    exported_copies_recalled: Literal[False] = False
    governance_and_case_evidence_retained: Literal[True] = True
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("PRIVATE_LIST_PURGE_HASH_INVALID")
        return self

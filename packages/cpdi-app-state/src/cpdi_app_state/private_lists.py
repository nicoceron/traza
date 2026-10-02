"""Tenant-private customer lists: immutable revisions, versioned content and matching.

Administration (``private_list:manage``), reading content (``private_list:read``)
and use in case screening (``private_list:screen``) are separate privileges. Every
command is idempotent, audited without list content, and bound to an expected
revision or content version. Matching reads only the caller's tenant.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from functools import wraps
from typing import TYPE_CHECKING

from cpdi_app_state.sqlite import ensure_version, utc_deadline_key, utc_text
from cpdi_app_state.workflows import WorkflowRepository, _atomic as _work_atomic, _digest
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    NotFound,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.private_lists import (
    MAX_ACTIVE_ENTRIES,
    MAX_MATCH_CANDIDATES,
    MAX_PREVIEW_ROWS,
    AffectedCase,
    AffectedCasePage,
    ChangePrivateList,
    CreatePrivateList,
    EditEntry,
    EntryContent,
    EntryHistory,
    EntryPage,
    EntrySearch,
    ExportFile,
    ImportColumn,
    ImportCommit,
    ImportCounts,
    ImportOptions,
    ImportPreview,
    ImportReceipt,
    ImportRemoval,
    ImportRow,
    ListMetadata,
    MatchCandidate,
    MatchListRef,
    MatchSubject,
    PrivateListCommandResult,
    PrivateListEntry,
    PrivateListMatch,
    PrivateListPage,
    PrivateListRevision,
    PrivateListUse,
    PrivateListVersion,
    PrivateListVersionPage,
    RunPrivateLists,
    SkippedRow,
    entry_key,
    evidence_valid_until,
    export_csv,
    key_sha256,
    manifest_sha256,
    match_check_state,
    match_keys,
    nit_check_digit,
    normalize_entry,
    normalized_name,
    propose_mapping,
    read_import,
)
from cpdi_contracts.workflow_policy import pinned_policy
from cpdi_contracts.workflows import ReviewCheck, WorkDecision, WorkEvidence, WorkTask

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

_NOT_CHECKED = [
    "fuzzy_name_variants",
    "other_customer_lists",
    "public_or_licensed_sources",
    "identifiers_other_than_corporate_nit",
    "source_identity_confirmation",
]


def _atomic(command):
    @wraps(command)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT private_list_command")
        try:
            result = command(self, *args, **kwargs)
            db.execute("RELEASE private_list_command")
            return result
        except BaseException:
            db.execute("ROLLBACK TO private_list_command")
            db.execute("RELEASE private_list_command")
            raise

    return invoke


def _integrity(code="PRIVATE_LIST_INTEGRITY_INVALID"):
    return IntegrityFailure("Private list integrity validation failed.", code=code)


def _display(content: EntryContent | None) -> str | None:
    identifier = content.identifier if content else None
    return f"{identifier.value}-{identifier.check_digit}" if identifier else None


class PrivateListRepository:
    """All list reads and writes are scoped to the caller's active tenant."""

    def __init__(self, repository: ApplicationRepositories):
        self._r = repository

    # Scope ------------------------------------------------------------------------
    def _tenant(self, context) -> str:
        tenant = self._r._tenant_context(context)
        row = self._r._db.execute(
            "SELECT status FROM identity_tenant WHERE tenant_id=?", (tenant,)
        ).fetchone()
        if row is None or row[0] != "active":
            raise Forbidden("Workspace is inactive.", code="PRIVATE_LIST_TENANT_INACTIVE")
        if isinstance(context, MutationContext) and context != self._r._guard.context:
            raise Forbidden("Mutation context changed.", code="CONTEXT_MISMATCH")
        return tenant

    def _scope(self, context, action: str) -> str:
        tenant = self._tenant(context)
        self._r._require(action, "private_list", tenant, tenant)
        return tenant

    def _today(self):
        return self._r._guard.now().astimezone(UTC).date()

    # Verified reads ---------------------------------------------------------------
    def _revision(self, tenant, list_id, revision=None) -> PrivateListRevision:
        row = self._r._db.execute(
            "SELECT * FROM private_list_revision WHERE tenant_id=? AND list_id=? "
            "AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
            (tenant, list_id, revision, revision),
        ).fetchone()
        if row is None:
            raise NotFound("Private list not found.", code="PRIVATE_LIST_NOT_FOUND")
        try:
            value = PrivateListRevision.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.list_id,
                value.revision,
                value.status,
                value.content_version,
                value.metadata.retain_until.isoformat(),
                value.review_due_on.isoformat(),
                value.updated_by,
                value.sha256,
            ) != (
                row["tenant_id"],
                row["list_id"],
                row["revision"],
                row["status"],
                row["content_version"],
                row["retain_until"],
                row["review_due_on"],
                row["actor_id"],
                row["sha256"],
            ):
                raise ValueError("PRIVATE_LIST_ROW_BINDING")
            prior = self._r._db.execute(
                "SELECT sha256 FROM private_list_revision WHERE tenant_id=? AND list_id=? "
                "AND revision=?",
                (tenant, list_id, value.revision - 1),
            ).fetchone()
            if value.previous_sha256 != (prior[0] if prior else None) or (
                value.revision > 1 and prior is None
            ):
                raise ValueError("PRIVATE_LIST_CHAIN_BINDING")
        except ValueError:
            raise _integrity() from None
        return value

    def _version(self, tenant, list_id, version) -> PrivateListVersion:
        row = self._r._db.execute(
            "SELECT * FROM private_list_version WHERE tenant_id=? AND list_id=? AND version=?",
            (tenant, list_id, version),
        ).fetchone()
        if row is None:
            raise NotFound("List version not found.", code="PRIVATE_LIST_VERSION_NOT_FOUND")
        try:
            value = PrivateListVersion.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.list_id,
                value.version,
                value.list_revision,
                value.created_by,
                value.manifest_sha256,
                value.sha256,
            ) != (
                row["tenant_id"],
                row["list_id"],
                row["version"],
                row["list_revision"],
                row["actor_id"],
                row["manifest_sha256"],
                row["sha256"],
            ):
                raise ValueError("PRIVATE_LIST_VERSION_BINDING")
            prior = self._r._db.execute(
                "SELECT sha256 FROM private_list_version WHERE tenant_id=? AND list_id=? "
                "AND version=?",
                (tenant, list_id, version - 1),
            ).fetchone()
            recorded = self._revision(tenant, list_id, value.list_revision)
            if (
                value.previous_sha256 != (prior[0] if prior else None)
                or (version > 1 and prior is None)
                or recorded.content_version != version
                or recorded.manifest_sha256 != value.manifest_sha256
            ):
                raise ValueError("PRIVATE_LIST_VERSION_CHAIN")
        except ValueError:
            raise _integrity() from None
        return value

    def _entry(self, row) -> PrivateListEntry:
        if row["payload_json"] == '{"purged":true}':
            raise Forbidden("List entry content was removed.", code="PRIVATE_LIST_CONTENT_PURGED")
        try:
            value = PrivateListEntry.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.list_id,
                value.entry_id,
                value.revision,
                value.list_version,
                value.status,
                value.key_sha256,
                value.sha256,
            ) != (
                row["tenant_id"],
                row["list_id"],
                row["entry_id"],
                row["revision"],
                row["list_version"],
                row["status"],
                row["key_sha256"],
                row["sha256"],
            ):
                raise ValueError("PRIVATE_LIST_ENTRY_BINDING")
            prior = self._r._db.execute(
                "SELECT sha256 FROM private_list_entry_revision WHERE tenant_id=? AND list_id=? "
                "AND entry_id=? AND revision=?",
                (value.tenant_id, value.list_id, value.entry_id, value.revision - 1),
            ).fetchone()
            if value.previous_sha256 != (prior[0] if prior else None) or (
                value.revision > 1 and prior is None
            ):
                raise ValueError("PRIVATE_LIST_ENTRY_CHAIN")
        except ValueError:
            raise _integrity() from None
        return value

    _AT_VERSION = (
        "e.tenant_id=? AND e.list_id=? AND e.list_version<=? AND e.list_version=("
        "SELECT MAX(x.list_version) FROM private_list_entry_revision x WHERE "
        "x.tenant_id=e.tenant_id AND x.list_id=e.list_id AND x.entry_id=e.entry_id "
        "AND x.list_version<=?)"
    )

    def _entries(self, tenant, list_id, version, *, active_only=True) -> list[PrivateListEntry]:
        if version == 0:
            return []
        rows = self._r._db.execute(
            "SELECT e.* FROM private_list_entry_revision e WHERE "  # noqa: S608 - fixed SQL
            + self._AT_VERSION
            + (" AND e.status='active'" if active_only else "")
            + " ORDER BY e.entry_id",
            (tenant, list_id, version, version),
        ).fetchall()
        return [self._entry(row) for row in rows]

    def _latest_entry(self, tenant, list_id, entry_id, version) -> PrivateListEntry:
        row = self._r._db.execute(
            "SELECT * FROM private_list_entry_revision WHERE tenant_id=? AND list_id=? "
            "AND entry_id=? AND list_version<=? ORDER BY revision DESC LIMIT 1",
            (tenant, list_id, entry_id, version),
        ).fetchone()
        if row is None:
            raise NotFound("List entry not found.", code="PRIVATE_LIST_ENTRY_NOT_FOUND")
        return self._entry(row)

    def _owner_available(self, head):
        row = self._r._db.execute(
            "SELECT active FROM identity_principal WHERE tenant_id=? AND principal_id=?",
            (head.tenant_id, head.metadata.owner_id),
        ).fetchone()
        if row is None or not row["active"]:
            return False
        client = self._r._db.execute(
            "SELECT active,revoked_at,expires_at FROM identity_api_client "
            "WHERE tenant_id=? AND api_client_id=?",
            (head.tenant_id, head.metadata.owner_id),
        ).fetchone()
        return client is None or bool(
            client["active"]
            and not client["revoked_at"]
            and (
                not client["expires_at"]
                or utc_deadline_key(client["expires_at"]) > utc_deadline_key(self._r._guard.now())
            )
        )

    def _usable(self, head: PrivateListRevision) -> None:
        """Retirement and retention end content use; only retirement stays possible."""
        if head.status == "retired":
            raise Conflict("The list is retired.", code="PRIVATE_LIST_RETIRED")
        if head.metadata.retain_until < self._today():
            raise Conflict("The list retention period ended.", code="PRIVATE_LIST_EXPIRED")

    # Public reads -----------------------------------------------------------------
    def get(self, list_id, context, revision=None) -> PrivateListRevision:
        tenant = self._scope(context, "private_list:read")
        return self._revision(tenant, list_id, revision)

    def list(self, context, *, after="", limit=20) -> PrivateListPage:
        tenant = self._scope(context, "private_list:read")
        if not 1 <= limit <= 50:
            raise ContractViolation("List page limit invalid.", code="PRIVATE_LIST_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT list_id FROM private_list_revision WHERE tenant_id=? AND list_id>? "
            "GROUP BY list_id ORDER BY list_id LIMIT ?",
            (tenant, after, limit + 1),
        ).fetchall()
        return PrivateListPage(
            items=[self._revision(tenant, row[0]) for row in rows[:limit]],
            next_cursor=rows[limit - 1][0] if len(rows) > limit else None,
        )

    def history(self, list_id, context, *, before=None, limit=20) -> PrivateListPage:
        tenant = self._scope(context, "private_list:read")
        self._revision(tenant, list_id)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("List page limit invalid.", code="PRIVATE_LIST_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT revision FROM private_list_revision WHERE tenant_id=? AND list_id=? "
            "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
            (tenant, list_id, before, before, limit + 1),
        ).fetchall()
        return PrivateListPage(
            items=[self._revision(tenant, list_id, row[0]) for row in rows[:limit]],
            next_cursor=str(rows[limit - 1][0]) if len(rows) > limit else None,
        )

    def versions(self, list_id, context, *, before=None, limit=20) -> PrivateListVersionPage:
        tenant = self._scope(context, "private_list:read")
        self._revision(tenant, list_id)
        if not 1 <= limit <= 50 or (before is not None and before < 1):
            raise ContractViolation("List page limit invalid.", code="PRIVATE_LIST_PAGE_INVALID")
        rows = self._r._db.execute(
            "SELECT version FROM private_list_version WHERE tenant_id=? AND list_id=? "
            "AND (? IS NULL OR version<?) ORDER BY version DESC LIMIT ?",
            (tenant, list_id, before, before, limit + 1),
        ).fetchall()
        return PrivateListVersionPage(
            items=[self._version(tenant, list_id, row[0]) for row in rows[:limit]],
            next_cursor=str(rows[limit - 1][0]) if len(rows) > limit else None,
        )

    def _content_version(self, tenant, head, requested, context) -> int:
        """Current content needs read access; earlier versions are an audit function."""
        if self._r._db.execute(
            "SELECT 1 FROM private_list_purge WHERE tenant_id=? AND list_id=?",
            (tenant, head.list_id),
        ).fetchone():
            raise Forbidden("List entry content was removed.", code="PRIVATE_LIST_CONTENT_PURGED")
        if head.metadata.retain_until < self._today():
            raise Forbidden("Retention ended; content is withheld.", code="PRIVATE_LIST_EXPIRED")
        version = head.content_version if requested is None else requested
        if not 0 <= version <= head.content_version:
            raise NotFound("List version not found.", code="PRIVATE_LIST_VERSION_NOT_FOUND")
        if version != head.content_version:
            self._r._require("private_list:manage", "private_list", head.list_id, tenant)
        return version

    def search(self, list_id, body: EntrySearch, context) -> EntryPage:
        tenant = self._scope(context, "private_list:read")
        head = self._revision(tenant, list_id)
        version = self._content_version(tenant, head, body.version, context)
        if body.cursor and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}", body.cursor):
            raise ContractViolation("Cursor invalid.", code="CURSOR_INVALID")
        needle, digits = normalized_name(body.query), re.sub(r"[^0-9]", "", body.query)
        clauses, args = [], [tenant, list_id, version, version, body.cursor]
        if body.query.strip():
            # Name text and at least three identifier digits are separate filters.
            clauses.append(
                " AND EXISTS(SELECT 1 FROM private_list_match_key k WHERE "
                "k.tenant_id=e.tenant_id AND k.list_id=e.list_id AND k.entry_id=e.entry_id "
                "AND k.revision=e.revision AND ((k.kind='name' AND ?<>'' AND instr(k.value,?)>0) "
                "OR (k.kind='co_nit' AND length(?)>=3 AND instr(k.value,?)>0)))"
            )
            args += [needle, needle, digits, digits]
        rows = (
            self._r._db.execute(
                "SELECT e.* FROM private_list_entry_revision e WHERE "  # noqa: S608
                + self._AT_VERSION
                + " AND e.status='active' AND e.entry_id>?"
                + "".join(clauses)
                + " ORDER BY e.entry_id LIMIT ?",
                (*args, body.limit + 1),
            ).fetchall()
            if version
            else []
        )
        return EntryPage(
            list_id=list_id,
            version=version,
            items=[self._entry(row) for row in rows[: body.limit]],
            next_cursor=rows[body.limit - 1]["entry_id"] if len(rows) > body.limit else None,
        )

    def entry_history(self, list_id, entry_id, context) -> EntryHistory:
        """Content of earlier revisions is an audit function for list administrators."""
        tenant = self._scope(context, "private_list:manage")
        head = self._revision(tenant, list_id)
        self._content_version(tenant, head, None, context)
        rows = self._r._db.execute(
            "SELECT * FROM private_list_entry_revision WHERE tenant_id=? AND list_id=? "
            "AND entry_id=? ORDER BY revision DESC LIMIT 50",
            (tenant, list_id, entry_id),
        ).fetchall()
        if not rows:
            raise NotFound("List entry not found.", code="PRIVATE_LIST_ENTRY_NOT_FOUND")
        return EntryHistory(items=[self._entry(row) for row in rows])

    def operation(self, key, request_sha256, context) -> PrivateListCommandResult:
        tenant = self._scope(context, "private_list:manage")
        row = self._r._db.execute(
            "SELECT * FROM private_list_operation WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound(
                "List command not yet committed.", code="PRIVATE_LIST_OPERATION_NOT_FOUND"
            )
        if row["principal_id"] != context.principal_id or row["request_sha256"] != request_sha256:
            raise Conflict("List command differs.", code="PRIVATE_LIST_OPERATION_MISMATCH")
        return PrivateListCommandResult(
            list=self._revision(tenant, row["list_id"], row["list_revision"]),
            version=self._version(tenant, row["list_id"], row["version"])
            if row["version"]
            else None,
        )

    # Commands ---------------------------------------------------------------------
    def _replay(self, action, body, context):
        digest = _digest(action, body)
        try:
            return self.operation(context.idempotency_key, digest, context), digest
        except NotFound as error:
            if error.to_error_detail().code != "PRIVATE_LIST_OPERATION_NOT_FOUND":
                raise
            return None, digest

    def _metadata(self, tenant, metadata: ListMetadata) -> None:
        owner = self._r._db.execute(
            "SELECT active FROM identity_principal WHERE principal_id=? AND tenant_id=?",
            (metadata.owner_id, tenant),
        ).fetchone()
        if owner is None or not owner[0]:
            raise ContractViolation(
                "The owner must be an active workspace member.", code="PRIVATE_LIST_OWNER_INVALID"
            )
        today = self._today()
        if not today <= metadata.retain_until <= today.replace(year=today.year + 10):
            raise ContractViolation(
                "Retention must end between today and ten years from now.",
                code="PRIVATE_LIST_RETENTION_INVALID",
            )

    def _append_revision(
        self,
        tenant,
        list_id,
        prior: PrivateListRevision | None,
        context,
        *,
        change,
        reason,
        status="active",
        metadata=None,
        content_version=None,
        manifest=None,
        active=None,
        reviewed_at=None,
    ) -> PrivateListRevision:
        metadata = metadata or prior.metadata
        reviewed = reviewed_at or prior.reviewed_at
        raw = dict(
            schema_version="private-list/1",
            tenant_id=tenant,
            list_id=list_id,
            revision=prior.revision + 1 if prior else 1,
            status=status,
            metadata=metadata.model_dump(mode="json"),
            content_version=prior.content_version if content_version is None else content_version,
            manifest_sha256=manifest if content_version is not None else prior.manifest_sha256,
            active_entries=prior.active_entries if active is None else active,
            reviewed_at=utc_text(reviewed),
            review_due_on=(
                reviewed.astimezone(UTC).date() + timedelta(days=metadata.review_cadence_days)
            ).isoformat(),
            change=change,
            reason=reason,
            updated_by=context.principal_id,
            updated_at=utc_text(self._r._guard.now()),
            previous_sha256=prior.sha256 if prior else None,
        )
        value = PrivateListRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        self._r._write().execute(
            "INSERT INTO private_list_revision VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                tenant,
                list_id,
                value.revision,
                value.status,
                value.content_version,
                value.metadata.retain_until.isoformat(),
                value.review_due_on.isoformat(),
                context.principal_id,
                value.sha256,
                canonical_json_dumps(value),
            ),
        )
        return value

    def _finish(self, tenant, action, digest, head, version, event, metadata, context):
        self._r._db.execute(
            "INSERT INTO private_list_operation VALUES(?,?,?,?,?,?,?,?)",
            (
                tenant,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                digest,
                action,
                head.list_id,
                head.revision,
                version.version if version else None,
            ),
        )
        # Audit carries identifiers, hashes and counts only; never list content.
        self._r.append_audit(
            AuditEventInput(
                event_type="private_list." + event,
                action="private_list:manage",
                resource=ResourceRef(
                    resource_type="private_list", resource_id=head.list_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="tenant_private_list",
                metadata={
                    "revision": head.revision,
                    "sha256": head.sha256,
                    "content_version": head.content_version,
                    **metadata,
                },
            ),
            context,
        )
        return PrivateListCommandResult(list=head, version=version)

    @_atomic
    def create(self, body: CreatePrivateList, context) -> PrivateListCommandResult:
        tenant = self._scope(context, "private_list:manage")
        replay, digest = self._replay("create", body, context)
        if replay:
            return replay
        self._metadata(tenant, body.metadata)
        head = self._append_revision(
            tenant,
            self._r._guard.new_id("plist"),
            None,
            context,
            change="created",
            reason=body.reason,
            metadata=body.metadata,
            content_version=0,
            manifest=None,
            active=0,
            reviewed_at=self._r._guard.now(),
        )
        return self._finish(tenant, "create", digest, head, None, "created", {}, context)

    @_atomic
    def change(self, list_id, body: ChangePrivateList, context) -> PrivateListCommandResult:
        tenant = self._scope(context, "private_list:manage")
        replay, digest = self._replay(f"change:{list_id}", body, context)
        if replay:
            return replay
        prior = self._revision(tenant, list_id)
        if prior.revision != body.expected_revision:
            raise Conflict("List changed; reopen first.", code="PRIVATE_LIST_VERSION_CONFLICT")
        if prior.status == "retired":
            raise Conflict("The list is retired.", code="PRIVATE_LIST_RETIRED")
        if body.action != "retire" and prior.metadata.retain_until < self._today():
            raise Conflict("Retention ended; only retirement remains.", code="PRIVATE_LIST_EXPIRED")
        if body.action == "update":
            metadata = body.metadata
            if metadata.purpose_code != prior.metadata.purpose_code:
                raise ContractViolation(
                    "A list's purpose cannot change; create a list for another purpose.",
                    code="PRIVATE_LIST_PURPOSE_IMMUTABLE",
                )
            if metadata == prior.metadata:
                raise ContractViolation("Nothing changed.", code="PRIVATE_LIST_UNCHANGED")
            self._metadata(tenant, metadata)
            head = self._append_revision(
                tenant,
                list_id,
                prior,
                context,
                change="updated",
                reason=body.reason,
                metadata=metadata,
            )
        elif body.action == "confirm_review":
            head = self._append_revision(
                tenant,
                list_id,
                prior,
                context,
                change="reviewed",
                reason=body.reason,
                reviewed_at=self._r._guard.now(),
            )
        else:
            head = self._append_revision(
                tenant,
                list_id,
                prior,
                context,
                change="retired",
                reason=body.reason,
                status="retired",
            )
        return self._finish(tenant, "change", digest, head, None, head.change, {}, context)

    def _commit_content(
        self, tenant, prior: PrivateListRevision, changes, source, receipt, reason, context
    ):
        """One atomic content version: list head, version manifest, entries and keys."""
        version = prior.content_version + 1
        now = utc_text(self._r._guard.now())
        active = {
            e.entry_id: e for e in self._entries(tenant, prior.list_id, prior.content_version)
        }
        created, counts = [], {"added": 0, "updated": 0, "removed": 0}
        for entry_id, content, removal, previous in changes:
            status = "removed" if removal else "active"
            raw = dict(
                schema_version="private-list-entry/1",
                tenant_id=tenant,
                list_id=prior.list_id,
                entry_id=entry_id or self._r._guard.new_id("plentry"),
                revision=previous.revision + 1 if previous else 1,
                list_version=version,
                status=status,
                key_sha256=key_sha256(entry_key(content)) if content else previous.key_sha256,
                content=content.model_dump(mode="json") if content else None,
                removal_reason=removal,
                added_by=previous.added_by if previous else context.principal_id,
                updated_by=context.principal_id,
                updated_at=now,
                previous_sha256=previous.sha256 if previous else None,
            )
            entry = PrivateListEntry.model_validate({**raw, "sha256": canonical_json_hash(raw)})
            created.append(entry)
            if removal:
                active.pop(entry.entry_id, None)
                counts["removed"] += 1
            else:
                counts["updated" if entry.entry_id in active else "added"] += 1
                active[entry.entry_id] = entry
        keys = [e.key_sha256 for e in active.values()]
        if len(keys) != len(set(keys)):
            raise Conflict("Another entry has this identity.", code="PRIVATE_LIST_ENTRY_DUPLICATE")
        if len(active) > MAX_ACTIVE_ENTRIES:
            raise ContractViolation(
                "A list holds at most 5,000 active entries.", code="PRIVATE_LIST_ENTRY_LIMIT"
            )
        manifest = manifest_sha256(list(active.values()))
        head = self._append_revision(
            tenant,
            prior.list_id,
            prior,
            context,
            change="content",
            reason=reason,
            content_version=version,
            manifest=manifest,
            active=len(active),
            reviewed_at=self._r._guard.now(),
        )
        previous_version = (
            self._version(tenant, prior.list_id, version - 1) if version > 1 else None
        )
        raw = dict(
            schema_version="private-list-version/1",
            tenant_id=tenant,
            list_id=prior.list_id,
            version=version,
            list_revision=head.revision,
            source=source,
            active_entries=len(active),
            manifest_sha256=manifest,
            import_receipt=receipt.model_dump(mode="json") if receipt else None,
            reason=reason,
            created_by=context.principal_id,
            created_at=now,
            previous_sha256=previous_version.sha256 if previous_version else None,
            **counts,
        )
        value = PrivateListVersion.model_validate({**raw, "sha256": canonical_json_hash(raw)})
        db = self._r._db
        db.execute(
            "INSERT INTO private_list_version VALUES(?,?,?,?,?,?,?,?)",
            (
                tenant,
                prior.list_id,
                version,
                head.revision,
                context.principal_id,
                manifest,
                value.sha256,
                canonical_json_dumps(value),
            ),
        )
        for entry in created:
            db.execute(
                "INSERT INTO private_list_entry_revision VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    tenant,
                    prior.list_id,
                    entry.entry_id,
                    entry.revision,
                    version,
                    entry.status,
                    entry.key_sha256,
                    entry.sha256,
                    canonical_json_dumps(entry),
                ),
            )
            for kind, key in match_keys(entry.content) if entry.content else []:
                db.execute(
                    "INSERT INTO private_list_match_key VALUES(?,?,?,?,?,?)",
                    (tenant, prior.list_id, entry.entry_id, entry.revision, kind, key),
                )
        return head, value

    def _current(self, tenant, list_id, expected_version) -> PrivateListRevision:
        head = self._revision(tenant, list_id)
        self._usable(head)
        if head.content_version != expected_version:
            raise Conflict(
                "List content changed; reopen first.", code="PRIVATE_LIST_VERSION_CONFLICT"
            )
        return head

    def _by_key(self, tenant, list_id, version, key) -> PrivateListEntry | None:
        row = self._r._db.execute(
            "SELECT e.* FROM private_list_entry_revision e WHERE "  # noqa: S608 - fixed SQL
            + self._AT_VERSION
            + " AND e.key_sha256=? ORDER BY e.list_version DESC LIMIT 1",
            (tenant, list_id, version, version, key),
        ).fetchone()
        return self._entry(row) if row else None

    @_atomic
    def edit(self, list_id, body: EditEntry, context) -> PrivateListCommandResult:
        tenant = self._scope(context, "private_list:manage")
        replay, digest = self._replay(f"edit:{list_id}", body, context)
        if replay:
            return replay
        head = self._current(tenant, list_id, body.expected_version)
        version = head.content_version
        existing = (
            self._latest_entry(tenant, list_id, body.entry_id, version) if body.entry_id else None
        )
        if body.action == "remove":
            if existing.status != "active":
                raise Conflict("The entry is already removed.", code="PRIVATE_LIST_ENTRY_REMOVED")
            change = (existing.entry_id, None, body.reason, existing)
        else:
            content, errors, _notes = normalize_entry(body.entry.fields(), self._today())
            if errors:
                raise ContractViolation(
                    "The entry is invalid.",
                    code="PRIVATE_LIST_ENTRY_INVALID",
                    details={"errors": errors},
                )
            same_key = self._by_key(tenant, list_id, version, key_sha256(entry_key(content)))
            if existing is None and same_key is not None and same_key.status == "active":
                raise Conflict(
                    "An entry with this identity exists; edit it instead.",
                    code="PRIVATE_LIST_ENTRY_DUPLICATE",
                    details={"entry_id": same_key.entry_id},
                )
            existing = existing or same_key
            if existing is not None and existing.content == content:
                raise ContractViolation("Nothing changed.", code="PRIVATE_LIST_UNCHANGED")
            change = (existing.entry_id if existing else None, content, None, existing)
        new_head, value = self._commit_content(
            tenant, head, [change], "edit", None, body.reason, context
        )
        entry_id = change[0] or "new"
        return self._finish(
            tenant,
            "edit",
            digest,
            new_head,
            value,
            "content_versioned",
            {"version": value.version, "entry_action": body.action, "entry": entry_id},
            context,
        )

    def _plan(self, tenant, head: PrivateListRevision, body: ImportOptions):
        """Deterministic preview of exactly what a commit with this body would write."""
        headers, rows = read_import(body.csv_text, body.delimiter, body.has_header)
        mapping = list(body.mapping) if body.mapping is not None else propose_mapping(headers)
        if len(mapping) != len(headers) or any(
            mapping.count(field) > 1 for field in mapping if field not in {"alias", "ignore"}
        ):
            raise ContractViolation(
                "Map every column once, except aliases and ignored columns.",
                code="PRIVATE_LIST_MAPPING_INVALID",
            )
        today = self._today()
        current = self._entries(tenant, head.list_id, head.content_version)
        active = {e.key_sha256: e for e in current}
        results = []
        for ordinal, cells in rows:
            if len(cells) != len(headers):
                results.append([ordinal, None, ["ROW_COLUMN_COUNT"], []])
                continue
            fields: dict[str, list[str]] = {}
            for index, field in enumerate(mapping):
                if field != "ignore":
                    fields.setdefault(field, []).append(cells[index])
            content, errors, notes = normalize_entry(fields, today, body.default_category)
            results.append([ordinal, content, errors, notes])
        keys: dict[str, list[int]] = {}
        for index, (_ordinal, content, _errors, _notes) in enumerate(results):
            if content is not None:
                keys.setdefault(key_sha256(entry_key(content)), []).append(index)
        for indexes in keys.values():
            if len(indexes) > 1:  # Never silently merge two rows into one identity.
                for index in indexes:
                    results[index][1] = None
                    results[index][2] = sorted({*results[index][2], "ROW_DUPLICATE_KEY"})
        plan, rows_out, file_keys = [], [], set()
        for ordinal, content, errors, notes in results:
            action, target = "error", None
            if content is not None:
                key = key_sha256(entry_key(content))
                file_keys.add(key)
                target = active.get(key) or self._by_key(
                    tenant, head.list_id, head.content_version, key
                )
                action = (
                    "new"
                    if target is None or target.status == "removed"
                    else "unchanged"
                    if target.content == content
                    else "update"
                )
            plan.append((ordinal, action, target, content, errors))
            rows_out.append(
                ImportRow(
                    row=ordinal,
                    action=action,
                    entry_id=target.entry_id if target else None,
                    key_kind=entry_key(content)[0] if content else None,
                    identifier=_display(content),
                    primary_name=content.primary_name if content else None,
                    errors=errors,
                    notes=notes,
                )
            )
        removals = (
            sorted((e for k, e in active.items() if k not in file_keys), key=lambda e: e.entry_id)
            if body.mode == "replace"
            else []
        )
        counts = ImportCounts(
            new=sum(p[1] == "new" for p in plan),
            update=sum(p[1] == "update" for p in plan),
            unchanged=sum(p[1] == "unchanged" for p in plan),
            error=sum(p[1] == "error" for p in plan),
            remove=len(removals),
            notes=sum(bool(row.notes) for row in rows_out),
        )
        resulting = len(active) - len(removals) + counts.new
        blockers = [
            code
            for code, active_blocker in (
                ("MAPPING_CONFIRMATION_REQUIRED", body.mapping is None),
                ("PRIMARY_NAME_UNMAPPED", "primary_name" not in mapping),
                ("ERROR_ROWS_PRESENT", counts.error > 0),
                ("REPLACE_REQUIRES_VALID_FILE", body.mode == "replace" and counts.error > 0),
                ("ENTRY_LIMIT", resulting > MAX_ACTIVE_ENTRIES),
                ("NO_CHANGES", not (counts.new or counts.update or counts.remove)),
            )
            if active_blocker
        ]
        file_sha = canonical_json_hash(["private-list-file/1", body.csv_text])
        digest = canonical_json_hash(
            {
                "list_id": head.list_id,
                "base_version": head.content_version,
                "manifest_sha256": head.manifest_sha256,
                "file_sha256": file_sha,
                "delimiter": body.delimiter,
                "has_header": body.has_header,
                "mapping": mapping,
                "mapping_proposed": body.mapping is None,
                "mode": body.mode,
                "default_category": body.default_category,
                "plan": [
                    [o, a, t.entry_id if t else None, c.model_dump(mode="json") if c else None, e]
                    for o, a, t, c, e in plan
                ],
                "removals": [e.entry_id for e in removals],
            }
        )
        problem = [row for row in rows_out if row.errors or row.notes][:200]
        chosen = {row.row for row in problem}
        shown = sorted(
            problem
            + [row for row in rows_out if row.row not in chosen][: MAX_PREVIEW_ROWS - len(problem)],
            key=lambda row: row.row,
        )
        proposed = propose_mapping(headers)
        columns = [
            ImportColumn(
                index=index,
                header=header,
                proposed=proposed[index],
                samples=[
                    cells[index][:80] for _o, cells in rows if index < len(cells) and cells[index]
                ][:3],
            )
            for index, header in enumerate(headers)
        ]
        preview = ImportPreview(
            list_id=head.list_id,
            base_version=head.content_version,
            file_sha256=file_sha,
            file_bytes=len(body.csv_text.encode("utf-8")),
            rows_total=len(rows),
            delimiter=body.delimiter,
            has_header=body.has_header,
            columns=columns,
            mapping=mapping,
            mapping_proposed=body.mapping is None,
            mode=body.mode,
            default_category=body.default_category,
            counts=counts,
            rows=shown,
            rows_truncated=len(shown) < len(rows_out),
            removals=[
                ImportRemoval(
                    entry_id=e.entry_id,
                    identifier=_display(e.content),
                    primary_name=e.content.primary_name,
                )
                for e in removals[:200]
            ],
            removals_truncated=len(removals) > 200,
            resulting_active_entries=resulting,
            blockers=blockers,
            preview_sha256=digest,
        )
        return preview, plan, removals

    def preview_import(self, list_id, body: ImportOptions, context) -> ImportPreview:
        """Read-only: nothing is written and the file is never retained."""
        tenant = self._scope(context, "private_list:manage")
        head = self._current(tenant, list_id, body.expected_version)
        return self._plan(tenant, head, body)[0]

    @_atomic
    def commit_import(self, list_id, body: ImportCommit, context) -> PrivateListCommandResult:
        tenant = self._scope(context, "private_list:manage")
        replay, digest = self._replay(f"import:{list_id}", body, context)
        if replay:
            return replay
        head = self._current(tenant, list_id, body.expected_version)
        preview, plan, removals = self._plan(tenant, head, body)
        if preview.preview_sha256 != body.preview_sha256:
            raise Conflict(
                "The file, mapping or list changed after the preview.",
                code="PRIVATE_LIST_PREVIEW_CHANGED",
            )
        blockers = [
            code
            for code in preview.blockers
            if not (code == "ERROR_ROWS_PRESENT" and body.skip_invalid_rows)
        ]
        if blockers:
            raise ContractViolation(
                "The import cannot be committed.",
                code="PRIVATE_LIST_IMPORT_BLOCKED",
                details={"blockers": blockers},
            )
        changes = [
            (target.entry_id if target else None, content, None, target)
            for _ordinal, action, target, content, _errors in plan
            if action in {"new", "update"}
        ] + [
            (entry.entry_id, None, "Retirada por importación de reemplazo.", entry)
            for entry in removals
        ]
        skipped = [
            SkippedRow(row=ordinal, codes=errors)
            for ordinal, action, _t, _c, errors in plan
            if action == "error"
        ]
        receipt = ImportReceipt(
            file_sha256=preview.file_sha256,
            file_bytes=preview.file_bytes,
            rows_total=preview.rows_total,
            delimiter=body.delimiter,
            has_header=body.has_header,
            mapping=body.mapping,
            mode=body.mode,
            skipped=skipped[:200],
            skipped_total=len(skipped),
            preview_sha256=preview.preview_sha256,
        )
        new_head, value = self._commit_content(
            tenant, head, changes, "import", receipt, body.reason, context
        )
        return self._finish(
            tenant,
            "import",
            digest,
            new_head,
            value,
            "content_versioned",
            {
                "version": value.version,
                "file_sha256": preview.file_sha256,
                "added": value.added,
                "updated": value.updated,
                "removed": value.removed,
                "skipped": len(skipped),
            },
            context,
        )

    def export(self, list_id, version, context) -> ExportFile:
        """Audited download of one exact version; every cell is formula-neutralized."""
        tenant = self._scope(context, "private_list:manage")
        head = self._revision(tenant, list_id)
        version = self._content_version(tenant, head, version, context)
        if version == 0:
            raise NotFound("The list has no content version.", code="PRIVATE_LIST_EMPTY_VERSION")
        record = self._version(tenant, list_id, version)
        entries = self._entries(tenant, list_id, version)
        if manifest_sha256(entries) != record.manifest_sha256:
            raise _integrity("PRIVATE_LIST_MANIFEST_MISMATCH")
        text, neutralized = export_csv(entries)
        self._r.append_audit(
            AuditEventInput(
                event_type="private_list.exported",
                action="private_list:manage",
                resource=ResourceRef(
                    resource_type="private_list", resource_id=list_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="tenant_private_list_export",
                metadata={
                    "version": version,
                    "manifest_sha256": record.manifest_sha256,
                    "rows": len(entries),
                    "neutralized_cells": neutralized,
                    "export_sha256": canonical_json_hash(["private-list-export/1", text]),
                },
            ),
            context,
        )
        return ExportFile(
            list_id=list_id,
            version=version,
            manifest_sha256=record.manifest_sha256,
            filename=f"lista-privada-{re.sub(r'[^a-z0-9-]', '-', list_id.lower())}-v{version}.csv",
            rows=len(entries),
            neutralized_cells=neutralized,
            csv=text,
        )

    # Policies ---------------------------------------------------------------------
    def assert_policy_lists(self, tenant, content) -> None:
        """A policy may select only an active, retained list of its own tenant."""
        for check in content.checks:
            if check.collection != "private_list":
                continue
            try:
                head = self._revision(tenant, check.source_id)
            except NotFound:
                head = None
            if (
                head is None
                or head.status != "active"
                or head.metadata.retain_until < self._today()
            ):
                raise ContractViolation(
                    "Select an active private list of this workspace.",
                    code="POLICY_PRIVATE_LIST_UNAVAILABLE",
                    details={"check_id": check.check_id},
                )

    # Matching ---------------------------------------------------------------------
    def match(self, tenant, list_id, subject: MatchSubject, nit_base, now) -> PrivateListMatch:
        """Exact NIT and normalized names/aliases within one exact version."""
        head = self._revision(tenant, list_id)
        today = now.astimezone(UTC).date()
        reason = (
            "PRIVATE_LIST_RETIRED"
            if head.status == "retired"
            else "PRIVATE_LIST_EXPIRED"
            if head.metadata.retain_until < today
            else "PRIVATE_LIST_OWNER_UNAVAILABLE"
            if not self._owner_available(head)
            else "PRIVATE_LIST_EMPTY_VERSION"
            if head.content_version == 0
            else None
        )
        needle = normalized_name(subject.name)
        candidates, expired = [], 0
        if reason is None:
            rows = self._r._db.execute(
                "SELECT DISTINCT e.* FROM private_list_entry_revision e "  # noqa: S608
                "JOIN private_list_match_key k ON k.tenant_id=e.tenant_id AND "
                "k.list_id=e.list_id AND k.entry_id=e.entry_id AND k.revision=e.revision WHERE "
                + self._AT_VERSION
                + " AND e.status='active' AND ((k.kind='co_nit' AND k.value=?) OR "
                "(k.kind='name' AND k.value=?)) ORDER BY e.entry_id",
                (tenant, list_id, head.content_version, head.content_version, nit_base, needle),
            ).fetchall()
            for entry in (self._entry(row) for row in rows):
                content = entry.content
                if content.valid_until and content.valid_until < today:
                    expired += 1
                    continue
                exact = bool(content.identifier and content.identifier.value == nit_base)
                primary = normalized_name(content.primary_name) == needle
                candidates.append(
                    MatchCandidate(
                        entry_id=entry.entry_id,
                        entry_revision=entry.revision,
                        entry_sha256=entry.sha256,
                        method="exact_identifier"
                        if exact
                        else "normalized_name"
                        if primary
                        else "normalized_alias",
                        matched_value=content.identifier.masked
                        if exact
                        else content.primary_name
                        if primary
                        else next(a for a in content.aliases if normalized_name(a) == needle),
                        primary_name=content.primary_name,
                        category=content.category,
                        identifier_masked=content.identifier.masked if content.identifier else None,
                        identifier_conflict=bool(content.identifier and not exact),
                        valid_until=content.valid_until,
                    )
                )
        candidates.sort(key=lambda c: (c.method != "exact_identifier", c.entry_id))
        shown = candidates[:MAX_MATCH_CANDIDATES]
        status = (
            "unavailable"
            if reason
            else "exact_identifier_match"
            if any(c.method == "exact_identifier" for c in shown)
            else "name_candidates_require_review"
            if shown
            else "no_match_in_version"
        )
        return PrivateListMatch(
            subject=subject,
            list=MatchListRef(
                list_id=list_id,
                name=head.metadata.name,
                purpose_code=head.metadata.purpose_code,
                list_revision=head.revision,
                version=head.content_version,
                manifest_sha256=head.manifest_sha256,
                active_entries=head.active_entries,
                expired_entries_excluded=expired,
                review_due_on=head.review_due_on,
                review_overdue=today > head.review_due_on,
                retain_until=head.metadata.retain_until,
            ),
            status=status,
            reason=reason,
            candidates=shown,
            truncated=len(candidates) > MAX_MATCH_CANDIDATES,
            not_checked=_NOT_CHECKED,
            checked_at=now,
            valid_until=None if reason else evidence_valid_until(head.metadata.retain_until, shown),
        )

    # Case uses --------------------------------------------------------------------
    @staticmethod
    def _linked(content, evidence):
        observed = {item.evidence_id: item for item in evidence}
        for check in content.checks:
            for key in check.evidence_ids:
                item = observed.get(key)
                if item is not None and item.kind == "private_list":
                    yield check, item

    def project_case_uses(self, work) -> None:
        """Called only by the workflow append in the same transaction as the revision."""
        for check, item in self._linked(work.content, work.evidence):
            self._r._write().execute(
                "INSERT INTO private_list_case_use VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    work.tenant_id,
                    work.case_id,
                    work.revision,
                    check.check_id,
                    item.payload["list"]["list_id"],
                    item.payload["list"]["version"],
                    int(check.required),
                    item.evidence_id,
                    item.sha256,
                    item.payload.get("valid_until"),
                ),
            )

    def use_states(self, tenant, content, evidence, now=None) -> list[PrivateListUse]:
        """Read-time state of retained matches against each list's current head."""
        now = now or self._r._guard.now()
        today, heads, result = now.astimezone(UTC).date(), {}, []
        for check, item in self._linked(content, evidence):
            list_id, used = item.payload["list"]["list_id"], item.payload["list"]["version"]
            head = heads.get(list_id) or heads.setdefault(list_id, self._revision(tenant, list_id))
            valid_until = item.payload.get("valid_until")
            state = (
                "list_retired"
                if head.status == "retired"
                else "list_expired"
                if head.metadata.retain_until < today
                else "owner_unavailable"
                if not self._owner_available(head)
                else "superseded"
                if used != head.content_version
                else "review_overdue"
                if today > head.review_due_on
                else "entry_expired"
                if valid_until and datetime.fromisoformat(valid_until) <= now
                else "current"
            )
            result.append(
                PrivateListUse(
                    check_id=check.check_id,
                    list_id=list_id,
                    required=check.required,
                    used_version=used,
                    current_version=head.content_version,
                    state=state,
                )
            )
        return result

    def approval_gaps(self, tenant, content, evidence) -> list[str]:
        return sorted(
            {
                "PRIVATE_LIST_RECHECK_REQUIRED:" + use.check_id
                for use in self.use_states(tenant, content, evidence)
                if use.required and use.state != "current"
            }
        )

    def affected(self, list_id, context, *, cursor=None, limit=20) -> AffectedCasePage:
        """Latest visible case revisions whose retained match no longer holds."""
        tenant = self._scope(context, "private_list:read")
        self._r._require("case:read", "case_collection", tenant, tenant)
        head = self._revision(tenant, list_id)
        if not 1 <= limit <= 50:
            raise ContractViolation("List page limit invalid.", code="PRIVATE_LIST_PAGE_INVALID")
        after = cursor.split("|", 1) if cursor else ["", ""]
        if len(after) != 2:
            raise ContractViolation("Cursor invalid.", code="CURSOR_INVALID")
        now = self._r._guard.now()
        today = now.astimezone(UTC).date()
        whole = (
            head.status == "retired"
            or head.metadata.retain_until < today
            or today > head.review_due_on
            or not self._owner_available(head)
        )
        rows = self._r._db.execute(
            "SELECT u.*, c.title FROM private_list_case_use u JOIN cases_case c "
            "ON c.tenant_id=u.tenant_id AND c.case_id=u.case_id "
            "WHERE u.tenant_id=? AND u.list_id=? AND u.case_revision=(SELECT MAX(w.revision) "
            "FROM work_revision w WHERE w.tenant_id=u.tenant_id AND w.case_id=u.case_id) "
            "AND NOT EXISTS(SELECT 1 FROM cases_active_quarantine q WHERE q.tenant_id=u.tenant_id "
            "AND q.case_id=u.case_id) AND NOT EXISTS(SELECT 1 FROM lifecycle_case l WHERE "
            "l.tenant_id=u.tenant_id AND l.case_id=u.case_id AND (l.access='restricted' OR "
            "cpdi_utc_deadline(l.retain_until)<=cpdi_utc_deadline(?))) "
            "AND (?=1 OR u.list_version<>? OR (u.valid_until IS NOT NULL AND "
            "cpdi_utc_deadline(u.valid_until)<=cpdi_utc_deadline(?))) "
            "AND (u.case_id>? OR (u.case_id=? AND u.check_id>?)) "
            "ORDER BY u.case_id, u.check_id LIMIT ?",
            (
                tenant,
                list_id,
                utc_text(now),
                int(whole),
                head.content_version,
                utc_text(now),
                after[0],
                after[0],
                after[1],
                limit + 1,
            ),
        ).fetchall()
        items = []
        for row in rows[:limit]:
            state = (
                "list_retired"
                if head.status == "retired"
                else "list_expired"
                if head.metadata.retain_until < today
                else "owner_unavailable"
                if not self._owner_available(head)
                else "superseded"
                if row["list_version"] != head.content_version
                else "review_overdue"
                if today > head.review_due_on
                else "entry_expired"
            )
            items.append(
                AffectedCase(
                    case_id=row["case_id"],
                    case_revision=row["case_revision"],
                    title=row["title"],
                    check_id=row["check_id"],
                    required=bool(row["required"]),
                    used_version=row["list_version"],
                    state=state,
                )
            )
        tail = rows[limit - 1] if len(rows) > limit else None
        return AffectedCasePage(
            list_id=list_id,
            current_version=head.content_version,
            items=items,
            next_cursor=f"{tail['case_id']}|{tail['check_id']}" if tail else None,
        )


class WorkflowPrivateListRepository(WorkflowRepository):
    """Runs the policy-selected private lists against the case's selected subject."""

    @_work_atomic
    def capture_private_lists(self, case_id, body: RunPrivateLists, subject: dict, context):
        self._scope(context, "case:write")
        lists = PrivateListRepository(self._r)
        lists._scope(context, "private_list:screen")
        request_hash = _digest(f"private-lists:{case_id}", body)
        replay = self.operation(context.idempotency_key, request_hash, context)
        if replay is not None:
            return replay
        prior = self.get(case_id, context)
        ensure_version(prior.revision, body.expected_revision, "Workflow")
        content, evidence, reopened = self.compose_private_lists(prior, subject, context)
        return self._append(
            case_id,
            prior.kind,
            prior.title,
            content,
            evidence,
            request_hash,
            context,
            prior,
            reopened,
        )

    def compose_private_lists(self, prior, subject, context, *, content=None, evidence=None):
        """Match current lists in the caller's transaction without writing a revision."""
        self._scope(context, "case:write")
        lists = PrivateListRepository(self._r)
        tenant = lists._scope(context, "private_list:screen")
        policy = pinned_policy(prior.evidence)
        rules = [
            rule
            for rule in (policy.content.checks if policy else [])
            if rule.collection == "private_list" and rule.requirement != "not_applicable"
        ]
        if prior.kind != "relationship" or not rules:
            raise ContractViolation(
                "The case policy selects no private list.", code="WORK_POLICY_NO_PRIVATE_LISTS"
            )
        directory = [item for item in prior.evidence if item.kind == "directory"]
        nit = subject.get("nit_base", "")
        try:
            digit = nit_check_digit(nit)
        except ValueError:
            digit = None
        # The producer's transient identifier must be the retained selected observation.
        # A source that declares no digit keeps that disposition; a declared one must agree.
        declared = directory[0].payload.get("check_digit") if len(directory) == 1 else None
        if (
            len(directory) != 1
            or digit is None
            or subject.get("candidate_id") != directory[0].source_identity
            or subject.get("name") != directory[0].payload.get("name")
            or directory[0].payload.get("identifier_masked") != "******" + nit[-3:]
            or (
                declared != digit
                if declared is not None
                else directory[0].payload.get("check_digit_status") != "not_declared_by_source"
            )
        ):
            raise ContractViolation(
                "Refresh the selected directory observation before checking lists.",
                code="PRIVATE_LIST_SUBJECT_MISMATCH",
            )
        subject_ref = MatchSubject(
            subject_id=directory[0].source_identity,
            name=directory[0].payload["name"],
            identifier_masked="******" + nit[-3:],
            check_digit=declared,
            check_digit_status="source_declared_checksum_valid"
            if declared
            else "not_declared_by_source",
        )
        now = self._r._guard.now()
        previous = {item.evidence_id: item for item in prior.evidence}
        content = (content or prior.content).model_copy(deep=True)
        changed = reopened = False
        observed = []

        def fingerprint(item):
            payload = item.payload
            return [
                item.source_revision,
                payload["status"],
                sorted(c["entry_sha256"] for c in payload["candidates"]),
                payload["list"]["review_overdue"],
            ]

        for rule in rules:
            match = lists.match(tenant, rule.source_id, subject_ref, nit, now)
            execution, outcome, complete = match_check_state(match)
            payload = match.model_dump(mode="json")
            identity = f"{subject_ref.subject_id}:{rule.source_id}"
            item = WorkEvidence(
                evidence_id="we-" + canonical_json_hash(["private_list", identity]),
                kind="private_list",
                source_identity=identity,
                source_revision=(
                    f"unavailable:{match.reason}"
                    if match.status == "unavailable"
                    else f"v{match.list.version}:{match.list.manifest_sha256}"
                ),
                observed_at=now,
                complete=complete,
                payload=payload,
                sha256=canonical_json_hash(payload),
            )
            observed.append(item)
            old = previous.get(item.evidence_id)
            meaningful = old is None or fingerprint(old) != fingerprint(item)
            changed |= meaningful
            reopened |= meaningful and old is not None
            position = next(
                (i for i, c in enumerate(content.checks) if c.check_id == rule.check_id), None
            )
            old_check = content.checks[position] if position is not None else None
            check = ReviewCheck(
                check_id=rule.check_id,
                label=rule.label,
                required=rule.requirement == "required",
                execution=execution,
                outcome=outcome,
                provenance="customer_record",
                processing="deterministic_calculation",
                evidence_ids=[item.evidence_id],
                rationale=rule.rationale,
            )
            # A disposition is version-scoped: it survives only an unchanged result.
            if old_check and not meaningful and old_check.evidence_ids == [item.evidence_id]:
                check = old_check
            if position is None:
                content.checks.append(check)
            else:
                content.checks[position] = check
            if meaningful and old is not None:
                task_id = (
                    "private-list-"
                    + canonical_json_hash(
                        [item.evidence_id, old.source_revision, item.source_revision, match.status]
                    )[:32]
                )
                if not any(task.task_id == task_id for task in content.tasks):
                    content.tasks.append(
                        WorkTask(
                            task_id=task_id,
                            title=f"Revisar cambio en la lista privada {match.list.name}"[:1000],
                            owner=content.owner,
                            evidence_ids=[item.evidence_id],
                        )
                    )
        if changed:
            content.decision = WorkDecision()
        incoming = {item.evidence_id for item in observed}
        evidence = [
            item for item in (evidence or prior.evidence) if item.evidence_id not in incoming
        ] + observed
        return content, evidence, "PRIVATE_LIST_EVIDENCE_CHANGED" if reopened else None

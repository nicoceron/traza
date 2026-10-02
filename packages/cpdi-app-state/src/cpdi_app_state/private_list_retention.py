"""Hold-aware removal of current private-list entry payloads and lookup keys.

The retained list/version/case hashes remain historical evidence. This does not
erase governance metadata, retained case snapshots, WAL history or backup copies.
"""

import hashlib

from cpdi_app_state.private_lists import PrivateListRepository, _atomic, _integrity
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    NotFound,
    ResourceRef,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.private_list_retention import (
    MAX_PURGE_BYTES,
    MAX_PURGE_ENTRIES,
    MAX_PURGE_KEYS,
    MAX_PURGE_USES,
    PrivateListPurgePlan,
    PrivateListPurgeReceipt,
    PurgePrivateList,
)

TOMBSTONE = '{"purged":true}'


def _hashed(model, **body):
    value = model.model_construct(**body, sha256="0" * 64)
    value.sha256 = canonical_json_hash(value.model_dump(mode="json", exclude={"sha256"}))
    return model.model_validate(value.model_dump())


class PrivateListRetentionRepository(PrivateListRepository):
    """Shares the existing list owner's scope, verified revisions and write lock."""

    def _retained_receipt(self, tenant, list_id):
        row = self._r._db.execute(
            "SELECT * FROM private_list_purge WHERE tenant_id=? AND list_id=?",
            (tenant, list_id),
        ).fetchone()
        if row is None:
            return None
        try:
            value = PrivateListPurgeReceipt.model_validate_json(row["payload_json"])
            if (
                value.tenant_id,
                value.list_id,
                value.list_revision,
                value.removed_by,
                value.sha256,
            ) != (
                row["tenant_id"],
                row["list_id"],
                row["list_revision"],
                row["principal_id"],
                row["sha256"],
            ):
                raise ValueError("PRIVATE_LIST_PURGE_BINDING")
            head = self._revision(tenant, list_id, value.list_revision)
            if head.sha256 != value.list_sha256:
                raise ValueError("PRIVATE_LIST_PURGE_HEAD")
        except ValueError:
            raise _integrity("PRIVATE_LIST_PURGE_INTEGRITY_INVALID") from None
        return value

    def receipt(self, list_id, context):
        tenant = self._scope(context, "private_list:manage")
        self._revision(tenant, list_id)
        value = self._retained_receipt(tenant, list_id)
        if value is None:
            raise NotFound("List removal has not committed.", code="PRIVATE_LIST_PURGE_NOT_FOUND")
        return value

    def operation(self, key, request_sha256, context):
        tenant = self._scope(context, "private_list:manage")
        row = self._r._db.execute(
            "SELECT list_id,principal_id,request_sha256 FROM private_list_purge "
            "WHERE tenant_id=? AND key_hash=?",
            (tenant, canonical_json_hash(key)),
        ).fetchone()
        if row is None:
            raise NotFound("List removal has not committed.", code="PRIVATE_LIST_PURGE_NOT_FOUND")
        if row["principal_id"] != context.principal_id or row["request_sha256"] != request_sha256:
            raise Conflict("Removal command differs.", code="PRIVATE_LIST_PURGE_KEY_CONFLICT")
        return self._retained_receipt(tenant, row["list_id"])

    def plan(self, list_id, context):
        tenant = self._scope(context, "private_list:manage")
        head = self._revision(tenant, list_id)
        prior = self._retained_receipt(tenant, list_id)
        db, args = self._r._db, (tenant, list_id)
        entries, payload_bytes = db.execute(
            "SELECT count(*),coalesce(sum(length(cast(payload_json AS BLOB))),0) "
            "FROM private_list_entry_revision WHERE tenant_id=? AND list_id=?",
            args,
        ).fetchone()
        keys = db.execute(
            "SELECT count(*) FROM private_list_match_key WHERE tenant_id=? AND list_id=?", args
        ).fetchone()[0]
        uses, cases = db.execute(
            "SELECT count(*),count(DISTINCT case_id) FROM private_list_case_use "
            "WHERE tenant_id=? AND list_id=?",
            args,
        ).fetchone()
        holds = db.execute(
            "SELECT count(*) FROM lifecycle_hold h WHERE h.tenant_id=? "
            "AND h.released_at IS NULL AND EXISTS(SELECT 1 FROM private_list_case_use u "
            "WHERE u.tenant_id=h.tenant_id AND u.case_id=h.case_id AND u.list_id=?)",
            args,
        ).fetchone()[0]
        blockers = []
        if head.status != "retired":
            blockers.append("LIST_NOT_RETIRED")
        if head.metadata.retain_until >= self._today():
            blockers.append("RETENTION_NOT_DUE")
        if holds:
            blockers.append("ACTIVE_CASE_HOLD")
        bounded = (
            entries <= MAX_PURGE_ENTRIES
            and keys <= MAX_PURGE_KEYS
            and uses <= MAX_PURGE_USES
            and payload_bytes <= MAX_PURGE_BYTES
        )
        if not bounded:
            blockers.append("INVENTORY_LIMIT")
        if prior:
            blockers.append("ALREADY_PURGED")
        inventory = hashlib.sha256()
        if bounded:
            for table, order in (
                ("private_list_entry_revision", "entry_id,revision"),
                ("private_list_match_key", "entry_id,revision,kind,value"),
                ("private_list_case_use", "case_id,case_revision,check_id,evidence_id"),
            ):
                # Identifiers and ordering are fixed by this owner. Stream one row
                # at a time; plaintext is hashed, never returned or copied to audit.
                rows = db.execute(
                    f"SELECT * FROM {table} WHERE tenant_id=? AND list_id=? ORDER BY {order}",  # noqa: S608
                    args,
                )
                for row in rows:
                    inventory.update(canonical_json_dumps([table, list(row)]).encode("utf-8"))
                    inventory.update(b"\n")
        return _hashed(
            PrivateListPurgePlan,
            tenant_id=tenant,
            list_id=list_id,
            list_revision=head.revision,
            list_sha256=head.sha256,
            content_version=head.content_version,
            evaluated_on=self._today(),
            retain_until=head.metadata.retain_until,
            entry_revisions=entries,
            match_keys=keys,
            entry_payload_bytes=payload_bytes,
            case_uses=uses,
            linked_cases=cases,
            active_holds=holds,
            inventory_sha256=inventory.hexdigest() if bounded else None,
            eligible=not blockers,
            blockers=blockers,
            prior_receipt_sha256=prior.sha256 if prior else None,
        )

    @_atomic
    def purge(self, list_id, body: PurgePrivateList, context):
        tenant = self._scope(context, "private_list:manage")
        digest = canonical_json_hash(
            {"action": f"purge:{list_id}", "body": body.model_dump(mode="json")}
        )
        try:
            return self.operation(context.idempotency_key, digest, context)
        except NotFound:
            pass
        if body.confirm_list_id != list_id:
            raise ContractViolation(
                "Confirm the exact list identifier.", code="PRIVATE_LIST_PURGE_CONFIRMATION"
            )
        plan = self.plan(list_id, context)
        if plan.list_revision != body.expected_revision or plan.sha256 != body.plan_sha256:
            raise Conflict("List retention plan changed.", code="PRIVATE_LIST_PURGE_PLAN_CHANGED")
        if not plan.eligible:
            raise Conflict("List removal has blockers.", code="PRIVATE_LIST_PURGE_BLOCKED")
        db = self._r._write()
        db.execute("PRAGMA secure_delete = ON")
        if db.execute("PRAGMA secure_delete").fetchone()[0] != 1:
            raise _integrity("PRIVATE_LIST_PURGE_SECURE_DELETE_UNAVAILABLE")
        receipt = _hashed(
            PrivateListPurgeReceipt,
            tenant_id=tenant,
            list_id=list_id,
            list_revision=plan.list_revision,
            list_sha256=plan.list_sha256,
            plan_sha256=plan.sha256,
            inventory_sha256=plan.inventory_sha256,
            entry_payloads_removed=plan.entry_revisions,
            match_keys_removed=plan.match_keys,
            removed_at=self._r._guard.now(),
            removed_by=context.principal_id,
        )
        db.execute(
            "INSERT INTO private_list_purge VALUES(?,?,?,?,?,?,?,?)",
            (
                tenant,
                list_id,
                plan.list_revision,
                context.principal_id,
                canonical_json_hash(context.idempotency_key),
                digest,
                receipt.sha256,
                canonical_json_dumps(receipt),
            ),
        )
        removed_keys = db.execute(
            "DELETE FROM private_list_match_key WHERE tenant_id=? AND list_id=?",
            (tenant, list_id),
        ).rowcount
        removed_entries = db.execute(
            "UPDATE private_list_entry_revision SET payload_json=? WHERE tenant_id=? AND list_id=?",
            (TOMBSTONE, tenant, list_id),
        ).rowcount
        if (removed_entries, removed_keys) != (plan.entry_revisions, plan.match_keys):
            raise _integrity("PRIVATE_LIST_PURGE_COUNT_MISMATCH")
        self._r.append_audit(
            AuditEventInput(
                event_type="private_list.entry_content_purged",
                action="private_list:manage",
                resource=ResourceRef(
                    resource_type="private_list", resource_id=list_id, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="expired_private_list_entry_content",
                metadata={
                    "receipt_sha256": receipt.sha256,
                    "plan_sha256": plan.sha256,
                    "entry_payloads_removed": removed_entries,
                    "match_keys_removed": removed_keys,
                    "backups_erased": False,
                },
            ),
            context,
        )
        return receipt

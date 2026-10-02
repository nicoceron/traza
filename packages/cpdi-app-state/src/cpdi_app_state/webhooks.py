"""P05-owned webhook outbox: transactionally scoped events and bounded delivery leases."""

import hashlib
import json
from datetime import timedelta

from cpdi_app_state.repeated_work import atomic
from cpdi_app_state.sqlite import utc_deadline_key, utc_text
from cpdi_contracts import (
    AuditEventInput,
    Conflict,
    ContractViolation,
    Forbidden,
    NotFound,
    ResourceRef,
    Unauthorized,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.webhooks import (
    HookAttempt,
    HookClaim,
    HookReceipt,
    HookTicket,
    HookTicketPage,
    WebhookChange,
    WebhookDelivery,
    WebhookSubscription,
)


class WebhookRepository:
    def __init__(self, repository):
        self._r = repository

    def _tenant_active(self, tenant):
        row = self._r._db.execute(
            "SELECT status FROM identity_tenant WHERE tenant_id=?", (tenant,)
        ).fetchone()
        if row is None or row[0] != "active":
            raise Forbidden("Workspace is inactive.", code="WEBHOOK_AUTHORITY_REVOKED")

    def _scope(self, context):
        tenant = self._r._tenant_context(context)
        self._tenant_active(tenant)
        self._r._require("webhook:manage", "webhook", tenant, tenant)
        return tenant

    def _internal(self, context):
        self._r._context_matches(context)
        if (
            context.tenant_id is not None
            or self._r._context_principal().principal_type != "internal_service"
        ):
            raise Forbidden("Internal webhook scheduler required.")
        self._r._require("internal:webhook_dispatch", "webhook_dispatch", "queue", None)

    def _audit(self, tenant, identity, event, context, metadata=None):
        self._r.append_audit(
            AuditEventInput(
                event_type=event,
                action="webhook:manage",
                resource=ResourceRef(
                    resource_type="webhook", resource_id=identity, tenant_id=tenant
                ),
                decision="allowed",
                reason_code="scoped_webhook",
                metadata=metadata or {},
            ),
            context,
        )

    def _authorized(self, row):
        if row is None or row["revoked_at"]:
            raise Forbidden("Subscription was revoked.", code="WEBHOOK_AUTHORITY_REVOKED")
        tenant = row["tenant_id"]
        self._tenant_active(tenant)
        self._r._visible_case_row(tenant, row["case_id"])
        creator = self._r.get_principal(row["created_by"])
        if creator.tenant_id != tenant or creator.principal_type == "internal_service":
            raise Forbidden(
                "Subscription creator is unavailable.", code="WEBHOOK_AUTHORITY_REVOKED"
            )
        resource = ResourceRef(resource_type="case", resource_id=row["case_id"], tenant_id=tenant)
        for permission in ("webhook:manage", "case:read"):
            self._r._policy.require(creator, permission, resource)
        client = self._r._db.execute(
            "SELECT active,expires_at,revoked_at FROM identity_api_client WHERE api_client_id=?",
            (creator.principal_id,),
        ).fetchone()
        if client and (
            not client["active"]
            or client["revoked_at"]
            or (
                client["expires_at"]
                and utc_deadline_key(client["expires_at"]) <= utc_deadline_key(self._r._guard.now())
            )
        ):
            raise Forbidden("Subscription creator expired.", code="WEBHOOK_AUTHORITY_REVOKED")

    @staticmethod
    def _subscription(row):
        value = WebhookSubscription.model_validate_json(row["payload_json"])
        return (
            value.model_copy(update={"revoked_at": row["revoked_at"]})
            if row["revoked_at"] is None
            else WebhookSubscription.model_validate(
                {**value.model_dump(), "revoked_at": row["revoked_at"]}
            )
        )

    def _sub_row(self, identity):
        return self._r._db.execute(
            "SELECT * FROM webhook_subscription WHERE subscription_id=?", (identity,)
        ).fetchone()

    def subscription(self, identity, context):
        tenant = self._scope(context)
        row = self._sub_row(identity)
        if row is None or row["tenant_id"] != tenant:
            raise NotFound("Webhook subscription not found.")
        return self._subscription(row)

    def subscriptions(self, context, *, after="", limit=50):
        tenant = self._scope(context)
        rows = self._r._db.execute(
            "SELECT * FROM webhook_subscription WHERE tenant_id=? AND "
            "subscription_id>? ORDER BY subscription_id LIMIT ?",
            (tenant, after, min(100, max(1, limit))),
        ).fetchall()
        return [self._subscription(row) for row in rows]

    def _replay(self, action, payload, context):
        self._r._context_matches(context)
        row = self._r._db.execute(
            "SELECT * FROM webhook_operation WHERE tenant_id=? AND key_hash=?",
            (context.tenant_id, canonical_json_hash(context.idempotency_key)),
        ).fetchone()
        if row:
            if row["actor_id"] != context.principal_id or row[
                "request_hash"
            ] != canonical_json_hash([action, payload]):
                raise Conflict("Webhook operation key conflicts.", code="WEBHOOK_KEY_CONFLICT")
            return row["payload_json"]
        return None

    def _remember(self, action, payload, result, context):
        self._r._write().execute(
            "INSERT INTO webhook_operation VALUES(?,?,?,?,?)",
            (
                context.tenant_id,
                canonical_json_hash(context.idempotency_key),
                context.principal_id,
                canonical_json_hash([action, payload]),
                canonical_json_dumps(result),
            ),
        )
        return result

    def operation(self, key, context):
        self._scope(context)
        row = self._r._db.execute(
            "SELECT actor_id,payload_json FROM webhook_operation WHERE tenant_id=? AND key_hash=?",
            (context.tenant_id, canonical_json_hash(key)),
        ).fetchone()
        if row is None or row["actor_id"] != context.principal_id:
            raise NotFound("Webhook operation not found.", code="WEBHOOK_OPERATION_NOT_FOUND")
        import json

        result = json.loads(row["payload_json"])
        if "delivery_id" in result:
            self.delivery(result["delivery_id"], context)
        return result

    @atomic
    def create(self, body, endpoint_url, sealed_secret, context):
        tenant = self._scope(context)
        self._r._visible_case_row(tenant, body.case_id)
        self._r._require("case:read", "case", body.case_id, tenant)
        payload = body.model_dump(mode="json")
        # Preserve pre-extension request hashes, including explicit legacy defaults.
        if body.event_type == "case.revision.changed":
            payload.pop("event_type")
        if self._replay("create", payload, context):
            raise Conflict(
                "Secret already issued; reconcile, revoke and recreate if lost.",
                code="WEBHOOK_SECRET_ALREADY_ISSUED",
            )
        count = self._r._db.execute(
            "SELECT count(*) FROM webhook_subscription WHERE tenant_id=? AND "
            "case_id=? AND revoked_at IS NULL",
            (tenant, body.case_id),
        ).fetchone()[0]
        if count >= 10:
            raise ContractViolation(
                "At most ten active subscriptions per case.", code="WEBHOOK_SUBSCRIPTION_LIMIT"
            )
        if (
            not 1 <= len(sealed_secret) <= 4096
            or not endpoint_url.startswith("https://")
            or len(endpoint_url) > 2048
        ):
            raise ContractViolation("Invalid prepared webhook configuration.")
        value = WebhookSubscription(
            subscription_id=self._r._guard.new_id("hook"),
            tenant_id=tenant,
            case_id=body.case_id,
            endpoint_key=body.endpoint_key,
            title=body.title,
            created_by=context.principal_id,
            created_at=self._r._guard.now(),
            event_type=body.event_type,
        )
        self._r._write().execute(
            "INSERT INTO webhook_subscription VALUES(?,?,?,?,?,?,?,NULL,?)",
            (
                value.subscription_id,
                tenant,
                value.case_id,
                context.principal_id,
                body.endpoint_key,
                endpoint_url,
                sealed_secret,
                canonical_json_dumps(value),
            ),
        )
        self._audit(tenant, value.subscription_id, "webhook_created", context)
        return self._remember("create", payload, value, context)

    @atomic
    def revoke(self, identity, reason, context):
        value = self.subscription(identity, context)
        payload = [identity, reason]
        replay = self._replay("revoke", payload, context)
        if replay:
            return WebhookSubscription.model_validate_json(replay)
        now = utc_text(self._r._guard.now())
        self._r._write().execute(
            "UPDATE webhook_subscription SET revoked_at=COALESCE(revoked_at,?) "
            "WHERE subscription_id=?",
            (now, identity),
        )
        # Sending attempts retain their actual outcome; subsequent claims recheck revocation.
        self._r._write().execute(
            "UPDATE webhook_delivery SET "
            "state='cancelled',last_error='WEBHOOK_REVOKED' WHERE "
            "subscription_id=? AND state='pending'",
            (identity,),
        )
        self._audit(value.tenant_id, identity, "webhook_revoked", context, {"reason": reason})
        return self._remember("revoke", payload, self.subscription(identity, context), context)

    @atomic
    def enqueue_revision(self, work, context):
        """Called only by the existing durable workflow revision transaction."""
        self._r._context_matches(context)
        if (work.tenant_id, work.updated_by) != (context.tenant_id, context.principal_id):
            raise Forbidden("Webhook event does not match revision actor.")
        stored = self._r._db.execute(
            "SELECT sha256 FROM work_revision WHERE tenant_id=? AND case_id=? AND revision=?",
            (work.tenant_id, work.case_id, work.revision),
        ).fetchone()
        if stored is None or stored[0] != work.sha256:
            raise ContractViolation(
                "Webhook event requires a committed revision in this transaction."
            )
        rows = self._r._db.execute(
            "SELECT * FROM webhook_subscription WHERE tenant_id=? AND case_id=? "
            "AND revoked_at IS NULL ORDER BY subscription_id LIMIT 11",
            (work.tenant_id, work.case_id),
        ).fetchall()
        if not rows:
            return
        if len(rows) > 10:
            raise ContractViolation("Webhook fanout exceeds bound.")
        event_id = "evt_" + canonical_json_hash([work.tenant_id, work.case_id, work.revision])[:40]
        payload = canonical_json_dumps(
            {
                "type": "case.revision.changed",
                "timestamp": utc_text(work.updated_at),
                "data": {"case_id": work.case_id, "revision": work.revision, "sha256": work.sha256},
            }
        )
        for row in rows:
            if self._subscription(row).event_type != "case.revision.changed":
                continue
            try:
                self._authorized(row)
            except (Forbidden, Unauthorized, NotFound):
                continue
            self._enqueue(row, event_id, work.revision, payload)

    def _enqueue(self, subscription, event_id, revision, payload):
        exists = self._r._db.execute(
            "SELECT delivery_id FROM webhook_delivery WHERE subscription_id=? AND event_id=?",
            (subscription["subscription_id"], event_id),
        ).fetchone()
        if exists:
            return None
        count = self._r._db.execute(
            "SELECT count(*) FROM (SELECT 1 FROM webhook_delivery WHERE "
            "subscription_id=? AND state IN ('pending','sending') LIMIT 1000)",
            (subscription["subscription_id"],),
        ).fetchone()[0]
        if count >= 1000:
            raise ContractViolation(
                "Webhook backlog full; pause the subscription before continuing.",
                code="WEBHOOK_BACKPRESSURE",
            )
        identity = self._r._guard.new_id("delivery")
        self._r._write().execute(
            "INSERT INTO webhook_delivery(delivery_id,subscription_id,tenant_id,case_id,"
            "event_id,revision,payload,payload_sha256,state,next_attempt_at)"
            " VALUES(?,?,?,?,?,?,?,?,'pending',?)",
            (
                identity,
                subscription["subscription_id"],
                subscription["tenant_id"],
                subscription["case_id"],
                event_id,
                revision,
                payload,
                hashlib.sha256(payload.encode()).hexdigest(),
                utc_text(self._r._guard.now()),
            ),
        )
        return identity

    def _change_event(self, tenant, identity, version):
        from cpdi_app_state.change_inbox import ChangeInboxRepository

        row = self._r._db.execute(
            "SELECT * FROM repeat_change_revision WHERE tenant_id=? AND change_id=? AND version=?",
            (tenant, identity, version),
        ).fetchone()
        if row is None:
            raise ContractViolation(
                "Webhook change version missing.", code="WEBHOOK_PAYLOAD_INVALID"
            )
        retained = ChangeInboxRepository.decode_revision(row, tenant)
        entry, value = retained.entry, retained.value
        if entry.event not in {"detected", "recurred"} or entry.recorded_at is None:
            raise ContractViolation("Webhook change event invalid.", code="WEBHOOK_PAYLOAD_INVALID")
        change = WebhookChange(
            case_id=value.case_id,
            watch_id=value.watch_id,
            change_id=value.change_id,
            version=value.version,
            change_sha256=entry.change_sha256,
            history_sha256=entry.sha256,
            reason=entry.event,
            before_revision=entry.before_revision,
            after_revision=entry.after_revision,
        )
        event_id = (
            "evt_"
            + canonical_json_hash(
                ["watch.change.detected", tenant, identity, version, entry.sha256]
            )[:40]
        )
        payload = canonical_json_dumps(
            {
                "type": "watch.change.detected",
                "timestamp": utc_text(entry.recorded_at),
                "data": change.model_dump(mode="json"),
            }
        )
        return change, event_id, payload

    @atomic
    def enqueue_change(self, identity, version, context):
        self._r._context_matches(context)
        change, event_id, payload = self._change_event(context.tenant_id, identity, version)
        row = self._r._db.execute(
            "SELECT principal_id FROM repeat_change_revision "
            "WHERE tenant_id=? AND change_id=? AND version=?",
            (context.tenant_id, identity, version),
        ).fetchone()
        if row["principal_id"] != context.principal_id:
            raise Forbidden("Webhook event does not match change actor.")
        rows = self._r._db.execute(
            "SELECT * FROM webhook_subscription WHERE tenant_id=? AND case_id=? "
            "AND revoked_at IS NULL ORDER BY subscription_id LIMIT 11",
            (context.tenant_id, change.case_id),
        ).fetchall()
        if len(rows) > 10:
            raise ContractViolation("Webhook fanout exceeds bound.")
        for subscription in rows:
            if self._subscription(subscription).event_type != "watch.change.detected":
                continue
            try:
                self._authorized(subscription)
            except (Forbidden, Unauthorized, NotFound):
                continue
            delivery_id = self._enqueue(subscription, event_id, change.after_revision, payload)
            if delivery_id:
                self._r._write().execute(
                    "INSERT INTO webhook_change_binding VALUES(?,?,?,?)",
                    (delivery_id, context.tenant_id, identity, version),
                )

    def _event(self, row):
        binding = self._r._db.execute(
            "SELECT * FROM webhook_change_binding WHERE delivery_id=?", (row["delivery_id"],)
        ).fetchone()
        if binding is None:
            if json.loads(row["payload"])["type"] != "case.revision.changed":
                raise Forbidden("Webhook change binding missing.", code="WEBHOOK_PAYLOAD_INVALID")
            return "case.revision.changed", None
        change, event_id, payload = self._change_event(
            binding["tenant_id"], binding["change_id"], binding["version"]
        )
        if (
            binding["tenant_id"] != row["tenant_id"]
            or change.case_id != row["case_id"]
            or change.after_revision != row["revision"]
            or event_id != row["event_id"]
            or payload != row["payload"]
            or hashlib.sha256(payload.encode()).hexdigest() != row["payload_sha256"]
        ):
            raise Forbidden("Webhook change binding invalid.", code="WEBHOOK_PAYLOAD_INVALID")
        return "watch.change.detected", change

    def _delivery(self, identity):
        row = self._r._db.execute(
            "SELECT * FROM webhook_delivery WHERE delivery_id=?", (identity,)
        ).fetchone()
        if row is None:
            raise NotFound("Webhook delivery not found.")
        return row

    def _view(self, row):
        event_type, change = self._event(row)
        return WebhookDelivery.model_validate(
            {
                **{
                    key: row[key]
                    for key in WebhookDelivery.model_fields
                    if key not in {"event_type", "change"}
                },
                "event_type": event_type,
                "change": change,
            }
        )

    def delivery(self, identity, context):
        tenant = self._scope(context)
        row = self._delivery(identity)
        if row["tenant_id"] != tenant:
            raise NotFound("Webhook delivery not found.")
        self._r._require("case:read", "case", row["case_id"], tenant)
        self._r._visible_case_row(tenant, row["case_id"])
        return self._view(row)

    def deliveries(self, context, *, after="", limit=50):
        tenant = self._scope(context)
        self._r._require("case:read", "case_collection", tenant, tenant)
        return [
            self._view(row)
            for row in self._r._db.execute(
                "SELECT d.* FROM webhook_delivery d WHERE d.tenant_id=? AND "
                "d.delivery_id>? AND NOT EXISTS (SELECT 1 FROM cases_active_quarantine q "
                "WHERE q.tenant_id=d.tenant_id AND q.case_id=d.case_id) "
                "AND NOT EXISTS (SELECT 1 FROM lifecycle_case l WHERE l.tenant_id=d.tenant_id "
                "AND l.case_id=d.case_id AND (l.access='restricted' OR "
                "cpdi_utc_deadline(l.retain_until)<=cpdi_utc_deadline(?))) "
                "ORDER BY d.delivery_id LIMIT ?",
                (tenant, after, utc_text(self._r._guard.now()), min(100, max(1, limit))),
            )
        ]

    def change_deliveries(self, identity, context, *, after="", limit=50):
        from cpdi_app_state.repeated_work import RepeatedWorkRepository

        tenant = self._scope(context)
        # Authorization precedes both the empty response and every subsequent page.
        RepeatedWorkRepository(self._r).change(identity, context)
        return [
            self._view(row)
            for row in self._r._db.execute(
                "SELECT d.* FROM webhook_change_binding b JOIN webhook_delivery d "
                "ON d.delivery_id=b.delivery_id WHERE b.tenant_id=? AND b.change_id=? "
                "AND d.delivery_id>? ORDER BY d.delivery_id LIMIT ?",
                (tenant, identity, after, min(100, max(1, limit))),
            )
        ]

    def attempts(self, identity, context):
        self.delivery(identity, context)
        return [
            HookAttempt.model_validate({key: row[key] for key in HookAttempt.model_fields})
            for row in self._r._db.execute(
                "SELECT * FROM webhook_attempt WHERE delivery_id=? ORDER BY attempt LIMIT 15",
                (identity,),
            )
        ]

    @atomic
    def redrive(self, identity, reason, context):
        value = self.delivery(identity, context)
        payload = [identity, reason]
        replay = self._replay("redrive", payload, context)
        if replay:
            return WebhookDelivery.model_validate_json(replay)
        self._authorized(self._sub_row(value.subscription_id))
        if value.state != "dead" or value.redrives >= 2:
            raise Conflict(
                "Only dead letters with remaining redrives can resume.",
                code="WEBHOOK_REDRIVE_UNAVAILABLE",
            )
        self._r._write().execute(
            "UPDATE webhook_delivery SET "
            "state='pending',redrives=redrives+1,next_attempt_at=?,last_error=NULL"
            " WHERE delivery_id=?",
            (utc_text(self._r._guard.now()), identity),
        )
        self._audit(value.tenant_id, identity, "webhook_redriven", context, {"reason": reason})
        return self._remember("redrive", payload, self.delivery(identity, context), context)

    @atomic
    def due(self, context, *, limit=10, cursor=""):
        self._internal(context)
        now = utc_text(self._r._guard.now())
        limit = min(10, max(1, limit))
        rows = self._r._db.execute(
            "SELECT * FROM webhook_delivery WHERE state IN ('pending','sending') "
            "AND next_attempt_at<=? AND (lease_until IS NULL OR lease_until<=?) "
            "AND delivery_id>? ORDER BY delivery_id LIMIT ?",
            (now, now, cursor, limit),
        ).fetchall()
        items = []
        for row in rows:
            if row["attempts"] >= 5 * (row["redrives"] + 1):
                self._r._write().execute(
                    "UPDATE webhook_attempt SET outcome='unknown',completed_at=?,"
                    "error_code='WORKER_INTERRUPTED' WHERE delivery_id=? AND outcome='sending'",
                    (now, row["delivery_id"]),
                )
                self._r._write().execute(
                    "UPDATE webhook_delivery SET state='dead',last_error='WORKER_INTERRUPTED',"
                    "lease_until=NULL WHERE delivery_id=?",
                    (row["delivery_id"],),
                )
                self._audit(
                    row["tenant_id"], row["delivery_id"], "webhook_lease_exhausted", context
                )
            else:
                items.append(
                    HookTicket(delivery_id=row["delivery_id"], attempt=row["attempts"] + 1)
                )
        return HookTicketPage(
            items=items, next_cursor=rows[-1]["delivery_id"] if len(rows) == limit else ""
        )

    @staticmethod
    def _receipt(row):
        return HookReceipt(delivery_id=row["delivery_id"], state=row["state"])

    @atomic
    def claim(self, ticket, context):
        self._internal(context)
        row = self._delivery(ticket.delivery_id)
        now = self._r._guard.now()
        if (
            row["state"] not in {"pending", "sending"}
            or ticket.attempt <= row["attempts"]
            or (row["lease_until"] and row["lease_until"] > utc_text(now))
        ):
            return self._receipt(row)
        if (
            ticket.attempt != row["attempts"] + 1
            or ticket.attempt > 5 * (row["redrives"] + 1)
            or row["next_attempt_at"] > utc_text(now)
        ):
            raise Conflict("Webhook attempt is not due.", code="WEBHOOK_ATTEMPT_CONFLICT")
        subscription = self._sub_row(row["subscription_id"])
        try:
            self._authorized(subscription)
        except (Forbidden, Unauthorized, NotFound):
            self._r._write().execute(
                "UPDATE webhook_delivery SET "
                "state='cancelled',last_error='WEBHOOK_AUTHORITY_REVOKED' WHERE "
                "delivery_id=?",
                (ticket.delivery_id,),
            )
            return self._receipt(self._delivery(ticket.delivery_id))
        # Refuse corrupt retained identity before consuming an attempt, and again
        # in the pre-send guard after DNS resolution.
        self._event(row)
        lease = self._r._guard.new_id("lease")
        self._r._write().execute(
            "UPDATE webhook_attempt SET "
            "outcome='unknown',completed_at=?,error_code='WORKER_INTERRUPTED' "
            "WHERE delivery_id=? AND outcome='sending'",
            (utc_text(now), ticket.delivery_id),
        )
        self._r._write().execute(
            "UPDATE webhook_delivery SET "
            "state='sending',attempts=?,lease_token=?,lease_until=? WHERE "
            "delivery_id=?",
            (ticket.attempt, lease, utc_text(now + timedelta(seconds=60)), ticket.delivery_id),
        )
        self._r._write().execute(
            "INSERT INTO webhook_attempt VALUES(?,?,?,?,NULL,'sending',NULL,NULL,NULL)",
            (ticket.delivery_id, ticket.attempt, lease, utc_text(now)),
        )
        return HookClaim(
            delivery_id=ticket.delivery_id,
            subscription_id=row["subscription_id"],
            tenant_id=row["tenant_id"],
            case_id=row["case_id"],
            attempt=ticket.attempt,
            lease_token=lease,
            event_id=row["event_id"],
            endpoint_key=subscription["endpoint_key"],
            endpoint_url=subscription["endpoint_url"],
            sealed_secret=subscription["sealed_secret"],
            payload=row["payload"],
        )

    def authorize_claim(self, claim, context):
        self._internal(context)
        row = self._delivery(claim.delivery_id)
        if (
            row["state"] != "sending"
            or row["lease_token"] != claim.lease_token
            or row["lease_until"] <= utc_text(self._r._guard.now())
        ):
            raise Conflict("Webhook lease is no longer current.", code="WEBHOOK_LEASE_EXPIRED")
        subscription = self._sub_row(row["subscription_id"])
        self._authorized(subscription)
        try:
            event_type, _ = self._event(row)
            payload = json.loads(claim.payload)
            revision = self._r._db.execute(
                "SELECT sha256 FROM work_revision WHERE case_id=? AND tenant_id=? AND revision=?",
                (row["case_id"], row["tenant_id"], row["revision"]),
            ).fetchone()
            valid = (
                row["payload"] == claim.payload
                and hashlib.sha256(claim.payload.encode()).hexdigest() == row["payload_sha256"]
                and row["attempts"] == claim.attempt
                and all(
                    row[key] == getattr(claim, key)
                    for key in ("subscription_id", "tenant_id", "case_id", "event_id")
                )
                and subscription["endpoint_key"] == claim.endpoint_key
                and subscription["endpoint_url"] == claim.endpoint_url
                and subscription["sealed_secret"] == claim.sealed_secret.get_secret_value()
                and self._subscription(subscription).event_type == event_type
                and (
                    event_type == "watch.change.detected"
                    or (
                        payload["type"] == "case.revision.changed"
                        and payload["data"]
                        == {
                            "case_id": row["case_id"],
                            "revision": row["revision"],
                            "sha256": revision[0] if revision else None,
                        }
                        and set(payload) == {"type", "timestamp", "data"}
                        and row["event_id"]
                        == "evt_"
                        + canonical_json_hash([row["tenant_id"], row["case_id"], row["revision"]])[
                            :40
                        ]
                    )
                )
            )
        except (ValueError, KeyError, TypeError):
            valid = False
        if not valid:
            raise Forbidden("Webhook payload integrity failed.", code="WEBHOOK_PAYLOAD_INVALID")
        return True

    @atomic
    def complete(self, claim, outcome, context):
        self._internal(context)
        row = self._delivery(claim.delivery_id)
        if row["lease_token"] != claim.lease_token or row["attempts"] != claim.attempt:
            raise Conflict("Webhook completion lease changed.", code="WEBHOOK_LEASE_EXPIRED")
        if row["state"] != "sending":
            return self._receipt(row)
        permitted = True
        try:
            self._authorized(self._sub_row(row["subscription_id"]))
        except (Forbidden, Unauthorized, NotFound):
            permitted = False
        state = (
            "delivered"
            if outcome.accepted
            else "cancelled"
            if not permitted
            else "pending"
            if outcome.retryable and claim.attempt < 5 * (row["redrives"] + 1)
            else "dead"
        )
        error = (
            "WEBHOOK_REVOKED_AFTER_SEND"
            if outcome.accepted and not permitted
            else outcome.error_code
        )
        now = self._r._guard.now()
        delay = (60, 300, 1800, 7200)[min((claim.attempt - 1) % 5, 3)]
        self._r._write().execute(
            "UPDATE webhook_attempt SET "
            "completed_at=?,outcome=?,http_status=?,error_code=?,response_sha256=?"
            " WHERE delivery_id=? AND attempt=?",
            (
                utc_text(now),
                "accepted"
                if outcome.accepted
                else "rejected"
                if outcome.http_status
                else "unknown",
                outcome.http_status,
                error,
                outcome.response_sha256,
                claim.delivery_id,
                claim.attempt,
            ),
        )
        self._r._write().execute(
            "UPDATE webhook_delivery SET "
            "state=?,next_attempt_at=?,lease_until=NULL,last_error=?,last_http_status=?,delivered_at=?"
            " WHERE delivery_id=?",
            (
                state,
                utc_text(now + timedelta(seconds=delay)),
                error,
                outcome.http_status,
                utc_text(now) if outcome.accepted else None,
                claim.delivery_id,
            ),
        )
        self._audit(
            row["tenant_id"],
            claim.delivery_id,
            "webhook_attempt_finished",
            context,
            {
                "attempt": claim.attempt,
                "state": state,
                "http_status": outcome.http_status,
                "error_code": error,
            },
        )
        return self._receipt(self._delivery(claim.delivery_id))

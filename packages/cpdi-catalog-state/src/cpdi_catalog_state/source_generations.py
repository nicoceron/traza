"""P04 authoritative source-generation pointers and atomic promotion receipts."""

from functools import wraps

from cpdi_catalog_state.sqlite import utc_text
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    IntegrityFailure,
    MutationContext,
    NotFound,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.source_generations import (
    GenerationHead,
    GenerationPromotionCommand,
    GenerationPromotionReceipt,
    SourceGeneration,
    SourceGenerationPage,
    promotion_request_hash,
)

PROJECTION = "supersoc-company-directory/1"
STAGE_REQUEST = canonical_json_hash({"projection": PROJECTION, "action": "stage_retained"})


def _atomic(operation):
    @wraps(operation)
    def invoke(self, *args, **kwargs):
        db = self._r._write()
        db.execute("SAVEPOINT source_generation_command")
        try:
            value = operation(self, *args, **kwargs)
            db.execute("RELEASE source_generation_command")
            return value
        except BaseException:
            db.execute("ROLLBACK TO source_generation_command")
            db.execute("RELEASE source_generation_command")
            raise

    return invoke


class SourceGenerationRepository:
    def __init__(self, repository):
        self._r = repository

    @staticmethod
    def _projection(projection):
        if projection != PROJECTION:
            raise NotFound(
                "Source projection is not code-bound.", code="SOURCE_PROJECTION_NOT_FOUND"
            )

    def _generation(self, row):
        if row is None:
            raise NotFound("Source generation not found.", code="SOURCE_GENERATION_NOT_FOUND")
        try:
            value = SourceGeneration.model_validate_json(row["payload_json"])
            if (
                value.generation_id,
                value.contract.projection,
                value.sha256,
                value.artifact_sha256,
                value.artifact_bytes,
                utc_text(value.staged_at),
            ) != (
                row["generation_id"],
                row["projection"],
                row["sha256"],
                row["artifact_sha256"],
                row["artifact_bytes"],
                row["staged_at"],
            ):
                raise ValueError("SOURCE_GENERATION_ROW_MISMATCH")
            return value
        except ValueError:
            raise IntegrityFailure(
                "Source generation integrity failed.", code="SOURCE_GENERATION_INVALID"
            ) from None

    def get(self, generation_id):
        return self._generation(
            self._r._db.execute(
                "SELECT * FROM source_generation WHERE generation_id=?", (generation_id,)
            ).fetchone()
        )

    def stage_operation(self, context: MutationContext):
        if not context.tenant_id:
            raise ContractViolation(
                "Source operation requires an organization.", code="TENANT_REQUIRED"
            )
        row = self._r._db.execute(
            "SELECT * FROM source_generation_stage WHERE tenant_id=? AND operation_key_sha256=?",
            (str(context.tenant_id), canonical_json_hash(context.idempotency_key)),
        ).fetchone()
        if row is None:
            return None
        value = dict(row)
        digest = value.pop("sha256")
        if (
            canonical_json_hash({"schema_version": "source-stage/1", **value}) != digest
            or value["projection"] != PROJECTION
            or value["request_sha256"] != STAGE_REQUEST
        ):
            raise IntegrityFailure(
                "Source staging receipt is invalid.", code="SOURCE_STAGE_INVALID"
            )
        if value["actor_id"] != str(context.principal_id):
            raise Conflict("Source staging actor differs.", code="SOURCE_STAGE_OPERATION_MISMATCH")
        generation = self.get(value["generation_id"])
        if generation.sha256 != value["generation_sha256"]:
            raise IntegrityFailure(
                "Source staging generation differs.", code="SOURCE_STAGE_INVALID"
            )
        return generation

    @_atomic
    def stage(self, generation: SourceGeneration, context: MutationContext):
        # The key names the explicit copy intent, not whatever is in the mutable
        # source buffer on a later retry. Candidate registration and key binding
        # commit together, including when competing copies finished concurrently.
        replay = self.stage_operation(context)
        if replay is not None:
            return replay
        generation = self.register(generation)
        value = dict(
            tenant_id=str(context.tenant_id),
            operation_key_sha256=canonical_json_hash(context.idempotency_key),
            actor_id=str(context.principal_id),
            projection=PROJECTION,
            request_sha256=STAGE_REQUEST,
            generation_id=generation.generation_id,
            generation_sha256=generation.sha256,
            recorded_at=utc_text(self._r._guard.now()),
        )
        self._r._write().execute(
            "INSERT INTO source_generation_stage VALUES(?,?,?,?,?,?,?,?,?)",
            (*value.values(), canonical_json_hash({"schema_version": "source-stage/1", **value})),
        )
        return generation

    @_atomic
    def register(self, value: SourceGeneration):
        value = SourceGeneration.model_validate(value.model_dump(mode="json"))
        row = self._r._db.execute(
            "SELECT * FROM source_generation WHERE generation_id=?", (value.generation_id,)
        ).fetchone()
        if row:
            prior = self._generation(row)
            # Identical immutable bytes/binding can be staged again by another run;
            # retain the first provenance record instead of rewriting it.
            excluded = {"sha256", "staged_at", "staged_by"}
            if prior.model_dump(exclude=excluded) != value.model_dump(exclude=excluded):
                raise Conflict("Generation identity changed.", code="SOURCE_GENERATION_CONFLICT")
            return prior
        self._r._write().execute(
            "INSERT INTO source_generation VALUES(?,?,?,?,?,?,?)",
            (
                value.generation_id,
                value.contract.projection,
                value.sha256,
                value.artifact_sha256,
                value.artifact_bytes,
                utc_text(value.staged_at),
                canonical_json_dumps(value),
            ),
        )
        return value

    def _receipt(self, row):
        if row is None:
            return None
        try:
            value = GenerationPromotionReceipt.model_validate_json(row["payload_json"])
            if (
                value.projection,
                value.version,
                value.tenant_id,
                value.actor_id,
                value.operation_key_sha256,
                value.request_sha256,
                value.generation_id,
                value.sha256,
            ) != (
                row["projection"],
                row["version"],
                row["tenant_id"],
                row["actor_id"],
                row["operation_key_sha256"],
                row["request_sha256"],
                row["generation_id"],
                row["sha256"],
            ):
                raise ValueError("SOURCE_PROMOTION_ROW_MISMATCH")
            if self.get(value.generation_id).sha256 != value.generation_sha256:
                raise ValueError("SOURCE_PROMOTION_GENERATION_MISMATCH")
            prior = self._r._db.execute(
                "SELECT sha256,generation_id,payload_json FROM source_generation_promotion "
                "WHERE projection=? AND version=?",
                (value.projection, value.version - 1),
            ).fetchone()
            if value.prior_receipt_sha256 != (
                prior["sha256"] if prior else None
            ) or value.previous_generation_id != (prior["generation_id"] if prior else None):
                raise ValueError("SOURCE_PROMOTION_CHAIN_MISMATCH")
            if prior:
                prior_value = GenerationPromotionReceipt.model_validate_json(prior["payload_json"])
                if (
                    prior_value.sha256 != prior["sha256"]
                    or prior_value.generation_id != prior["generation_id"]
                    or value.prior_previous_generation_id != prior_value.previous_generation_id
                ):
                    raise ValueError("SOURCE_PROMOTION_CHAIN_MISMATCH")
            return value
        except ValueError:
            raise IntegrityFailure(
                "Promotion receipt integrity failed.", code="SOURCE_PROMOTION_INVALID"
            ) from None

    def operation(self, key, request_sha256, context):
        if not context.tenant_id:
            raise ContractViolation(
                "Source operation requires an organization.", code="TENANT_REQUIRED"
            )
        value = self._receipt(
            self._r._db.execute(
                "SELECT * FROM source_generation_promotion "
                "WHERE tenant_id=? AND operation_key_sha256=?",
                (str(context.tenant_id), canonical_json_hash(key)),
            ).fetchone()
        )
        if value and (
            value.actor_id != str(context.principal_id) or value.request_sha256 != request_sha256
        ):
            raise Conflict(
                "Source promotion operation differs.", code="SOURCE_PROMOTION_OPERATION_MISMATCH"
            )
        return value

    def head(self, projection=PROJECTION):
        self._projection(projection)
        row = self._r._db.execute(
            "SELECT * FROM source_generation_head WHERE projection=?", (projection,)
        ).fetchone()
        if not row:
            return GenerationHead(
                projection=projection,
                version=0,
                current_generation_id=None,
                previous_generation_id=None,
                receipt_sha256=None,
            )
        receipt = self._receipt(
            self._r._db.execute(
                "SELECT * FROM source_generation_promotion WHERE projection=? AND version=?",
                (projection, row["version"]),
            ).fetchone()
        )
        if receipt is None or (
            receipt.generation_id,
            receipt.previous_generation_id,
            receipt.sha256,
        ) != (row["current_generation_id"], row["previous_generation_id"], row["receipt_sha256"]):
            raise IntegrityFailure(
                "Accepted source pointer is invalid.", code="SOURCE_GENERATION_HEAD_INVALID"
            )
        return GenerationHead(**dict(row))

    def page(self, projection=PROJECTION, *, before=None, limit=20):
        self._projection(projection)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ContractViolation("Source generation page invalid.", code="SOURCE_PAGE_INVALID")
        point = self.get(before) if before else None
        rows = self._r._db.execute(
            "SELECT * FROM source_generation WHERE projection=? "
            "AND (? IS NULL OR (staged_at,generation_id)<(?,?)) "
            "ORDER BY staged_at DESC,generation_id DESC LIMIT ?",
            (projection, before, utc_text(point.staged_at) if point else None, before, limit + 1),
        ).fetchall()
        return SourceGenerationPage(
            head=self.head(projection),
            items=[self._generation(row) for row in rows[:limit]],
            next_before=rows[limit - 1]["generation_id"] if len(rows) > limit else None,
        )

    @_atomic
    def promote(self, command: GenerationPromotionCommand, authority_sha256: str, context):
        if (
            not isinstance(context, MutationContext)
            or context != self._r._guard.context
            or not context.tenant_id
        ):
            raise ContractViolation("Promotion actor context differs.", code="CONTEXT_MISMATCH")
        digest = promotion_request_hash(PROJECTION, command)
        replay = self.operation(context.idempotency_key, digest, context)
        if replay:
            return replay
        candidate = self.get(command.generation_id)
        if candidate.sha256 != command.generation_sha256:
            raise Conflict("Candidate changed.", code="SOURCE_GENERATION_CONFLICT")
        current = self.head()
        if (current.version, current.current_generation_id) != (
            command.expected_version,
            command.expected_current_generation_id,
        ):
            raise Conflict(
                "Accepted generation changed; reload.", code="SOURCE_GENERATION_VERSION_CONFLICT"
            )
        if candidate.generation_id == current.current_generation_id:
            raise Conflict(
                "Generation is already current.", code="SOURCE_GENERATION_ALREADY_CURRENT"
            )
        if (
            command.action == "rollback"
            and candidate.generation_id != current.previous_generation_id
        ):
            raise Conflict(
                "Rollback requires the exact previous generation.",
                code="SOURCE_GENERATION_ROLLBACK_CONFLICT",
            )
        preview_raw = dict(
            schema_version="source-promotion-preview/1",
            generation=candidate.model_dump(mode="json"),
            head=current.model_dump(mode="json"),
            action=command.action,
            authority_sha256=authority_sha256,
        )
        if command.preview_sha256 != canonical_json_hash(preview_raw):
            raise Conflict(
                "Promotion preview changed; review again.", code="SOURCE_GENERATION_PREVIEW_CHANGED"
            )
        raw = dict(
            schema_version="source-promotion/1",
            projection=PROJECTION,
            generation_id=candidate.generation_id,
            generation_sha256=candidate.sha256,
            action=command.action,
            version=current.version + 1,
            previous_generation_id=current.current_generation_id,
            prior_previous_generation_id=current.previous_generation_id,
            prior_receipt_sha256=current.receipt_sha256,
            actor_id=str(context.principal_id),
            tenant_id=str(context.tenant_id),
            operation_key_sha256=canonical_json_hash(context.idempotency_key),
            request_sha256=digest,
            authority_sha256=authority_sha256,
            promoted_at=utc_text(self._r._guard.now()),
            reason=command.reason,
        )
        receipt = GenerationPromotionReceipt.model_validate(
            {**raw, "sha256": canonical_json_hash(raw)}
        )
        self._r._write().execute(
            "INSERT INTO source_generation_promotion VALUES(?,?,?,?,?,?,?,?,?)",
            (
                PROJECTION,
                receipt.version,
                receipt.tenant_id,
                receipt.actor_id,
                receipt.operation_key_sha256,
                receipt.request_sha256,
                receipt.generation_id,
                receipt.sha256,
                canonical_json_dumps(receipt),
            ),
        )
        if current.version == 0:
            self._r._write().execute(
                "INSERT INTO source_generation_head VALUES(?,?,?,?,?)",
                (
                    PROJECTION,
                    receipt.version,
                    receipt.generation_id,
                    receipt.previous_generation_id,
                    receipt.sha256,
                ),
            )
        else:
            changed = (
                self._r._write()
                .execute(
                    "UPDATE source_generation_head SET version=?,current_generation_id=?,"
                    "previous_generation_id=?,receipt_sha256=? "
                    "WHERE projection=? AND version=? AND current_generation_id=?",
                    (
                        receipt.version,
                        receipt.generation_id,
                        receipt.previous_generation_id,
                        receipt.sha256,
                        PROJECTION,
                        current.version,
                        current.current_generation_id,
                    ),
                )
                .rowcount
            )
            if changed != 1:
                raise Conflict(
                    "Accepted generation changed.", code="SOURCE_GENERATION_VERSION_CONFLICT"
                )
        return receipt

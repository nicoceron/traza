"""Shared report publication exclusion and receipt-bound artifact removal."""

from contextlib import contextmanager
from uuid import uuid4

from cpdi_contracts import Conflict, ContractViolation, DependencyUnavailable, ReadContext
from cpdi_contracts.report_retention import retention_request_hash
from cpdi_object_store import ReportArtifactPurgeStore, ReportPublicationFence


class ReportPublication:
    def __init__(self, state):
        accessor = getattr(state, "report_publication_root", None)
        if not callable(accessor):
            raise DependencyUnavailable(
                "A shared report publication owner is required.", code="REPORT_FENCE_UNAVAILABLE"
            )
        self.state = state
        self.fence = ReportPublicationFence(accessor())

    @contextmanager
    def publish(self, request, run):
        context = ReadContext(
            trace_id=run.trace_id,
            principal_id=request.requested_by,
            tenant_id=request.tenant_id,
            purpose_code="report_generation",
        )
        with self.fence.hold([str(request.report_id)]):
            with self.state.read(context) as session:
                session.reports.get(request.report_id, context)
                retained = session.reports.get_request(request.report_id, context)
                if retained.model_dump(exclude={"idempotency_key"}) != request.model_dump(
                    exclude={"idempotency_key"}
                ):
                    raise Conflict(
                        "The report request changed.", code="REPORT_PUBLICATION_REQUEST_CHANGED"
                    )
            yield


class ReportRetentionService:
    def __init__(
        self,
        state,
        purge_store: ReportArtifactPurgeStore,
        publication: ReportPublication,
        serving_store,
    ):
        if publication.state is not state or not isinstance(purge_store, ReportArtifactPurgeStore):
            raise DependencyUnavailable(
                "Report retention composition is unavailable.", code="REPORT_RETENTION_UNAVAILABLE"
            )
        purge_store.require_same_store(serving_store)
        self.state, self.store, self.publication = state, purge_store, publication

    def plan(self, report_id, context):
        with self.state.read(context) as session:
            before = session.report_retention.plan(report_id, context)
        with self.publication.fence.hold([m.report_id for m in before.family]):
            with self.state.read(context) as session:
                current = session.report_retention.plan(report_id, context)
            if current != before:
                raise Conflict("Report family changed.", code="REPORT_RETENTION_PLAN_CHANGED")
            for member in current.family:
                self.store.inventory(member.report_id, member.artifacts)
            with self.state.read(context) as session:
                after = session.report_retention.plan(report_id, context)
            if after != current:
                raise Conflict("Report family changed.", code="REPORT_RETENTION_PLAN_CHANGED")
            return after

    def retire(self, report_id, body, context):
        digest = retention_request_hash(report_id, body)
        with self.state.read(context) as session:
            replay = session.report_retention.operation(
                context.idempotency_key, digest, context, missing_ok=True
            )
            if replay:
                return replay
            before = session.report_retention.plan(report_id, context)
        with self.publication.fence.hold([m.report_id for m in before.family]):
            # No blob I/O under SQLite writer. Admission rechecks this exact snapshot.
            for member in before.family:
                self.store.inventory(member.report_id, member.artifacts)
            with self.state.write(context) as session:
                return session.report_retention.admit(report_id, body, before, context)

    def resume(self, digest, context):
        with self.state.read(context) as session:
            status = session.report_retention.status(digest, context)
        if status.completed:
            return status
        with self.publication.fence.hold([m.report_id for m in status.admission.plan.family]):
            token = str(uuid4())
            with self.state.write(context) as session:
                if not session.report_retention.claim(digest, token, context):
                    return session.report_retention.status(digest, context)
                status = session.report_retention.status(digest, context)
            try:
                done = {
                    (item.report_id, item.artifact_kind)
                    for item in status.outcomes
                    if item.outcome != "failed"
                }
                for member in status.admission.plan.family:
                    for artifact in member.artifacts:
                        if (member.report_id, artifact.kind) in done:
                            continue
                        try:
                            outcome = self.store.purge(member.report_id, artifact)
                            code = None
                        except Exception as failure:
                            outcome = "failed"
                            code = (
                                failure.to_error_detail().code
                                if isinstance(failure, ContractViolation)
                                else "REPORT_OBJECT_PURGE_FAILED"
                            )
                        with self.state.write(context) as session:
                            status = session.report_retention.complete(
                                digest,
                                token,
                                member.report_id,
                                artifact.kind,
                                outcome,
                                code,
                                context,
                            )
                        if outcome == "failed":
                            return status
                return status
            finally:
                with self.state.write(context) as session:
                    session.report_retention.release(digest, token, context)

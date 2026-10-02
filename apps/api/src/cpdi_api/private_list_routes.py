"""Tenant-private list administration and case matching; list content never enters URLs.

Search text, CSV text and entry values travel in JSON bodies so they do not
appear in access logs, gateway URLs or browser history. Every route is private,
tenant scoped and closed to unknown query parameters.
"""

# ruff: noqa: B008
from fastapi import Depends, Query, Request
from starlette.concurrency import run_in_threadpool

from cpdi_api.security import require_idempotency
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    NotFound,
    Principal,
    canonical_json_hash,
)
from cpdi_contracts.private_list_retention import (
    PrivateListPurgePlan,
    PrivateListPurgeReceipt,
    PurgePrivateList,
)
from cpdi_contracts.private_lists import (
    AffectedCasePage,
    ChangePrivateList,
    CreatePrivateList,
    EditEntry,
    EntryHistory,
    EntryPage,
    EntrySearch,
    ExportFile,
    ExportRequest,
    ImportCommit,
    ImportOptions,
    ImportPreview,
    PrivateListCommandResult,
    PrivateListPage,
    PrivateListRevision,
    PrivateListVersionPage,
    RunPrivateLists,
)
from cpdi_contracts.workflows import WorkRevision


def register_private_list_routes(app, services, security):
    reader = security.require("private_list:read", resource_type="private_list")
    manager = security.require("private_list:manage", resource_type="private_list")
    screener = security.require("private_list:screen", resource_type="case")
    state = services.application_state

    def query(request, allowed=()):
        if set(request.query_params) - set(allowed) or len(
            request.query_params.multi_items()
        ) != len(request.query_params):
            raise ContractViolation("Unknown list query.", code="PRIVATE_LIST_QUERY_INVALID")

    def mutation(request, principal, key):
        return security.mutation_context(
            request, principal, key, purpose_code="private_list_administration"
        )

    def read(request, principal, method, *args, **kwargs):
        context = security.read_context(request, principal)
        with state.read(context) as session:
            return getattr(session.private_lists, method)(*args, context, **kwargs)

    def write(request, principal, key, method, *args):
        context = mutation(request, principal, key)
        with state.write(context) as session:
            return getattr(session.private_lists, method)(*args, context)

    @app.get(
        "/v1/private-lists/{list_id}/retention/plan",
        response_model=PrivateListPurgePlan,
        operation_id="private_lists.retention.plan",
    )
    def retention_plan(list_id: str, request: Request, principal: Principal = Depends(manager)):
        query(request)
        context = security.read_context(request, principal)
        with state.read(context) as session:
            return session.private_list_retention.plan(list_id, context)

    @app.get(
        "/v1/private-lists/{list_id}/retention/receipt",
        response_model=PrivateListPurgeReceipt,
        operation_id="private_lists.retention.receipt",
    )
    def retention_receipt(list_id: str, request: Request, principal: Principal = Depends(manager)):
        query(request)
        context = security.read_context(request, principal)
        with state.read(context) as session:
            return session.private_list_retention.receipt(list_id, context)

    @app.get(
        "/v1/private-list-purge-operations/{key}",
        response_model=PrivateListPurgeReceipt,
        operation_id="private_lists.retention.operation",
    )
    def retention_operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(manager),
    ):
        query(request, {"request_sha256"})
        context = security.read_context(request, principal)
        with state.read(context) as session:
            return session.private_list_retention.operation(key, request_sha256, context)

    @app.post(
        "/v1/private-lists/{list_id}/retention/purge",
        response_model=PrivateListPurgeReceipt,
        operation_id="private_lists.retention.purge",
    )
    def retention_purge(
        list_id: str,
        body: PurgePrivateList,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = mutation(request, principal, key)
        with state.write(context) as session:
            return session.private_list_retention.purge(list_id, body, context)

    @app.get("/v1/private-lists", response_model=PrivateListPage, operation_id="private_lists.list")
    def listing(
        request: Request,
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        query(request, {"cursor", "limit"})
        return read(request, principal, "list", after=cursor, limit=limit)

    @app.post(
        "/v1/private-lists",
        status_code=201,
        response_model=PrivateListCommandResult,
        operation_id="private_lists.create",
    )
    def create(
        body: CreatePrivateList,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        return write(request, principal, key, "create", body)

    @app.get(
        "/v1/private-list-operations/{key}",
        response_model=PrivateListCommandResult,
        operation_id="private_lists.operation",
    )
    def operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(manager),
    ):
        query(request, {"request_sha256"})
        return read(request, principal, "operation", key, request_sha256)

    @app.get(
        "/v1/private-lists/{list_id}",
        response_model=PrivateListRevision,
        operation_id="private_lists.get",
    )
    def get(
        list_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        principal: Principal = Depends(reader),
    ):
        query(request, {"revision"})
        return read(request, principal, "get", list_id, revision=revision)

    @app.post(
        "/v1/private-lists/{list_id}",
        response_model=PrivateListCommandResult,
        operation_id="private_lists.change",
    )
    def change(
        list_id: str,
        body: ChangePrivateList,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        return write(request, principal, key, "change", list_id, body)

    @app.get(
        "/v1/private-lists/{list_id}/history",
        response_model=PrivateListPage,
        operation_id="private_lists.history",
    )
    def history(
        list_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        query(request, {"before", "limit"})
        return read(request, principal, "history", list_id, before=before, limit=limit)

    @app.get(
        "/v1/private-lists/{list_id}/versions",
        response_model=PrivateListVersionPage,
        operation_id="private_lists.versions",
    )
    def versions(
        list_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        query(request, {"before", "limit"})
        return read(request, principal, "versions", list_id, before=before, limit=limit)

    @app.post(
        "/v1/private-lists/{list_id}/entries/search",
        response_model=EntryPage,
        operation_id="private_lists.entries.search",
    )
    def search(
        list_id: str, body: EntrySearch, request: Request, principal: Principal = Depends(reader)
    ):
        query(request)
        context = security.read_context(request, principal)
        with state.read(context) as session:
            return session.private_lists.search(list_id, body, context)

    @app.get(
        "/v1/private-lists/{list_id}/entries/{entry_id}/history",
        response_model=EntryHistory,
        operation_id="private_lists.entries.history",
    )
    def entry_history(
        list_id: str, entry_id: str, request: Request, principal: Principal = Depends(manager)
    ):
        query(request)
        return read(request, principal, "entry_history", list_id, entry_id)

    @app.post(
        "/v1/private-lists/{list_id}/entries",
        response_model=PrivateListCommandResult,
        operation_id="private_lists.entries.edit",
    )
    def edit(
        list_id: str,
        body: EditEntry,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        return write(request, principal, key, "edit", list_id, body)

    @app.post(
        "/v1/private-lists/{list_id}/imports/preview",
        response_model=ImportPreview,
        operation_id="private_lists.imports.preview",
    )
    def preview(
        list_id: str,
        body: ImportOptions,
        request: Request,
        principal: Principal = Depends(manager),
    ):
        query(request)
        context = security.read_context(request, principal)
        with state.read(context) as session:
            return session.private_lists.preview_import(list_id, body, context)

    @app.post(
        "/v1/private-lists/{list_id}/imports",
        status_code=201,
        response_model=PrivateListCommandResult,
        operation_id="private_lists.imports.commit",
    )
    def commit(
        list_id: str,
        body: ImportCommit,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        return write(request, principal, key, "commit_import", list_id, body)

    @app.post(
        "/v1/private-lists/{list_id}/exports",
        response_model=ExportFile,
        operation_id="private_lists.export",
    )
    def export(
        list_id: str,
        body: ExportRequest,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = mutation(request, principal, key)
        with state.write(context) as session:
            return session.private_lists.export(list_id, body.version, context)

    @app.get(
        "/v1/private-lists/{list_id}/affected-cases",
        response_model=AffectedCasePage,
        operation_id="private_lists.affected_cases",
    )
    def affected(
        list_id: str,
        request: Request,
        cursor: str = Query("", max_length=330),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        query(request, {"cursor", "limit"})
        return read(request, principal, "affected", list_id, cursor=cursor or None, limit=limit)

    @app.post(
        "/v1/workflows/{case_id}/private-lists",
        response_model=WorkRevision,
        operation_id="workflows.private_lists",
    )
    async def run(
        case_id: str,
        body: RunPrivateLists,
        request: Request,
        principal: Principal = Depends(screener),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="organization_due_diligence"
        )
        digest = canonical_json_hash(
            {"action": f"private-lists:{case_id}", "body": body.model_dump(mode="json")}
        )

        def resolve():
            with state.read(context) as session:
                return session.workflows.operation(key, digest, context), session.workflows.get(
                    case_id, context
                )

        replay, work = await run_in_threadpool(resolve)
        if replay is not None:
            return replay
        directory = [item for item in work.evidence if item.kind == "directory"]
        if work.kind != "relationship" or len(directory) != 1:
            raise ContractViolation(
                "Private lists need the selected relationship subject.",
                code="WORK_SCREENING_SCOPE_INVALID",
            )
        if services.company_directory is None:
            raise DependencyUnavailable("Directory unavailable.", code="COMPANY_DIRECTORY_DISABLED")
        try:
            # The full NIT stays transient: P05 verifies it against the retained
            # masked observation and persists only masked identifiers.
            candidate = await run_in_threadpool(
                services.company_directory.lookup_candidate, directory[0].source_identity
            )
        except NotFound:
            raise Conflict(
                "Refresh the selected directory observation before checking lists.",
                code="PRIVATE_LIST_SUBJECT_MISMATCH",
            ) from None
        subject = {
            "candidate_id": candidate["candidate_id"],
            "name": candidate["name"],
            "nit_base": candidate["nit_base"],
        }

        def persist():
            with state.write(context) as session:
                return session.workflow_private_lists.capture_private_lists(
                    case_id, body, subject, context
                )

        return await run_in_threadpool(persist)

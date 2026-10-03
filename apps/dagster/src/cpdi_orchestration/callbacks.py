"""Bounded signed client for the P20 private callback listener."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from cpdi_api import CallbackSigner
from cpdi_contracts import (
    AgentCompleteCallback,
    AgentRunId,
    DependencyUnavailable,
    ReportCompleteCallback,
    ReportFailCallback,
    ReportRunningCallback,
    canonical_json_dumps,
)
from cpdi_contracts.decision_expiry import DecisionExpiryRequest, DecisionExpiryResult
from cpdi_contracts.documents import (
    DocumentWorkPoll,
    DocumentWorkReceipt,
    DocumentWorkTicket,
    DocumentWorkTicketPage,
)
from cpdi_contracts.investigations import (
    InvestigationPoll,
    InvestigationTicket,
    InvestigationTicketPage,
    InvestigationTicketReceipt,
)
from cpdi_contracts.repeated_work import (
    ScheduledDispatchPage,
    ScheduledDispatchResult,
    ScheduledExecuteRequest,
    ScheduledPollRequest,
)
from cpdi_contracts.webhooks import HookPoll, HookReceipt, HookTicket, HookTicketPage
from cpdi_contracts.workspace import DraftPurgeRequest, DraftPurgeResult


class SignedReportStateCallbackClient:
    """Send only canonical, HMAC-bound callbacks to the private P20 listener."""

    def __init__(
        self,
        base_url: str,
        secret_file: Path,
        *,
        client: httpx.AsyncClient | None = None,
        attempts: int = 3,
        timeout_seconds: float = 10.0,
        sleeper: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        if attempts < 1 or attempts > 5:
            raise ValueError("CALLBACK_ATTEMPTS_INVALID")
        self._base_url = base_url.rstrip("/")
        parsed_base_url = httpx.URL(self._base_url)
        if (
            parsed_base_url.scheme not in {"http", "https"}
            or parsed_base_url.host not in {"127.0.0.1", "localhost", "api"}
            or parsed_base_url.query
            or parsed_base_url.fragment
        ):
            raise ValueError("CALLBACK_BASE_URL_NOT_PRIVATE")
        self._signer = CallbackSigner.from_file(secret_file)
        self._client = client
        self._attempts = attempts
        self._timeout = timeout_seconds
        self._sleeper = sleeper

    async def _send(self, path: str, payload: BaseModel, run_id: str) -> None:
        await self._request(path, payload, run_id)

    async def _request(
        self,
        path: str,
        payload: BaseModel,
        run_id: str,
        *,
        read_json: bool = False,
        timeout_seconds: float | None = None,
    ):
        body = (canonical_json_dumps(payload) + "\n").encode()
        signature = self._signer.sign(run_id, "POST", path, body)
        headers = {
            "Content-Type": "application/json",
            "X-CPDI-Internal-Signature": signature,
            "X-CPDI-Run-Id": run_id,
        }
        owned = self._client is None
        client = self._client or httpx.AsyncClient(timeout=self._timeout)
        try:
            for attempt in range(1, self._attempts + 1):
                try:
                    response = await client.post(
                        f"{self._base_url}{path}",
                        content=body,
                        headers=headers,
                        timeout=timeout_seconds or self._timeout,
                    )
                    if 200 <= response.status_code < 300:
                        if read_json:
                            if len(response.content) > 65536:
                                raise DependencyUnavailable(
                                    "Callback result exceeds limit.", code="CALLBACK_RESULT_INVALID"
                                )
                            return response.json()
                        return None
                    if response.status_code < 500 and response.status_code != 429:
                        raise DependencyUnavailable(
                            "Internal callback was rejected.", code="CALLBACK_REJECTED"
                        )
                except (httpx.TimeoutException, httpx.TransportError):
                    pass
                if attempt < self._attempts:
                    await self._sleeper(min(2 ** (attempt - 1), 4))
        finally:
            if owned:
                await client.aclose()
        raise DependencyUnavailable(
            "Internal callback could not be delivered.", code="CALLBACK_DELIVERY_FAILED"
        )

    async def repeated_due(
        self, payload: ScheduledPollRequest, run_id: str
    ) -> ScheduledDispatchPage:
        result = await self._request(
            "/internal/v1/repeated-work:due", payload, run_id, read_json=True
        )
        return ScheduledDispatchPage.model_validate(result)

    async def repeated_execute(
        self, payload: ScheduledExecuteRequest, run_id: str
    ) -> ScheduledDispatchResult:
        result = await self._request(
            "/internal/v1/repeated-work:execute",
            payload,
            run_id,
            read_json=True,
            timeout_seconds=180.0,
        )
        result = ScheduledDispatchResult.model_validate(result)
        if result.dispatch_id != payload.dispatch_id:
            raise DependencyUnavailable(
                "Scheduled callback scope mismatch.", code="CALLBACK_RESULT_INVALID"
            )
        return result

    async def webhook_due(self, payload: HookPoll, run_id: str) -> HookTicketPage:
        return HookTicketPage.model_validate(
            await self._request("/internal/v1/webhooks:due", payload, run_id, read_json=True)
        )

    async def webhook_execute(self, payload: HookTicket, run_id: str) -> HookReceipt:
        result = HookReceipt.model_validate(
            await self._request(
                "/internal/v1/webhooks:execute", payload, run_id, read_json=True, timeout_seconds=30
            )
        )
        if result.delivery_id != payload.delivery_id:
            raise DependencyUnavailable(
                "Webhook callback scope mismatch.", code="CALLBACK_RESULT_INVALID"
            )
        return result

    async def investigation_due(
        self, payload: InvestigationPoll, run_id: str
    ) -> InvestigationTicketPage:
        return InvestigationTicketPage.model_validate(
            await self._request("/internal/v1/investigations:due", payload, run_id, read_json=True)
        )

    async def investigation_execute(
        self, payload: InvestigationTicket, run_id: str
    ) -> InvestigationTicketReceipt:
        # The longest approved step is bounded well below this transport deadline.
        result = InvestigationTicketReceipt.model_validate(
            await self._request(
                "/internal/v1/investigations:execute",
                payload,
                run_id,
                read_json=True,
                timeout_seconds=180.0,
            )
        )
        if (result.run_id, result.step_id) != (payload.run_id, payload.step_id):
            raise DependencyUnavailable(
                "Investigation callback scope mismatch.", code="CALLBACK_RESULT_INVALID"
            )
        return result

    async def draft_purge(self, payload: DraftPurgeRequest, run_id: str) -> DraftPurgeResult:
        return DraftPurgeResult.model_validate(
            await self._request("/internal/v1/drafts:purge", payload, run_id, read_json=True)
        )

    async def decision_expiry(
        self, payload: DecisionExpiryRequest, run_id: str
    ) -> DecisionExpiryResult:
        # Up to 100 short per-case transactions run inside this one bounded callback.
        return DecisionExpiryResult.model_validate(
            await self._request(
                "/internal/v1/decisions:expire",
                payload,
                run_id,
                read_json=True,
                timeout_seconds=120.0,
            )
        )

    async def document_due(self, payload: DocumentWorkPoll, run_id: str) -> DocumentWorkTicketPage:
        return DocumentWorkTicketPage.model_validate(
            await self._request("/internal/v1/documents:due", payload, run_id, read_json=True)
        )

    async def document_execute(
        self, payload: DocumentWorkTicket, run_id: str
    ) -> DocumentWorkReceipt:
        result = DocumentWorkReceipt.model_validate(
            await self._request(
                "/internal/v1/documents:execute",
                payload,
                run_id,
                read_json=True,
                timeout_seconds=180,
            )
        )
        if (result.subject_id, result.step) != (payload.subject_id, payload.step):
            raise DependencyUnavailable(
                "Document callback scope mismatch.", code="CALLBACK_RESULT_INVALID"
            )
        return result

    async def mark_running(self, payload: ReportRunningCallback, context: Any) -> None:
        del context
        await self._send(
            f"/internal/v1/reports/{payload.report_id}:running",
            payload,
            payload.dagster_run_id,
        )

    async def complete(self, payload: ReportCompleteCallback, context: Any) -> None:
        del context
        await self._send(
            f"/internal/v1/reports/{payload.result.report_id}:complete",
            payload,
            payload.dagster_run_id,
        )

    async def fail(self, payload: ReportFailCallback, context: Any) -> None:
        del context
        await self._send(
            f"/internal/v1/reports/{payload.report_id}:fail",
            payload,
            payload.dagster_run_id,
        )

    async def complete_agent(
        self,
        agent_run_id: AgentRunId,
        payload: AgentCompleteCallback,
        dagster_run_id: str,
    ) -> None:
        await self._send(
            f"/internal/v1/agent-runs/{agent_run_id}:complete", payload, dagster_run_id
        )


__all__ = ["SignedReportStateCallbackClient"]

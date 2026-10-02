"""Exact exported contract observations and explicit user planning hypotheses.

The rule never interprets a status as legal validity, an announced renewal or an
open offer window. Source proof is separate from private case/planning context.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cpdi_contracts.canonical import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.opportunities import BuyerObservation, observation_id

DATASET = "jbjy-vk9h"
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_PRIVATE_BYTES = 1024 * 1024
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
ProofId = Annotated[str, Field(pattern=r"^cr-[a-f0-9]{64}$")]
Identifier = Annotated[str, Field(min_length=1, max_length=160)]
LOCAL_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?$")
LIMITATIONS = [
    "Hipótesis de planificación sin confirmar; no anuncia renovación ni licitación abierta.",
    "La publicación consultada puede no reflejar las últimas modificaciones en SECOP.",
    "El estado se conserva literalmente; no se interpreta vigencia ni elegibilidad.",
    "Fecha y horizonte son supuestos del usuario; comparación por días, sin plazo legal.",
    "Revisar el contrato oficial, sus modificaciones y futuros avisos antes de perseguirlo.",
]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def aware(value: str) -> str:
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("RENEWAL_TIMESTAMP_INVALID")
    return value


class ContractIdentity(Closed):
    source_row_id: Annotated[str, Field(min_length=1, max_length=150)]
    record_id: Annotated[str, Field(min_length=1, max_length=300)]
    buyer_identifier: Annotated[str, Field(min_length=1, max_length=500)]
    buyer_name: Annotated[str, Field(min_length=1, max_length=500)]

    @field_validator("source_row_id", "record_id", "buyer_identifier", "buyer_name")
    @classmethod
    def literal_identity(cls, value: str) -> str:
        if not value.strip() or any(
            ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value
        ):
            raise ValueError("RENEWAL_IDENTITY_INVALID")
        return value

    @classmethod
    def from_row(cls, row: BuyerObservation) -> Self:
        return cls.model_validate({name: getattr(row, name) for name in cls.model_fields})


class SourceResponse(Closed):
    url: str
    status: Literal[200]
    retrieved_at: str
    body_sha256: Digest
    size_bytes: Annotated[int, Field(strict=True, gt=0, le=MAX_SOURCE_BYTES)]

    _time = field_validator("retrieved_at")(aware)


class ContractRevalidation(Closed):
    schema_version: Literal["contract-revalidation/1"] = "contract-revalidation/1"
    proof_id: ProofId
    dataset_id: Literal["jbjy-vk9h"] = DATASET
    identity: ContractIdentity
    row: BuyerObservation
    row_sha256: Digest
    source_updated_at: str
    source_revision: Annotated[str, Field(pattern=r"^[0-9]{1,20}$")]
    schema_sha256: Digest
    query_sha256: Digest
    responses: Annotated[list[SourceResponse], Field(min_length=3, max_length=3)]

    _time = field_validator("source_updated_at")(aware)

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            ContractIdentity.from_row(self.row) != self.identity
            or self.row.observation_id != observation_id(DATASET, self.identity.source_row_id)
            or self.row_sha256 != canonical_json_hash(self.row.model_dump(mode="json"))
        ):
            raise ValueError("RENEWAL_PROOF_ROW_INVALID")
        for index, response in enumerate(self.responses):
            endpoint = "resource" if index == 1 else "api/views"
            if response.url != f"https://www.datos.gov.co/{endpoint}/{DATASET}.json":
                raise ValueError("RENEWAL_PROOF_SOURCE_INVALID")
        raw = self.model_dump(mode="json", exclude={"proof_id"})
        if self.proof_id != "cr-" + canonical_json_hash(raw):
            raise ValueError("RENEWAL_PROOF_HASH_INVALID")
        return self


class RenewalSelection(Closed):
    expected_revision: Annotated[int, Field(strict=True, ge=1)]
    work_sha256: Digest
    evidence_id: Identifier
    evidence_sha256: Digest
    observation_id: Annotated[str, Field(pattern=r"^bo-[a-f0-9]{64}$")]


class RenewalReviewRequest(Closed):
    selection: RenewalSelection
    planning_date: date
    horizon_days: Annotated[int, Field(strict=True, ge=1, le=3660)]

    @field_validator("planning_date", mode="before")
    @classmethod
    def calendar_input(cls, value):
        if type(value) is date:
            return value
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("RENEWAL_RULE_INPUT_INVALID")
        return value


class SaveRenewalReview(RenewalReviewRequest):
    proof_id: ProofId
    preview_sha256: Digest
    rationale: Annotated[str, Field(min_length=1, max_length=4000)]

    @field_validator("rationale")
    @classmethod
    def reason(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("RENEWAL_RATIONALE_REQUIRED")
        return value


class RenewalEvaluation(Closed):
    rule: Literal["contract-renewal-review/1"] = "contract-renewal-review/1"
    outcome: Literal["review_potential_renewal", "outside_planning_window", "insufficient_evidence"]
    reason: Literal[
        "end_in_window",
        "end_before_window",
        "end_after_window",
        "end_missing",
        "end_invalid",
        "signature_missing",
        "signature_invalid",
        "status_missing",
        "end_before_signature",
    ]
    end_calendar_date: date | None
    signature_calendar_date: date | None
    days_to_published_end: int | None
    opening: Literal["not_established"] = "not_established"
    renewal: Literal["unconfirmed"] = "unconfirmed"


def _calendar(value: str | None) -> date | None:
    if not value or not LOCAL_TIMESTAMP.fullmatch(value):
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        return None


def evaluate_renewal(
    row: BuyerObservation, planning_date: date, horizon_days: int
) -> RenewalEvaluation:
    if (
        type(planning_date) is not date
        or type(horizon_days) is not int
        or not 1 <= horizon_days <= 3660
    ):
        raise ValueError("RENEWAL_RULE_INPUT_INVALID")
    end = _calendar(row.end_date)
    signature = _calendar(row.reference_date)
    reason = None
    if not row.end_date:
        reason = "end_missing"
    elif end is None:
        reason = "end_invalid"
    elif not row.reference_date:
        reason = "signature_missing"
    elif signature is None:
        reason = "signature_invalid"
    elif not row.source_status or not row.source_status.strip():
        reason = "status_missing"
    elif end < signature:
        reason = "end_before_signature"

    days = (end - planning_date).days if reason is None else None
    outcome = "insufficient_evidence"
    if days is not None:
        if days < 0:
            reason = "end_before_window"
        elif days > horizon_days:
            reason = "end_after_window"
        else:
            reason = "end_in_window"
        outcome = (
            "review_potential_renewal" if reason == "end_in_window" else "outside_planning_window"
        )
    return RenewalEvaluation(
        outcome=outcome,
        reason=reason,
        end_calendar_date=end,
        signature_calendar_date=signature,
        days_to_published_end=days,
    )


class RenewalReviewPreview(Closed):
    schema_version: Literal["renewal-review-preview/1"] = "renewal-review-preview/1"
    tenant_id: Identifier
    principal_id: Identifier
    case_id: Identifier
    request: RenewalReviewRequest
    proof: ContractRevalidation
    evaluation: RenewalEvaluation
    limitations: Annotated[list[str], Field(min_length=1, max_length=10)]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (
            self.proof.row.observation_id != self.request.selection.observation_id
            or self.evaluation
            != evaluate_renewal(
                self.proof.row, self.request.planning_date, self.request.horizon_days
            )
            or self.limitations != LIMITATIONS
            or self.sha256 != canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"}))
            or len(canonical_json_dumps(self).encode()) > MAX_PRIVATE_BYTES
        ):
            raise ValueError("RENEWAL_PREVIEW_INTEGRITY_INVALID")
        return self

    @classmethod
    def build(cls, request, proof, *, tenant_id, principal_id, case_id):
        request = RenewalReviewRequest.model_validate(
            request.model_dump(mode="json")
            if isinstance(request, RenewalReviewRequest)
            else request
        )
        proof = ContractRevalidation.model_validate(
            proof.model_dump(mode="json") if isinstance(proof, ContractRevalidation) else proof
        )
        raw = {
            "schema_version": "renewal-review-preview/1",
            "tenant_id": tenant_id,
            "principal_id": principal_id,
            "case_id": case_id,
            "request": request.model_dump(mode="json"),
            "proof": proof.model_dump(mode="json"),
            "evaluation": evaluate_renewal(
                proof.row, request.planning_date, request.horizon_days
            ).model_dump(mode="json"),
            "limitations": LIMITATIONS,
        }
        return cls.model_validate({**raw, "sha256": canonical_json_hash(raw)})


class RenewalReview(Closed):
    schema_version: Literal["renewal-review/1"] = "renewal-review/1"
    preview: RenewalReviewPreview
    rationale: Annotated[str, Field(min_length=1, max_length=4000)]
    recorded_at: str
    sha256: Digest

    _time = field_validator("recorded_at")(aware)

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if not self.rationale.strip() or self.sha256 != canonical_json_hash(
            self.model_dump(mode="json", exclude={"sha256"})
        ):
            raise ValueError("RENEWAL_REVIEW_INTEGRITY_INVALID")
        return self

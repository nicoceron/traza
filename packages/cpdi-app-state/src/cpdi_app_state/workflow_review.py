"""Bounded four-eyes review over the current immutable policy cycle."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from cpdi_contracts import ContractViolation, IntegrityFailure, canonical_json_hash
from cpdi_contracts.workflows import WorkContent, WorkEvidence, WorkRevision

if TYPE_CHECKING:
    from cpdi_app_state.state import ApplicationRepositories

MAX_REVIEW_HISTORY = 1000


def review_material(content: WorkContent, evidence: list[WorkEvidence]) -> str:
    """Notes, task routing and decisions do not erase a previous preparation."""
    return canonical_json_hash(
        {
            "scope": content.scope.model_dump(mode="json"),
            **(
                {
                    "relationship_assertions": [
                        item.model_dump(mode="json") for item in content.relationship_assertions
                    ]
                }
                if content.relationship_assertions
                else {}
            ),
            "checks": [check.model_dump(mode="json") for check in content.checks],
            "evidence": [item.model_dump(mode="json") for item in evidence],
            **(
                {
                    "renewal_reviews": [
                        item.model_dump(mode="json") for item in content.renewal_reviews
                    ]
                }
                if content.renewal_reviews
                else {}
            ),
            **(
                {
                    "commercial_assessments": [
                        item.model_dump(mode="json") for item in content.commercial_assessments
                    ]
                }
                if content.commercial_assessments
                else {}
            ),
        }
    )


def material_preparers(repository: ApplicationRepositories, prior: WorkRevision) -> set[str]:
    """Return authors of scope/check/evidence changes since policy application.

    Caller has already resolved and authorized this case in the same transaction.
    No policy-cycle history may be silently omitted to grant approval.
    """
    rows = repository._db.execute(
        "SELECT * FROM work_revision WHERE tenant_id=? AND case_id=? AND revision<=? "
        "ORDER BY revision DESC LIMIT ?",
        (prior.tenant_id, prior.case_id, prior.revision, MAX_REVIEW_HISTORY),
    )
    preparers: set[str] = set()
    newer: WorkRevision | None = None
    scanned = 0
    for row in rows:
        scanned += 1
        try:
            work = WorkRevision.model_validate_json(row["payload_json"])
            if (work.tenant_id, work.case_id, work.revision, work.sha256, work.updated_by) != (
                row["tenant_id"],
                row["case_id"],
                row["revision"],
                row["sha256"],
                row["updated_by"],
            ):
                raise ValueError("WORK_BINDING_INVALID")
            if newer is None and work != prior:
                raise ValueError("WORK_REVIEW_HEAD_INVALID")
            if newer is not None:
                if newer.revision != work.revision + 1 or newer.previous_sha256 != work.sha256:
                    raise ValueError("WORK_CHAIN_INVALID")
                if review_material(newer.content, newer.evidence) != review_material(
                    work.content, work.evidence
                ):
                    preparers.add(newer.updated_by)
            if work.reopened_reason == "PUBLISHED_POLICY_APPLIED" or work.revision == 1:
                preparers.add(work.updated_by)
                return preparers
            newer = work
        except (ValidationError, ValueError, TypeError):
            raise IntegrityFailure(
                "Stored review history failed verification.", code="WORK_INTEGRITY_INVALID"
            ) from None
    if scanned == MAX_REVIEW_HISTORY:
        raise ContractViolation(
            "Review history exceeds the bounded independence check; reapply the policy.",
            code="WORK_REVIEW_HISTORY_LIMIT",
        )
    raise IntegrityFailure("Review history is incomplete.", code="WORK_INTEGRITY_INVALID")

"""Exact source-impact binding for retained DANE profile packs."""

from cpdi_contracts.profile_briefs import (
    PROFILE_SCHEMA_VERSION,
    PROFILE_SOURCE_IDENTITY,
    ProfileBrief,
)


def profile_evidence_bound(evidence, tenant_id):
    """Only a verified pack of this tenant is assessed; other market evidence is not."""

    if evidence.kind != "market" or evidence.payload.get("schema_version") != (
        PROFILE_SCHEMA_VERSION
    ):
        return False
    try:
        brief = ProfileBrief.model_validate(evidence.payload)
    except ValueError:
        return False  # Unknown private payload remains explicitly unassessed.
    return (
        brief.tenant_id == tenant_id
        and evidence.complete
        and evidence.source_identity == PROFILE_SOURCE_IDENTITY
        and evidence.source_revision == brief.sha256
        and evidence.evidence_id == f"profile-brief-{brief.sha256}"
    )

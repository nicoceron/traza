"""Only exact retained DANE packs belong to the profile serving capability."""

from cpdi_contracts.profile_briefs import ProfileBrief


def profile_evidence_bound(evidence, tenant_id):
    if evidence.kind != "market" or evidence.payload.get("schema_version") != "dane-profile-brief/1":
        return False
    try:
        brief = ProfileBrief.model_validate(evidence.payload)
    except (ValueError, StopIteration):
        return False
    return (
        brief.tenant_id == tenant_id
        and evidence.source_identity == "dane:dane-profile-brief/1"
        and evidence.source_revision == brief.sha256
        and evidence.evidence_id == f"profile-brief-{brief.sha256}"
        and evidence.complete
    )

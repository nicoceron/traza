"""Compose policy-selected refreshes using existing P05 workflow/list owners."""

from cpdi_app_state.private_lists import WorkflowPrivateListRepository
from cpdi_app_state.workflows import WorkflowRepository
from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.private_lists import PrivateListMatch
from cpdi_contracts.repeated_work import RefreshResult, SnapshotCollection
from cpdi_contracts.workflow_policy import refresh_sources


def selected_scope(work):
    public, private = refresh_sources(work)
    subjects = [item for item in work.evidence if item.kind == "directory"]
    if work.kind != "relationship" or len(subjects) != 1 or (not public and not private):
        raise ContractViolation("No executable relationship scope.", code="REPEAT_REFRESH_SCOPE")
    if len(set(public)) != len(public) or not set(public) <= {"OFAC_SDN", "UN_SECURITY_COUNCIL"}:
        raise ContractViolation("Unsupported public source scope.", code="REPEAT_REFRESH_SCOPE")
    name = subjects[0].payload.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ContractViolation("Selected subject has no usable name.", code="REPEAT_REFRESH_SCOPE")
    return public, private, subjects[0]


def compose(repository, prior, public_evidence, subject, context, receipt_key):
    public, private, selected = selected_scope(prior)
    if [item.payload.get("check", {}).get("source_id") for item in public_evidence] != public:
        raise ContractViolation("Refresh sources changed.", code="REPEAT_RESULT_SCOPE")
    if any(
        item.payload.get("subject_id") != selected.source_identity
        or item.payload.get("subject_name") != selected.payload.get("name")
        or item.source_identity != f"{selected.source_identity}:{source}"
        for item, source in zip(public_evidence, public, strict=True)
    ):
        raise ContractViolation("Refresh subject changed.", code="REPEAT_RESULT_SCOPE")
    work = WorkflowRepository(repository)
    content, evidence, reopened = prior.content, prior.evidence, None
    if public:
        content, evidence, reopened = work.compose_screening(prior, public_evidence)
    if private:
        content, evidence, list_reopened = WorkflowPrivateListRepository(
            repository
        ).compose_private_lists(prior, subject, context, content=content, evidence=evidence)
        reopened = list_reopened or reopened
    digest = canonical_json_hash(
        {"action": f"repeat-refresh:{prior.case_id}", "body": {"expected_revision": prior.revision}}
    )
    return work._append(
        prior.case_id,
        prior.kind,
        prior.title,
        content,
        evidence,
        digest,
        context,
        prior,
        reopened,
        receipt_key=receipt_key,
    )


def result(work, *, legacy=False):
    public, private, subject = selected_scope(work)
    if legacy:
        private = []
    retained = {item.source_identity: item for item in work.evidence}
    collections, checked_at, reused, source_calls = [], [], not private, 0
    for source in public:
        identity = f"{subject.source_identity}:{source}"
        item = retained.get(identity)
        if item is None or item.kind != "screening":
            raise ContractViolation("Refresh evidence missing.", code="REPEAT_RESULT_SCOPE")
        check = item.payload["check"]
        records = {}
        for candidate in check["candidates"]:
            records.setdefault(candidate["listing_id"], []).append(candidate)
        collections.append(
            SnapshotCollection(
                source_identity=identity,
                comparison_key=canonical_json_hash(
                    {
                        "subject": item.payload["subject_id"],
                        "name": item.payload["subject_name"],
                        "source": check["source_id"],
                        "normalization": check["normalization_version"],
                        "not_checked": sorted(check["not_checked"]),
                        "aliases_complete": check["aliases_complete"],
                    }
                ),
                revision=item.source_revision,
                complete=item.complete,
                accepted=check["status"] in {"matched", "no_name_candidate"},
                records={
                    key: canonical_json_hash(sorted(rows, key=canonical_json_hash))
                    for key, rows in records.items()
                },
            )
        )
        checked_at.append(item.observed_at)
        reused &= check["cache_status"] == "reused"
        source_calls += check["cache_status"] == "fetched"
    for source in private:
        identity = f"{subject.source_identity}:{source}"
        item = retained.get(identity)
        if item is None or item.kind != "private_list":
            raise ContractViolation("Refresh list evidence missing.", code="REPEAT_RESULT_SCOPE")
        match = PrivateListMatch.model_validate(item.payload)
        collections.append(
            SnapshotCollection(
                source_identity=identity,
                comparison_key=canonical_json_hash(
                    {
                        "kind": "private_list",
                        "tenant": work.tenant_id,
                        "subject": match.subject.model_dump(mode="json"),
                        "list": source,
                        "purpose": match.list.purpose_code,
                        "normalization": match.normalization,
                        "not_checked": sorted(match.not_checked),
                    }
                ),
                revision=item.source_revision,
                # Exclusion by validity is not deletion from the customer's list.
                complete=item.complete and match.list.expired_entries_excluded == 0,
                accepted=match.status != "unavailable",
                records={
                    candidate.entry_id: canonical_json_hash(candidate)
                    for candidate in match.candidates
                },
            )
        )
        checked_at.append(item.observed_at)
    return RefreshResult(
        case_id=work.case_id,
        case_revision=work.revision,
        observed_at=max(checked_at),
        policy_version=work.content.scope.policy_version,
        collections=collections,
        shared_reuse=reused,
        source_calls=source_calls,
    )

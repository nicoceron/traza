"""Published-policy bindings and time-aware gaps for retained workflow evidence."""

from datetime import datetime, timedelta

from cpdi_contracts.policy import PolicyRevision


def policy_binding(policy: PolicyRevision) -> str:
    return f"{policy.policy_id}@{policy.revision}:{policy.sha256}"


def pinned_policy(evidence) -> PolicyRevision | None:
    policies = [item for item in evidence if item.kind == "policy"]
    if not policies:
        return None
    if len(policies) != 1:
        raise ValueError("WORK_POLICY_MULTIPLE")
    policy = PolicyRevision.model_validate(policies[0].payload)
    if policy.status != "published":
        raise ValueError("WORK_POLICY_NOT_PUBLISHED")
    return policy


def refresh_sources(work) -> tuple[list[str], list[str]]:
    """Executable source IDs from the exact retained policy, never today's draft."""
    policy = pinned_policy(work.evidence)
    if policy is None:
        return ["OFAC_SDN", "UN_SECURITY_COUNCIL"], []
    selected = [rule for rule in policy.content.checks if rule.requirement != "not_applicable"]
    return (
        [rule.source_id for rule in selected if rule.collection == "existing_reader"],
        [rule.source_id for rule in selected if rule.collection == "private_list"],
    )


def rule_observation(rule, item) -> bool:
    """Only the rule's own producer observation can satisfy a connected policy check."""
    if rule.collection == "existing_reader":
        return (
            item.kind == "screening"
            and item.payload.get("check", {}).get("source_id") == rule.source_id
        )
    if rule.collection == "private_list":
        return (
            item.kind == "private_list"
            and item.payload.get("list", {}).get("list_id") == rule.source_id
        )
    return False


def policy_gaps(content, evidence, now: datetime) -> list[str]:
    """Freshness uses producer observation times, never editable review dates."""
    policy = pinned_policy(evidence)
    if policy is None:
        return []
    checks = {check.check_id: check for check in content.checks}
    observations = {item.evidence_id: item for item in evidence}
    gaps = []
    for rule in policy.content.checks:
        if rule.requirement != "required":
            continue
        check = checks.get(rule.check_id)
        observed = (
            [observations[key] for key in check.evidence_ids if key in observations]
            if check
            else []
        )
        # A receipt string alone is not source evidence. Manual collection remains
        # outstanding until an independently retained observation is supplied.
        matching = [item for item in observed if rule_observation(rule, item)]
        if not matching or any(
            not item.complete
            or item.observed_at > now
            or item.observed_at + timedelta(hours=rule.freshness_hours) <= now
            for item in matching
        ):
            gaps.append(f"POLICY_EVIDENCE_REQUIRED:{rule.check_id}")
    return gaps

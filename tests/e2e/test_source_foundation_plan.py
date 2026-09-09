import pytest
from releases.native_stack_r1.source_foundation_plan import assignments, next_action


def resource(identity):
    return {
        "source_identity": identity,
        "source_system_id": "source-family",
        "catalog_record_sha256": "a" * 64,
        "resource_kind": "dataset",
        "structure_status": "historical_bound",
        "current_revision_verified": False,
    }


def test_exact_deterministic_bounded_assignments_not_repeated_downloads():
    resources = [resource(str(i)) for i in range(130)]
    plan = assignments(resources)
    assert [row["resource_count"] for row in plan] == [64, 64, 2]
    assert plan == assignments(reversed(resources))
    assert len({m["source_identity"] for b in plan for m in b["members"]}) == 130
    assert all(b["phase"] == "check_revision_then_reuse_or_refresh_profile" for b in plan)
    assert all(b["execution_status"] == "not_started" for b in plan)
    assert all(b["limits"]["concurrent_requests_per_host"] == 1 for b in plan)


def test_revision_changes_assignment_identity_and_no_duplicate_members():
    first = assignments([resource("a")])[0]
    second = assignments([resource("a") | {"catalog_record_sha256": "b" * 64}])[0]
    assert first["assignment_id"] != second["assignment_id"]
    with pytest.raises(ValueError, match="DUPLICATE_RESOURCE"):
        assignments([resource("a"), resource("a")])
    with pytest.raises(ValueError, match="BATCH_SIZE"):
        assignments([resource("a")], batch_size=129)


def test_existing_content_unknown_schema_and_metadata_have_different_tasks():
    assert next_action(resource("a")) == "check_revision_then_reuse_or_refresh_profile"
    assert next_action(resource("a") | {"current_revision_verified": True}) == (
        "review_semantics_and_test_mapping"
    )
    assert next_action(resource("a") | {"structure_status": "missing"}) == "bounded_field_profile"
    assert next_action(resource("a") | {"resource_kind": "metadata_record"}) == (
        "resolve_distributions_and_scope"
    )
    assert next_action(resource("a") | {"access_status": "blocked"}) == "resolve_access_blocker"
    assert (
        next_action(resource("a") | {"resource_kind": "locator"})
        == "resolve_distributions_and_scope"
    )
    assert (
        next_action(
            resource("a")
            | {"supplemental_schema_summary": {"observed_sample_profile_observations": 1}}
        )
        == "inspect_retained_structure_then_validate_revision"
    )

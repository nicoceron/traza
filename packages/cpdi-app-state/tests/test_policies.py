"""Review-policy lifecycle using isolated tenant state; no real policy is seeded."""

import sqlite3

import pytest
from test_app_state import initialized_state, make_state, mutation, read

from cpdi_contracts import (
    Conflict,
    CreateApiClientRequest,
    Forbidden,
    NotFound,
    canonical_json_hash,
)
from cpdi_contracts.policy import PolicyContent, PublishPolicy, UpdatePolicyDraft, preview_policy


def content(**overrides):
    return PolicyContent.model_validate(
        {
            "name": "Isolated test policy",
            "purpose": "Isolated supplier review test",
            "subject_type": "legal_entity",
            "jurisdiction": "Colombia",
            "change_reason": "Initial test rule",
            "checks": [
                {
                    "check_id": "source-OFAC_SDN",
                    "source_id": "OFAC_SDN",
                    "label": "Test list check",
                    "requirement": "required",
                    "collection": "existing_reader",
                    "freshness_hours": 24,
                    "rationale": "Isolated test requirement; not a legal rule",
                }
            ],
            **overrides,
        }
    )


def create(state, key="create-test"):
    context = mutation(key=key)
    with state.write(context) as session:
        return session.policies.create(content(), context)


def publish(state, draft, key="publish-test"):
    context = mutation(key=key)
    with state.write(context) as session:
        return session.policies.publish(
            draft.policy_id,
            PublishPolicy(
                expected_revision=draft.revision, content_sha256=canonical_json_hash(draft.content)
            ),
            context,
        )


def test_policy_save_publish_restart_history_and_old_publication(tmp_path):
    state = initialized_state(tmp_path)
    draft = create(state)
    published = publish(state, draft)
    context = mutation(key="revised-test")
    with state.write(context) as session:
        revised = session.policies.draft(
            draft.policy_id,
            UpdatePolicyDraft(
                expected_revision=2,
                content=content(
                    name="Revised test policy", change_reason="Changed for isolated test"
                ),
            ),
            context,
        )
    state = make_state(tmp_path)
    state.initialize()
    with state.read(read()) as session:
        assert session.policies.published(draft.policy_id, 2, read(), published.sha256) == published
        assert session.policies.list(read()).items == [published]
        assert session.policies.list(read(), published_only=False).items == [revised]
        assert [
            p.revision
            for p in session.policies.history(draft.policy_id, read(), published_only=False).items
        ] == [3, 2, 1]
        assert session.audit.verify_chain("tenant-a").status == "pass"
        with pytest.raises(NotFound):
            session.policies.published(draft.policy_id, 3, read())
    with state.read(read("tenant-b", "admin-b")) as session:
        with pytest.raises(NotFound):
            session.policies.published(draft.policy_id, 2, read("tenant-b", "admin-b"))


def test_policy_operation_replay_conflict_and_actor_scope(tmp_path):
    state = initialized_state(tmp_path)
    draft = create(state)
    assert create(state) == draft
    published = publish(state, draft)
    assert publish(state, draft) == published
    context = mutation(key="create-test")
    with state.write(context) as session:
        with pytest.raises(Conflict):
            session.policies.create(content(name="Different intent"), context)
    with state.read(read()) as session:
        expected = canonical_json_hash(
            {"action": "create", "body": content().model_dump(mode="json")}
        )
        assert session.policies.operation("create-test", expected, read()) == draft
        with pytest.raises(Conflict):
            session.policies.operation("create-test", "0" * 64, read())


def test_policy_publish_requires_exact_preview_and_current_draft(tmp_path):
    state = initialized_state(tmp_path)
    draft = create(state)
    context = mutation(key="invalid-test")
    with state.write(context) as session:
        with pytest.raises(Conflict):
            session.policies.publish(
                draft.policy_id,
                PublishPolicy(expected_revision=1, content_sha256="0" * 64),
                context,
            )
        # A caught failed command must not leave a revision or receipt.
        assert session.policies.get(draft.policy_id, context, published_only=False) == draft
    published = publish(state, draft)
    context = mutation(key="stale-test")
    with state.write(context) as session:
        with pytest.raises(Conflict):
            session.policies.draft(
                draft.policy_id, UpdatePolicyDraft(expected_revision=1, content=content()), context
            )
        with pytest.raises(Conflict):
            session.policies.publish(
                draft.policy_id,
                PublishPolicy(
                    expected_revision=2, content_sha256=canonical_json_hash(published.content)
                ),
                context,
            )


def test_policy_drafts_require_manage_permission_and_published_reads_are_tenant_scoped(tmp_path):
    state = initialized_state(tmp_path)
    published = publish(state, create(state))
    context = mutation(key="reader-test")
    with state.write(context) as session:
        viewer = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Test viewer", roles=["viewer"]
            ),
            context,
        )
    reader = read("tenant-a", viewer.client.api_client_id)
    with state.read(reader) as session:
        assert session.policies.get(published.policy_id, reader) == published
        with pytest.raises(Forbidden):
            session.policies.list(reader, published_only=False)
    writer = mutation("tenant-a", viewer.client.api_client_id, key="denied-test")
    with state.write(writer) as session:
        with pytest.raises(Forbidden):
            session.policies.create(content(), writer)


def test_policy_sql_history_and_operation_are_immutable(tmp_path):
    state = initialized_state(tmp_path)
    create(state)
    context = mutation(key="tamper-test")
    with state.write(context) as session:
        for statement in (
            "DELETE FROM review_policy_revision",
            "DELETE FROM review_policy_operation",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                session.policies._r._db.execute(statement)
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            session.policies._r._db.execute("UPDATE review_policy_revision SET status='published'")


def test_policy_test_is_configuration_only_and_does_not_approve_source():
    preview = preview_policy(content())
    assert preview.readers == ["OFAC_SDN"]
    assert preview.required_checks == ["source-OFAC_SDN"]
    assert "no ejecuta fuentes" in preview.limitations[0]
    for invalid in (
        {"independent_reviewer": False},
        {"checks": []},
        {
            "checks": [
                {**content().checks[0].model_dump(), "source_id": "PRIVATE_UNCONNECTED_SOURCE"}
            ]
        },
        {"checks": [{**content().checks[0].model_dump(), "freshness_hours": 0}]},
    ):
        with pytest.raises(ValueError):
            content(**invalid)


def test_policy_page_boundaries_and_replay_actor_are_explicit(tmp_path):
    state = initialized_state(tmp_path)
    saved = [create(state, key=f"policy-page-{i}") for i in range(3)]
    context = mutation(key="second-policy-manager")
    with state.write(context) as session:
        manager = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Another test author", roles=["workspace_admin"]
            ),
            context,
        )
    other = read("tenant-a", manager.client.api_client_id)
    with state.read(other) as session:
        digest = canonical_json_hash(
            {"action": "create", "body": content().model_dump(mode="json")}
        )
        with pytest.raises(Conflict):
            session.policies.operation("policy-page-0", digest, other)
    with state.read(read()) as session:
        first = session.policies.list(read(), published_only=False, limit=2)
        second = session.policies.list(
            read(), published_only=False, limit=2, after=first.next_cursor
        )
        assert first.items + second.items == saved
        assert second.next_cursor is None

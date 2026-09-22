"""Public API identity flows with isolated selected-source observations."""

from dataclasses import replace

from fastapi.testclient import TestClient
from test_policy_routes import manager_headers

from cpdi_api import create_app
from cpdi_contracts import NotFound


class Directory:
    def __init__(self):
        self.revision = "test-directory-v1"
        self.calls = []
        self.missing = False
        self.wrong_candidate = False

    def lookup_candidate(self, candidate_id):
        self.calls.append(candidate_id)
        if self.missing:
            raise NotFound("Selected source record is missing.")
        return {
            "candidate_id": "company-candidate-" + "f" * 64
            if self.wrong_candidate
            else candidate_id,
            "name": "Isolated test company " + candidate_id[-1],
            "revision_id": self.revision,
            "observed_at": "2026-09-22T00:00:00Z",
            "identifier_scheme": "NIT_CO_BASE",
            "identifier_masked": "******123",
            "source_ids": ["test-only:directory"],
            "evidence_page_sha256": ["e" * 64],
            "check_digit_status": "not_declared_by_source",
            "literal_name_conflict": True,
            "identity_status": "source_observation_not_canonical",
            "nit_base": "PRIVATE_INTERNAL_FIELD",
            "calculated_check_digit": "PRIVATE_INTERNAL_FIELD",
        }


def setup(bundle):
    directory = Directory()
    client = TestClient(
        create_app(bundle.settings, replace(bundle.services, company_directory=directory)),
        base_url="https://api.example.test",
    )
    return client, directory


def headers(bundle, key):
    return {**bundle.auth, "Idempotency-Key": key}


def create_work(client, bundle, symbol):
    principal = client.get("/v1/me", headers=bundle.auth).json()["principal_id"]
    response = client.post(
        "/v1/workflows",
        headers=headers(bundle, "identity-case-" + symbol),
        json={
            "kind": "relationship",
            "title": "Isolated identity " + symbol,
            "candidate_ids": ["company-candidate-" + symbol * 64],
            "content": {
                "owner": principal,
                "scope": {
                    "question": "Review identity",
                    "geography": "National",
                    "as_of": "2026-09-22",
                },
            },
        },
    )
    assert response.status_code == 201, response.text
    assert "PRIVATE_INTERNAL_FIELD" not in response.text
    return response.json()


def pointer(work):
    evidence = work["evidence"][0]
    return {
        "case_id": work["case_id"],
        "work_revision": work["revision"],
        "work_sha256": work["sha256"],
        "evidence_id": evidence["evidence_id"],
        "evidence_sha256": evidence["sha256"],
    }


def test_identity_api_create_reviewer_denial_versioned_decision_and_readback(api_bundle):
    client, _ = setup(api_bundle)
    subject, source = create_work(client, api_bundle, "a"), create_work(client, api_bundle, "b")
    request = {
        "subject": pointer(subject),
        "source": pointer(source),
        "purpose": "Test relationship identity",
        "rationale": "Compare the two retained observations",
    }
    created = client.post(
        "/v1/identity-mappings", json=request, headers=headers(api_bundle, "create-identity")
    )
    assert created.status_code == 201, created.text
    mapping = created.json()
    assert mapping["status"] == "unresolved" and not mapping["canonical_merge"]
    path = f"/v1/identity-mappings/{mapping['mapping_id']}"
    review = {
        "expected_revision": mapping["revision"],
        "expected_sha256": mapping["sha256"],
        "decision": "accepted",
        "rationale": "Explicit human comparison of retained evidence",
    }
    assert (
        client.post(
            path + "/review", json=review, headers=headers(api_bundle, "denied-review")
        ).status_code
        == 403
    )
    manager = manager_headers(api_bundle)
    reviewed = client.post(
        path + "/review", json=review, headers={**manager, "Idempotency-Key": "review-identity"}
    )
    assert reviewed.status_code == 200, reviewed.text
    assert not reviewed.json()["official_verification"]
    assert client.get(path, headers=api_bundle.auth).json()["record"] == reviewed.json()
    assert [
        item["status"]
        for item in client.get(path + "/history", headers=api_bundle.auth).json()["items"]
    ] == ["accepted", "unresolved"]
    assert (
        client.post(
            path + "/review", json=review, headers={**manager, "Idempotency-Key": "review-identity"}
        ).json()
        == reviewed.json()
    )
    assert (
        client.post(
            path + "/review",
            json=review,
            headers={**manager, "Idempotency-Key": "different-review"},
        ).status_code
        == 409
    )
    assert (
        client.get(
            "/v1/identity-mappings",
            params={"subject_case_id": subject["case_id"], "unknown": "denied"},
            headers=api_bundle.auth,
        ).status_code
        == 400
    )


def test_directory_api_refresh_replay_stale_identity_and_explicit_replacement(api_bundle):
    client, directory = setup(api_bundle)
    subject, source = create_work(client, api_bundle, "a"), create_work(client, api_bundle, "b")
    body = {
        "subject": pointer(subject),
        "source": pointer(source),
        "purpose": "Test source revision",
        "rationale": "Retained observation comparison",
    }
    mapping = client.post(
        "/v1/identity-mappings", json=body, headers=headers(api_bundle, "mapping-before-refresh")
    ).json()
    path = f"/v1/workflows/{source['case_id']}/directory"
    directory.revision = "test-directory-v2"
    refreshed = client.post(
        path,
        json={"expected_revision": source["revision"]},
        headers=headers(api_bundle, "refresh-selected-directory"),
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["reopened_reason"] == "DIRECTORY_OBSERVATION_CHANGED"
    calls = len(directory.calls)
    assert (
        client.post(
            path,
            json={"expected_revision": source["revision"]},
            headers=headers(api_bundle, "refresh-selected-directory"),
        ).json()
        == refreshed.json()
    )
    assert len(directory.calls) == calls
    mapping_path = f"/v1/identity-mappings/{mapping['mapping_id']}"
    assert client.get(mapping_path, headers=api_bundle.auth).json()["effective_state"] == "stale"
    replaced = client.post(
        mapping_path + "/observations",
        json={
            **body,
            "source": pointer(refreshed.json()),
            "expected_revision": mapping["revision"],
            "expected_sha256": mapping["sha256"],
        },
        headers=headers(api_bundle, "replace-reviewed-observations"),
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["status"] == "unresolved"
    assert client.get(mapping_path, headers=api_bundle.auth).json()["source_current"] is True
    assert (
        client.get(mapping_path + "?revision=1", headers=api_bundle.auth).json()["record"]
        == mapping
    )


def test_directory_api_missing_or_wrong_candidate_never_guesses_replacement(api_bundle):
    client, directory = setup(api_bundle)
    work = create_work(client, api_bundle, "a")
    path = f"/v1/workflows/{work['case_id']}/directory"
    directory.missing = True
    assert (
        client.post(
            path,
            json={"expected_revision": work["revision"]},
            headers=headers(api_bundle, "missing-directory-candidate"),
        ).status_code
        == 404
    )
    directory.missing, directory.wrong_candidate = False, True
    assert (
        client.post(
            path,
            json={"expected_revision": work["revision"]},
            headers=headers(api_bundle, "wrong-directory-candidate"),
        ).status_code
        == 400
    )
    assert client.get(f"/v1/workflows/{work['case_id']}", headers=api_bundle.auth).json() == work

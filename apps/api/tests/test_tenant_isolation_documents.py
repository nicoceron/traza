"""Private upload bytes, extracted values and declared ownership use real P05 authority."""

import hashlib

from document_support import ClamdTestServer, pdf_bytes
from fastapi.testclient import TestClient
from tenant_isolation_support import (
    ORIGIN,
    assert_refused,
    credentials,
    private_rows,
    read_pair,
    work,
    write_pair,
)
from test_document_routes import documents_bundle, drain, make_case, upload

from cpdi_api.document_scanner import ClamdScanner, ClamdSettings
from cpdi_contracts import canonical_json_hash

__all__ = ["documents_bundle"]


def test_document_bytes_extraction_correction_ownership_and_receipts(documents_bundle):
    with ClamdTestServer() as clamd:
        env = documents_bundle(
            scanner=ClamdScanner(ClamdSettings(host="127.0.0.1", port=clamd.port))
        )
        owner = credentials(env.bundle, "tenant-a", "admin-a")
        foreign = credentials(env.bundle, "tenant-b", "admin-b")
        reviewer = credentials(env.bundle, "tenant-a", "admin-a")
        case = make_case(env)
        other = work(env.bundle)
        with (
            TestClient(env.public, base_url=ORIGIN) as client,
            TestClient(env.internal, base_url="http://127.0.0.1:8001") as internal,
        ):
            client.isolation_state = env.state
            assert client.get(f"/v1/workflows/{other.case_id}", headers=foreign).status_code == 200
            data = pdf_bytes(["private-canary-tenant-a retained document text"])
            before = private_rows(env.state)
            denied = upload(client, foreign, case.case_id, data, key="foreign-upload")
            assert_refused(denied, "documents.upload")
            assert private_rows(env.state) == before and env.store.objects == {}
            uploaded = upload(client, owner, case.case_id, data, key="owner-upload")
            assert uploaded.status_code == 201, uploaded.text
            document_id = uploaded.json()["document"]["document_id"]
            drain(env, internal)
            base = f"/v1/documents/{document_id}"
            for operation_id, path, params in (
                ("documents.get", base, None),
                ("documents.history", base + "/history", None),
                ("documents.list", "/v1/documents", {"case_id": case.case_id}),
                ("documents.page", base + "/pages/1", None),
                ("documents.content", base + "/content", None),
            ):
                result = read_pair(client, operation_id, path, owner, foreign, params=params)
                if operation_id == "documents.content":
                    assert result.content == data
                    assert result.headers["cache-control"] == "no-store, private"
            doc = client.get(base, headers=owner).json()["document"]
            text = client.get(base + "/pages/1", headers=owner).json()["text"]
            replacement = dict(
                document_id=document_id,
                document_revision=doc["revision"],
                document_sha256=doc["sha256"],
                page_number=1,
                method="text_layer_span",
                start=0,
                end=6,
                quote=text[:6],
                label="Private value",
                value="private-canary-tenant-a",
                value_kind="text",
                request_field_id=None,
            )
            extraction = write_pair(
                client,
                "extractions.record",
                "/v1/extractions",
                owner,
                foreign,
                body=replacement,
                status=201,
            ).json()["extraction"]
            extraction_id = extraction["extraction_id"]
            path = f"/v1/extractions/{extraction_id}"
            corrected_body = dict(
                expected_revision=extraction["revision"],
                expected_sha256=extraction["sha256"],
                replacement={**replacement, "value": "private-canary-tenant-a corrected"},
                reason="Correct isolated transcription only.",
            )
            corrected = write_pair(
                client,
                "extractions.correct",
                path + "/correct",
                owner,
                foreign,
                body=corrected_body,
                key="isolation-correction",
            ).json()["extraction"]
            for operation_id, url, params in (
                ("extractions.get", path, None),
                ("extractions.get", path, {"revision": 1}),
                ("extractions.history", path + "/history", None),
                ("extractions.list", "/v1/extractions", {"case_id": case.case_id}),
                (
                    "documents.operation",
                    "/v1/document-operations/isolation-correction",
                    {
                        "request_sha256": canonical_json_hash(
                            {
                                "action": f"extraction.correct:{extraction_id}",
                                "body": corrected_body,
                            }
                        )
                    },
                ),
            ):
                read_pair(client, operation_id, url, owner, foreign, params=params)
            write_pair(
                client,
                "extractions.review",
                path + "/review",
                reviewer,
                foreign,
                body={
                    "expected_revision": corrected["revision"],
                    "review": "accepted",
                    "corroboration": "not_corroborated",
                    "links": [],
                    "rationale": "Reviewed private transcription; no source authenticity claim.",
                },
            )
            content = {
                "subject_name": "private-canary-tenant-a",
                "as_of": "2026-08-27",
                "provenance": "customer_record",
                "source": {
                    "kind": "citation_only",
                    "citation": "Isolated declaration fixture only",
                },
                "table": {
                    "parties": [
                        {
                            "party_id": "holder",
                            "kind": "entity",
                            "name": "Private holder",
                            "chain_complete": False,
                        }
                    ],
                    "holdings": [
                        {
                            "holder": "holder",
                            "directness": "direct",
                            "measure": "economic",
                            "percentage": "50",
                        }
                    ],
                },
            }
            declaration = write_pair(
                client,
                "ownership.create",
                "/v1/ownership",
                owner,
                foreign,
                body={"case_id": case.case_id, "content": content},
                status=201,
            ).json()
            ownership_id = declaration["declaration_id"]
            path = f"/v1/ownership/{ownership_id}"
            for operation_id, url, params in (
                ("ownership.get", path, None),
                ("ownership.history", path + "/history", None),
                ("ownership.list", "/v1/ownership", {"case_id": case.case_id}),
            ):
                read_pair(client, operation_id, url, owner, foreign, params=params)
            revised = write_pair(
                client,
                "ownership.revise",
                path + "/revise",
                owner,
                foreign,
                body={"expected_revision": 1, "content": {**content, "notes": "Private revision"}},
            ).json()
            write_pair(
                client,
                "ownership.review",
                path + "/review",
                reviewer,
                foreign,
                body={
                    "expected_revision": revised["revision"],
                    "review": "accepted",
                    "corroboration": "not_corroborated",
                    "links": [],
                    "rationale": "Isolated declared ownership review only.",
                },
            )
            assert (
                hashlib.sha256(env.store.objects[doc["object"]["key"]]).hexdigest()
                == doc["object"]["sha256"]
            )
            current = client.get(base, headers=owner).json()["document"]
            write_pair(
                client,
                "documents.delete",
                base + "/delete",
                owner,
                foreign,
                body={
                    "expected_revision": current["revision"],
                    "reason": "Isolated fixture deletion",
                    "confirm_document_id": document_id,
                },
            )


def test_rescan_unavailable_document_requires_owning_tenant(documents_bundle):
    env = documents_bundle()
    owner = credentials(env.bundle, "tenant-a", "admin-a")
    foreign = credentials(env.bundle, "tenant-b", "admin-b")
    case = make_case(env)
    work(env.bundle)
    with TestClient(env.public, base_url=ORIGIN) as client:
        client.isolation_state = env.state
        saved = upload(client, owner, case.case_id, pdf_bytes(["private-canary-tenant-a"]))
        assert saved.status_code == 201, saved.text
        document = saved.json()["document"]
        assert document["quarantine"] == "scan_unavailable"
    with ClamdTestServer() as clamd:
        configured = documents_bundle(
            scanner=ClamdScanner(ClamdSettings(host="127.0.0.1", port=clamd.port)), store=env.store
        )
        with TestClient(configured.public, base_url=ORIGIN) as client:
            client.isolation_state = env.state
            write_pair(
                client,
                "documents.rescan",
                f"/v1/documents/{document['document_id']}/rescan",
                owner,
                foreign,
                body={"expected_revision": document["revision"]},
            )

"""Synthetic SECOP II responses for the company procurement join.

Clearly labeled test fixtures, not production data: one invented nine-digit base
NIT, invented provider codes and contracts. The fetcher answers exactly the
closed P09 requests and records them; any other URL or query fails the test.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from cpdi_contracts import HashRef, HttpObservation
from cpdi_ingest import FetchedResponse
from cpdi_source_socrata import COMPANY_PROCUREMENT_SCHEMA, company_procurement as source

SYNTHETIC_NIT = "900111222"
STAMP = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
CANDIDATE_ID = "company-candidate-" + "c" * 64
DIRECTORY_REVISION = "d" * 64


def synthetic_candidate(**changes) -> dict:
    """The directory's internal selected-candidate shape, including its base NIT."""
    return {
        "candidate_id": CANDIDATE_ID,
        "name": "SYNTHETIC PROCUREMENT FIXTURE SAS",
        "identifier_masked": "******222",
        "identifier_scheme": "NIT_CO_BASE",
        "check_digit": None,
        "check_digit_status": "not_declared_by_source",
        "source_ids": ["www.datos.gov.co:6cat-2gcs"],
        "source_years": [2024],
        "source_revision_ids": [DIRECTORY_REVISION],
        "evidence_page_sha256": ["e" * 64],
        "observation_count": 1,
        "literal_name_conflict": False,
        "match_method": "selected_candidate",
        "identity_status": "source_observation_not_canonical",
        "nit_base": SYNTHETIC_NIT,
        "calculated_check_digit": "1",
        "revision_id": DIRECTORY_REVISION,
        "observed_at": "2026-09-08T00:00:00+00:00",
        **changes,
    }


def _contract(row_id, code, signed, value, contract_id=None):
    return {
        "source_row_id": f"row-{row_id}",
        "id_contrato": contract_id or f"CO1.PCCNTR.SYN{row_id}",
        "codigo_proveedor": code,
        "nit_entidad": "899999001",
        "nombre_entidad": "SYNTHETIC PUBLIC BUYER",
        "fecha_de_firma": f"{signed}T00:00:00.000",
        "valor_del_contrato": value,
        "estado_contrato": "Activo",
    }


class ProcurementSource:
    """Two invented provider accounts; one registered mid-cohort (2025-06-01)."""

    def __init__(self, *, shared_code: bool = False, no_codes: bool = False):
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.revisions = {"qmzu-gj57": [1790000000, 1790000000], "jbjy-vk9h": [1790000100] * 2}
        self.registry = (
            []
            if no_codes
            else [
                {
                    "source_row_id": "row-p1",
                    "nit": "900.111.222",
                    "codigo": "70001",
                    "fecha_creacion": "2020-03-01T00:00:00.000",
                },
                {
                    "source_row_id": "row-p2",
                    "nit": SYNTHETIC_NIT,
                    "codigo": "70002",
                    "fecha_creacion": "2025-06-01T00:00:00.000",
                },
                {"source_row_id": "row-p3", "nit": SYNTHETIC_NIT, "codigo": None},
            ]
        )
        self.reverse = [
            {"source_row_id": "row-p1", "nit": "900.111.222", "codigo": "70001"},
            {"source_row_id": "row-p2", "nit": SYNTHETIC_NIT, "codigo": "70002"},
        ]
        if shared_code:
            self.reverse.append({"source_row_id": "row-x", "nit": "800999888", "codigo": "70002"})
        self.contracts = [
            _contract("1001", "70001", "2025-02-10", "1500000.50"),
            _contract("1002", "70001", "2025-08-01", "2500000"),
            _contract("2001", "70002", "2025-03-01", "100"),
            _contract("2002", "70002", "2025-07-15", "900"),
        ]

    def _metadata(self, dataset: str) -> dict:
        identity = f"www.datos.gov.co:{dataset}"
        seen = sum(1 for url, _ in self.calls if url.endswith(f"/api/views/{dataset}.json"))
        return {
            "id": dataset,
            "licenseId": "CC_40_BY_SA",
            "rowsUpdatedAt": self.revisions[dataset][min(seen - 1, 1)],
            "columns": [
                {"fieldName": "unrelated_column", "dataTypeName": "text"},
                *(
                    {"fieldName": field, "dataTypeName": kind}
                    for field, kind in COMPANY_PROCUREMENT_SCHEMA[identity].items()
                ),
            ],
            "owner": {"displayName": "METADATA_CONTACT_SENTINEL"},
        }

    def _groups(self, *, undated: bool) -> list[dict]:
        if undated:
            return [{"codigo_proveedor": "70001", "records": "1"}]
        result = []
        for code in ("70001", "70002"):
            rows = [row for row in self.contracts if row["codigo_proveedor"] == code]
            if rows:
                total = sum(float(row["valor_del_contrato"]) for row in rows)
                result.append(
                    {
                        "codigo_proveedor": code,
                        "records": str(len(rows)),
                        "contract_ids": str(len(rows)),
                        "distinct_contract_ids": str(len({row["id_contrato"] for row in rows})),
                        "value_count": str(len(rows)),
                        "value_sum": f"{total:.2f}",
                    }
                )
        return result

    def body_for(self, url: str, query: dict[str, str]) -> object:
        if url == source.REGISTRY_METADATA_URL:
            return self._metadata("qmzu-gj57")
        if url == source.CONTRACTS_METADATA_URL:
            return self._metadata("jbjy-vk9h")
        codes = ["70001", "70002"]
        expected = {
            (source.REGISTRY_URL, json.dumps(source.registry_query(SYNTHETIC_NIT))): self.registry,
            (source.REGISTRY_URL, json.dumps(source.reverse_query(codes))): self.reverse,
            (
                source.CONTRACTS_URL,
                json.dumps(source.contract_groups_query(codes, 2025)),
            ): self._groups(undated=False),
            (source.CONTRACTS_URL, json.dumps(source.undated_groups_query(codes))): self._groups(
                undated=True
            ),
            (
                source.CONTRACTS_URL,
                json.dumps(source.contract_rows_query(codes, 2025)),
            ): self.contracts,
        }
        key = (url, json.dumps(list(query.items())))
        assert key in expected, "Only the closed company procurement requests are allowed"
        return expected[key]

    async def __call__(self, request, context, work):
        url = str(request.url)
        query = dict(request.query)
        assert len(query) == len(request.query), "Repeated SoQL parameters are not allowed"
        self.calls.append((url, query))
        body = json.dumps(self.body_for(url, query)).encode()
        target = work / "download.part"
        target.write_bytes(body)
        return FetchedResponse(
            request=request,
            observation=HttpObservation(
                request_url=request.url,
                final_url=request.url,
                content_signature=None,
                status_code=200,
                retrieved_at=STAMP,
                duration_ms=1,
                selected_headers={},
                redirect_chain=[],
            ),
            local_spool_path=target,
            sha256=HashRef(hex_digest=hashlib.sha256(body).hexdigest()),
            size_bytes=len(body),
            detected_content_type="application/json",
            classification="expected_data",
            warning_codes=[],
        )


class SyntheticDirectory:
    """Exactly one accepted candidate; other IDs are absent, never substituted."""

    def __init__(self, candidate: dict | None = None):
        self.candidate = candidate or synthetic_candidate()

    def discover(self, query, limit):
        raise AssertionError("Discovery is not part of the procurement route")

    def lookup_candidate(self, candidate_id):
        from cpdi_contracts import NotFound

        if candidate_id != self.candidate["candidate_id"]:
            raise NotFound("Directory candidate was not found.")
        return dict(self.candidate)

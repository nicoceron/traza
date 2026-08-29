from __future__ import annotations

import ast
import asyncio
import hashlib
import io
import json
import zipfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from cpdi_contracts import (
    DiscoveryRequest,
    HashRef,
    HttpObservation,
    ObjectKey,
    ObjectRef,
    RawArtifactManifest,
    SourceAsset,
    SourcePureDependencies,
)
from cpdi_source_nada import (
    NADA_SOURCE_DESCRIPTOR,
    NADA_SOURCE_SYSTEM_ID,
    NADA_TABLE_CONTRACTS,
    NadaAccessClassifier,
    NadaDiscoverer,
    NadaIntakeValidationError,
    NadaInterpreter,
    NadaPackageDescriptor,
    NadaPackageInventory,
    NadaSnapshotPlanner,
    load_geih_2026_descriptor,
    nada_study_identity,
    normalize_variables,
    plan_local_intake,
    split_nada_study_identity,
    validate_local_package,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "sources" / "nada"


class FixtureClock:
    def now_utc(self) -> datetime:
        return datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class FixtureIds:
    def new_uuid(self) -> str:
        return "00000000-0000-0000-0000-000000000010"


def deps() -> SourcePureDependencies:
    return SourcePureDependencies(
        clock=FixtureClock(), id_factory=FixtureIds(), canonicalize_url=lambda value: value
    )


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def geih_fixture() -> dict[str, Any]:
    return fixture("geih-2026-study.json")


def study_asset(name: str = "public-study.json") -> SourceAsset:
    metadata = fixture(name)
    idno = metadata["dataset"]["idno"]
    return SourceAsset(
        asset_id=f"asset-{idno.lower()}",
        source_system_id=NADA_SOURCE_SYSTEM_ID,
        external_id=nada_study_identity("microdatos.dane.gov.co", idno),
        canonical_url="https://microdatos.dane.gov.co/index.php/catalog/776",
        resource_kind="nada_study",
        title="Fixture study",
        access_class="METADATA_ONLY",
        materialization_tier=1,
        source_metadata={"literal": metadata},
    )


def raw_manifest(url: str, media_type: str, status: int = 200) -> RawArtifactManifest:
    body = ObjectRef(
        bucket="raw",
        key=ObjectKey("nada/body"),
        sha256=HashRef(hex_digest="3" * 64),
        size_bytes=100,
        content_type=media_type,
    )
    return RawArtifactManifest(
        source_system_id=NADA_SOURCE_SYSTEM_ID,
        asset_id="asset-study",
        revision_id="revision-nada",
        external_id="microdatos.dane.gov.co:study:COL-FIXTURE-2025",
        canonical_url="https://microdatos.dane.gov.co/index.php/catalog/1",
        access_class="METADATA_ONLY",
        retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
        source_updated_at=None,
        http=HttpObservation(
            request_url=url,
            final_url=url,
            status_code=status,
            retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
            duration_ms=10,
            selected_headers={},
            redirect_chain=[],
            content_signature=None,
        ),
        body=body,
        source_metadata=None,
        software={"cpdi-ingest": "0.1.0"},
        scan_run_id="scan",
        pipeline_run_id="pipeline",
    )


def test_descriptor_and_contracts() -> None:
    assert NADA_SOURCE_DESCRIPTOR.source_system_id == NADA_SOURCE_SYSTEM_ID
    assert len(NADA_TABLE_CONTRACTS) == 3
    assert {contract.zone for contract in NADA_TABLE_CONTRACTS} == {"bronze"}


def test_geih_fixture_models_current_study_metadata_materials_and_six_blocked_packages() -> None:
    descriptor = load_geih_2026_descriptor(geih_fixture())
    assert descriptor.numeric_id == 900
    assert descriptor.idno == "DANE-DIMPE-GEIH-2026"
    assert descriptor.metadata["producer"].endswith("DANE")
    assert len(descriptor.related_materials) == 7
    assert len(descriptor.monthly_packages) == 6
    assert [package.period for package in descriptor.monthly_packages] == [
        "2026-01",
        "2026-02",
        "2026-03",
        "2026-04",
        "2026-05",
        "2026-06",
    ]
    assert all(
        package.automated_retrieval_status == "blocked" for package in descriptor.monthly_packages
    )
    assert all(
        package.blocking_reason == "human_recaptcha_required"
        for package in descriptor.monthly_packages
    )
    assert all(
        package.official_url.startswith("https://microdatos.dane.gov.co/")
        for package in descriptor.monthly_packages
    )


def test_geih_fixture_rejects_any_claim_of_automated_package_success() -> None:
    payload = geih_fixture()
    payload["monthly_packages"][0]["automated_retrieval_status"] = "retrieved"
    with pytest.raises(NadaIntakeValidationError, match="must remain blocked") as error:
        load_geih_2026_descriptor(payload)
    assert error.value.code == "NADA_RECAPTCHA_BOUNDARY"


def _zip_bytes() -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("metadata/dictionary.txt", "variable,label\nOCCUPATION,Occupation\n")
    return stream.getvalue()


def _local_package_descriptor(*, expected_size: int | None = None) -> NadaPackageDescriptor:
    package = load_geih_2026_descriptor(geih_fixture()).monthly_packages[0]
    return replace(package, expected_size_bytes=expected_size)


def test_local_intake_hashes_zip_and_returns_bounded_source_provenance(tmp_path: Path) -> None:
    data = _zip_bytes()
    path = tmp_path / "Enero 2026.zip"
    path.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    descriptor = validate_local_package(
        _local_package_descriptor(expected_size=len(data)), path, expected
    )
    assert descriptor.size_bytes == len(data)
    assert descriptor.sha256.hex_digest == expected
    assert descriptor.hash_verification == "verified"
    assert descriptor.execution_mode == "local_only"
    assert descriptor.zip_valid
    assert descriptor.source_request.method == "GET"
    assert descriptor.source_request.max_response_bytes == 512 * 1024 * 1024
    assert descriptor.source_request.url.host == "microdatos.dane.gov.co"

    planned = plan_local_intake(_local_package_descriptor(expected_size=len(data)), path, expected)
    assert planned.sha256 == descriptor.sha256


def test_local_intake_without_expected_hash_is_explicitly_computed_only(tmp_path: Path) -> None:
    path = tmp_path / "Enero 2026.zip"
    path.write_bytes(_zip_bytes())
    descriptor = validate_local_package(_local_package_descriptor(), path)
    assert descriptor.hash_verification == "computed_only"
    assert len(descriptor.sha256.hex_digest) == 64


@pytest.mark.parametrize(
    ("filename", "expected_sha", "code"),
    [
        ("wrong.zip", None, "NADA_LOCAL_FILENAME_MISMATCH"),
        ("Enero 2026.zip", "0" * 64, "NADA_LOCAL_HASH_MISMATCH"),
        ("Enero 2026.zip", "not-a-sha", "NADA_LOCAL_HASH_FORMAT"),
    ],
)
def test_local_intake_rejects_filename_and_hash_mismatches(
    tmp_path: Path, filename: str, expected_sha: str | None, code: str
) -> None:
    path = tmp_path / filename
    path.write_bytes(_zip_bytes())
    with pytest.raises(NadaIntakeValidationError) as error:
        validate_local_package(_local_package_descriptor(), path, expected_sha)
    assert error.value.code == code


def test_local_intake_rejects_official_size_mismatch_and_non_zip(tmp_path: Path) -> None:
    path = tmp_path / "Enero 2026.zip"
    path.write_bytes(b"not a zip")
    with pytest.raises(NadaIntakeValidationError) as error:
        validate_local_package(_local_package_descriptor(expected_size=99), path)
    assert error.value.code == "NADA_LOCAL_SIZE_MISMATCH"

    valid_path = tmp_path / "Enero 2026.zip"
    valid_path.write_bytes(b"not a zip")
    with pytest.raises(NadaIntakeValidationError) as error:
        validate_local_package(_local_package_descriptor(), valid_path)
    assert error.value.code == "NADA_LOCAL_NOT_ZIP"


def test_local_intake_does_not_offer_a_network_success_path() -> None:
    package = load_geih_2026_descriptor(geih_fixture()).monthly_packages[0]
    assert package.automated_retrieval_status == "blocked"
    assert package.blocking_reason == "human_recaptcha_required"


def test_local_intake_requires_a_positive_size_bound(tmp_path: Path) -> None:
    path = tmp_path / "Enero 2026.zip"
    path.write_bytes(_zip_bytes())
    with pytest.raises(NadaIntakeValidationError) as error:
        validate_local_package(_local_package_descriptor(), path, max_package_bytes=0)
    assert error.value.code == "NADA_LOCAL_SIZE_BOUND"


def test_study_identity_round_trip() -> None:
    identity = nada_study_identity("microdatos.dane.gov.co", "DANE-DIMPE-SIPSA-P-2013-2024")
    assert split_nada_study_identity(identity) == (
        "microdatos.dane.gov.co",
        "DANE-DIMPE-SIPSA-P-2013-2024",
    )


def test_discovery_enumerates_collections_and_studies_without_html_layout() -> None:
    page = fixture("catalog-page.json")

    async def loader(_domain: str, _page: int, _page_size: int):
        return page

    discoverer = NadaDiscoverer(deps(), loader, page_size=100)
    request = DiscoveryRequest(
        source_system_id=NADA_SOURCE_SYSTEM_ID,
        seed="https://microdatos.dane.gov.co",
        scan_run_id="scan",
        max_items=100,
    )

    async def collect():
        return [batch async for batch in discoverer.discover(request)]

    batches = asyncio.run(collect())
    resources = batches[0].items
    assert batches[0].terminal
    assert [resource.resource_kind for resource in resources] == [
        "nada_collection",
        "nada_study",
        "nada_study",
    ]
    assert resources[1].parent_external_id.endswith(":collection:Agrop-Microdatos")
    assert resources[1].source_metadata["literal"] == page["result"]["rows"][0]
    assert resources[1].source_metadata["normalized"]["access_code"] == "direct"


@pytest.mark.parametrize(
    ("fixture_name", "expected_class", "allow_bytes"),
    [
        ("public-study.json", "PUBLIC", True),
        ("registered-study.json", "REGISTERED", False),
        ("licensed-study.json", "LICENSED", False),
        ("restricted-study.json", "CONTROLLED", False),
        ("contradictory-study.json", "RESTRICTED", False),
    ],
)
def test_access_classifier_is_conservative(
    fixture_name: str, expected_class: str, allow_bytes: bool
) -> None:
    decision = NadaAccessClassifier().classify({"literal": fixture(fixture_name)})
    assert decision.access_class == expected_class
    assert decision.allow_data_bytes is allow_bytes
    assert decision.allow_metadata
    assert decision.allow_package_inventory


def test_unknown_access_never_defaults_open() -> None:
    decision = NadaAccessClassifier().classify({"title": "No access statement"})
    assert decision.access_class == "METADATA_ONLY"
    assert decision.allow_data_bytes is False
    assert "NADA_ACCESS_UNKNOWN" in decision.rationale_codes


def test_contradictory_access_requires_review_and_uses_restrictive_signal() -> None:
    decision = NadaAccessClassifier().classify({"literal": fixture("contradictory-study.json")})
    assert decision.contradictory
    assert decision.access_class == "RESTRICTED"
    assert "NADA_ACCESS_CONTRADICTION" in decision.rationale_codes


def test_public_plan_fetches_metadata_inventory_and_explicit_distribution() -> None:
    plan = NadaSnapshotPlanner(deps()).plan_snapshot(study_asset(), None)
    ids = [part.part_id for part in plan.parts]
    assert ids[:5] == [
        "study-json",
        "export-json",
        "ddi-codebook",
        "data-file-inventory",
        "variables",
    ]
    assert "package-inventory" in ids
    assert "data-distribution-0000" in ids
    assert plan.mode == "full_snapshot"
    assert plan.access_class == "PUBLIC"
    assert all(
        "authorization" not in key.lower() for part in plan.parts for key in part.request.headers
    )


@pytest.mark.parametrize(
    "fixture_name",
    ["registered-study.json", "licensed-study.json", "restricted-study.json"],
)
def test_protected_plan_contains_no_data_request_without_authorization(
    fixture_name: str,
) -> None:
    plan = NadaSnapshotPlanner(deps()).plan_snapshot(study_asset(fixture_name), None)
    assert plan.mode == "metadata_only"
    assert all(part.role != "data" for part in plan.parts)
    assert "NADA_DATA_BYTES_BLOCKED_BY_ACCESS_POLICY" in plan.warnings


def test_external_authorization_can_enable_licensed_distribution_without_secret_value() -> None:
    planner = NadaSnapshotPlanner(deps(), authorization_resolver=lambda _asset, _decision: True)
    plan = planner.plan_snapshot(study_asset("licensed-study.json"), None)
    assert plan.mode == "on_demand"
    assert any(part.role == "data" for part in plan.parts)
    assert "NADA_EXTERNAL_AUTHORIZATION_APPROVED" in plan.warnings
    assert all(
        "token" not in value.lower()
        for part in plan.parts
        for value in part.request.headers.values()
    )


def test_contradictory_plan_never_leaks_data_bytes() -> None:
    plan = NadaSnapshotPlanner(deps()).plan_snapshot(study_asset("contradictory-study.json"), None)
    assert plan.access_class == "RESTRICTED"
    assert all(part.role != "data" for part in plan.parts)
    assert "NADA_ACCESS_CONTRADICTION_REVIEW_REQUIRED" in plan.warnings


def test_document_links_on_other_hosts_are_deferred_to_web_source() -> None:
    metadata = fixture("public-study.json")
    metadata["dataset"]["link_report"] = "https://example.org/report.pdf"
    custom = study_asset().model_copy(update={"source_metadata": {"literal": metadata}})
    plan = NadaSnapshotPlanner(deps()).plan_snapshot(custom, None)
    assert "NADA_EXTERNAL_REPORT_DEFERRED" in plan.warnings
    assert all(part.request.url.host == "microdatos.dane.gov.co" for part in plan.parts)


def test_collection_plan_uses_documented_collection_api() -> None:
    collection = SourceAsset(
        asset_id="asset-collection",
        source_system_id=NADA_SOURCE_SYSTEM_ID,
        external_id="microdatos.dane.gov.co:collection:Agrop-Microdatos",
        canonical_url="https://microdatos.dane.gov.co/index.php/catalog/Agrop-Microdatos",
        resource_kind="nada_collection",
        title="Agropecuario",
        access_class="METADATA_ONLY",
        materialization_tier=0,
        source_metadata={"normalized": {"repository_id": "Agrop-Microdatos"}},
    )
    plan = NadaSnapshotPlanner(deps()).plan_snapshot(collection, None)
    assert plan.parts[0].request.url.path.endswith("/api/catalog/collections/Agrop-Microdatos")


def test_package_inventory_validates_paths_hashes_and_permission() -> None:
    data = fixture("package-inventory.json")
    inventory = NadaPackageInventory.from_records(
        data["package_id"], data["members"], permitted=False, complete=data["complete"]
    )
    assert inventory.total_size_bytes == 3072
    assert len(inventory.members) == 2
    assert all(member.permitted is False for member in inventory.members)


@pytest.mark.parametrize("path", ["../secret.csv", "/absolute.csv", "a\\b.csv"])
def test_package_inventory_rejects_unsafe_members(path: str) -> None:
    with pytest.raises(ValueError, match="unsafe"):
        NadaPackageInventory.from_records(
            "bad", [{"path": path, "size_bytes": 1}], permitted=False, complete=False
        )


def test_variables_map_labels_universes_concepts_and_missing_values() -> None:
    variables = normalize_variables(fixture("variables.json")["variables"])
    assert len(variables) == 2
    assert variables[0].categories == (("1", "Fruta"), ("2", "Tubérculo"))
    assert variables[0].missing_values == ("99",)
    assert variables[0].universe == "Productos vendidos en mercados mayoristas"
    assert variables[0].concept == "Producto agropecuario"


def test_interpreter_routes_ddi_variables_pdf_and_data() -> None:
    interpreter = NadaInterpreter(deps())
    ddi = interpreter.interpret(
        raw_manifest(
            "https://microdatos.dane.gov.co/index.php/api/catalog/ddi/COL-X",
            "application/xml",
        )
    )
    assert ddi.distributions[0].role == "dictionary"
    assert ddi.parser_contract_ids == ["cpdi.nada.variable.v1"]
    pdf = interpreter.interpret(
        raw_manifest("https://microdatos.dane.gov.co/files/method.pdf", "application/pdf")
    )
    assert len(pdf.documents) == 1
    data = interpreter.interpret(
        raw_manifest(
            "https://microdatos.dane.gov.co/index.php/catalog/1/download/2/data.zip",
            "application/zip",
        )
    )
    assert data.distributions[0].role == "data"


def test_broken_link_fixture_is_explicit_and_optional() -> None:
    broken = fixture("broken-link.json")
    assert broken["status_code"] == 400
    assert broken["response"]["message"] == "IDNO-NOT-FOUND"
    assert broken["expected_required"] is False


def test_ddi_fixture_is_metadata_not_observation_data() -> None:
    text = (FIXTURES / "ddi-codebook.xml").read_text(encoding="utf-8")
    assert "<var " in text
    assert "<universe>" in text
    assert "<catValu>" in text
    assert "caseData" not in text


def test_package_imports_no_network_clients_or_wall_clock() -> None:
    root = ROOT / "packages" / "cpdi-source-nada" / "src"
    forbidden = {"httpx", "requests", "urllib.request", "aiohttp", "socket"}
    for path in root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        assert not imported & forbidden
        assert "datetime.now(" not in source

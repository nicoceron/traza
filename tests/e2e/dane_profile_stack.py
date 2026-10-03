"""The real retained DANE stack for integration tests: artifact, ontology and DIVIPOLA.

Nothing here is synthetic. The projection, reviewed source extensions and geography
reference are the checked-in release files; only the temporary paths are per test.
"""

from __future__ import annotations

import gzip
import json
import shutil
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from ops.runtime.source_operations import SourceOperationsIndex

from cpdi_contracts import ReadContext, canonical_json_dumps
from cpdi_contracts.profile_briefs import (
    PROJECTIONS,
    ProfileBrief,
    ProfileBriefRequest,
    ProfileSelection,
)
from cpdi_geography import (
    DaneMarketProfileProvider,
    DivipolaReferenceLoader,
    GeographyReferenceService,
    GeometryService,
)
from cpdi_lakehouse import SpatialRuntime

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "releases/native_stack_r1/data"
ARTIFACT = DATA / "dane-decision-backbone-2026-09-04.json.gz"
MAPPINGS = json.loads((DATA / "ontology-mappings.json").read_text())
FIXTURE = ROOT / "fixtures/geography/dane-profile-brief-pair.json"
TENANT, ACTOR = "test-tenant", "test-actor"


def payload() -> dict:
    """The artifact with every numeric token parsed exactly, for independent checks."""

    return json.loads(gzip.decompress(ARTIFACT.read_bytes()), parse_float=Decimal)


def references() -> GeographyReferenceService:
    bundle = DivipolaReferenceLoader().load_json(
        DATA / "geography/divipola-observed-2024-12-30.json"
    )
    return GeographyReferenceService(
        [bundle.version],
        list(bundle.units),
        identifiers=list(bundle.identifiers),
        boundary_fingerprints=dict(bundle.boundary_fingerprints),
    )


def index(geometry=None) -> SourceOperationsIndex:
    return SourceOperationsIndex(
        ontology_coverage=SimpleNamespace(mappings=MAPPINGS), dane_profiles=geometry
    )


def copied_artifact(directory: Path) -> Path:
    """An exact byte copy, so a test can replace the file the provider was built from."""

    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ARTIFACT.name
    shutil.copyfile(ARTIFACT, target)
    return target


def geometry(tmp_path: Path, artifact: Path = ARTIFACT) -> GeometryService:
    def unpublished(*_args, **_kwargs):
        raise AssertionError("profile capture never publishes geometry")

    return GeometryService(
        references(),
        SpatialRuntime(tmp_path / "spatial"),
        (),
        artifact_directory=tmp_path / "geography",
        publisher=unpublished,
        metrics=DaneMarketProfileProvider(artifact),
    )


def read_context():
    return ReadContext(
        trace_id="dane-profile-test",
        principal_id=ACTOR,
        tenant_id=TENANT,
        purpose_code="isolated_test",
    )


def request(service, ids, groups, *, title="Perfil retenido", question="Contexto económico"):
    """An explicit request bound to each territory's current reviewed descriptor."""

    contracts = index().profile_contracts()
    catalogs = [service.profile_catalog(item, None, contracts, read_context()) for item in ids]
    return ProfileBriefRequest(
        title=title,
        question=question,
        selections=[
            ProfileSelection(
                label="Territorio B" if position else "Territorio A",
                geography_id=catalog.geography.geography_id,
                as_of=None,
                catalog_sha256=catalog.sha256,
            )
            for position, catalog in enumerate(catalogs)
        ],
        groups=groups,
    )


def capture(service, body: ProfileBriefRequest) -> ProfileBrief:
    contracts = index().profile_contracts()
    snapshots = [
        service.profile_snapshot(selector, body.groups, contracts, read_context())
        for selector in body.selections
    ]
    return ProfileBrief.build(body, snapshots, TENANT, ACTOR)


def everything(catalog) -> list[dict]:
    """Every group, field, period and dimension a territory's descriptor offers."""

    return [
        {
            "projection_id": group.projection_id,
            "fields": list(PROJECTIONS[group.projection_id].fields),
            "periods": group.periods,
            "dimensions": [item.value for item in group.dimensions],
        }
        for group in catalog.groups
    ]


# Bogotá and Arauca: published, absent and national context in one reviewed pair.
FIXTURE_GROUPS = [
    {
        "projection_id": "profile-dane-department-gdp-v2",
        "fields": list(PROJECTIONS["profile-dane-department-gdp-v2"].fields),
        "periods": ["2005", "2024", "2025"],
        "dimensions": [],
    },
    {
        "projection_id": "profile-dane-department-gdp-activity-v1",
        "fields": ["current_price_cop_billions", "department_gdp_share_percent"],
        "periods": ["2025"],
        "dimensions": ["A", "C"],
    },
    {
        "projection_id": "profile-dane-department-population-v2",
        "fields": ["total_population", "urban_population", "rural_population"],
        "periods": ["2045", "2050"],
        "dimensions": [],
    },
    {
        "projection_id": "profile-dane-department-cenu-v2",
        "fields": ["business_unit_count", "business_units_per_1000_people"],
        "periods": ["2024"],
        "dimensions": [],
    },
    {
        "projection_id": "profile-dane-department-poverty-v1",
        "fields": ["monetary_poverty_percent", "gini"],
        "periods": ["2025"],
        "dimensions": [],
    },
    {
        "projection_id": "profile-dane-department-capital-ipc-v1",
        "fields": ["monthly_variation_percent"],
        "periods": ["2026-07"],
        "dimensions": [],
    },
    {
        "projection_id": "profile-dane-national-ipc-snapshot-v1",
        "fields": [
            "monthly_variation_percent",
            "year_to_date_variation_percent",
            "annual_variation_percent",
        ],
        "periods": ["2026-07"],
        "dimensions": [],
    },
    {
        "projection_id": "profile-dane-national-sipsa-pulse-v2",
        "fields": ["median_market_change_percent", "comparable_markets"],
        "periods": ["2025-12"],
        "dimensions": ["Papa criolla limpia", "Tomate Riogrande"],
    },
]


def fixture_brief(tmp_path: Path) -> ProfileBrief:
    service = geometry(tmp_path)
    body = request(
        service,
        ["geo-divipola-11", "geo-divipola-81"],
        FIXTURE_GROUPS,
        title="Bogotá y Arauca",
        question="Contexto económico retenido para priorizar visitas",
    )
    return capture(service, body)


def fixture_text(brief: ProfileBrief) -> str:
    return canonical_json_dumps(brief) + "\n"

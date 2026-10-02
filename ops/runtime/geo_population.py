"""P07 acquisition and P08 parsing for the reviewed SDP UPZ projection."""

import asyncio
import hashlib
import time
from pathlib import Path

from cpdi_contracts import (
    FetchRequest,
    IntegrityFailure,
    ObjectKey,
    ObjectMetadata,
    RunContext,
    TableContract,
)
from cpdi_geography import reviewed_population_rows
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_parsers import ParseService, default_parser_registry

FILE_LIMIT = 8 * 1024 * 1024
MEDIA_TYPE = "application/vnd.oasis.opendocument.spreadsheet"


def require(condition, code):
    if not condition:
        raise IntegrityFailure("Population table acquisition failed verification.", code=code)


def parse_population(path: Path, projection, scratch: Path, run_id: str):
    """Use the normal P03/P08 path; scratch artifacts are removed by refresh."""
    require(path.stat().st_size == projection.file_bytes, "GEO_POPULATION_FILE_CHANGED")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    require(digest == projection.file_sha256, "GEO_POPULATION_FILE_CHANGED")
    store = LocalFilesystemObjectStore(scratch / "objects")
    parser = ParseService(
        default_parser_registry(), store, quarantine_workspace=scratch / "quarantine"
    )
    reference = store.put_file(
        path, ObjectKey(f"sdp/{digest}.ods"), ObjectMetadata(content_type=MEDIA_TYPE)
    )
    artifact = parser.prepare(reference, scratch / "prepared")
    contract = TableContract(
        contract_id="geo-sdp-upz-population-2026",
        contract_version="1.0",
        zone="bronze",
        table_name="sdp_upz_population",
        owner_package_id="P14",
        columns=[],
        key_columns=[],
        partition_columns=[],
        write_mode="replace_snapshot",
        source_dependencies=[projection.file_url],
        quality_rule_ids=[],
    )
    plan = parser.plan(
        artifact,
        contract,
        {
            "selected_sheets": [projection.sheet],
            "parser_hint": "spreadsheet",
            "strict": True,
            "max_rows": projection.input_rows + 1,
            "batch_rows": 1000,
            "source_asset_id": "sdp-upz-population",
            "source_revision_id": digest,
        },
    )
    context = RunContext(
        trace_id=run_id,
        pipeline_run_id=run_id,
        package_id="P22",
        idempotency_key=run_id,
        requested_by="geo-city-refresh",
    )
    rows = []
    for parsed in parser.parse(artifact, plan, context):
        source_names = [
            (field.metadata or {}).get(b"cpdi:source_name", b"").decode()
            for field in parsed.batch.schema
        ]
        require(
            len(set(source_names)) == len(source_names) and "" not in source_names,
            "GEO_POPULATION_SCHEMA_CHANGED",
        )
        for row in parsed.batch.to_pylist():
            original = dict(zip(source_names, row.values(), strict=True))
            require(
                original.pop("__cpdi_sheet_name", None) == projection.sheet,
                "GEO_POPULATION_SHEET_CHANGED",
            )
            rows.append(original)
    state = parser.last_execution_state
    require(
        state is not None
        and state.rows_quarantined == 0
        and state.warning_codes == ["FORMULAS_USE_CACHED_VALUES"],
        "GEO_POPULATION_PARSE_WARNING",
    )
    return reviewed_population_rows(rows, projection)


async def fetch_population(http, projection, scratch: Path, run_id: str, deadline: float):
    require(time.monotonic() < deadline, "GEO_DEADLINE")
    context = RunContext(
        trace_id=run_id,
        pipeline_run_id=run_id,
        package_id="P22",
        idempotency_key=run_id,
        requested_by="geo-city-refresh",
    )
    fetch = http.fetch(
        FetchRequest(
            source_system_id="sdp-population-projections",
            asset_id="sdp-upz-population-2026",
            url=projection.file_url,
            query=[],
            host_policy_id="geo_sdp_open_data",
            max_response_bytes=FILE_LIMIT,
            expected_content_types=[MEDIA_TYPE],
            idempotency_key=run_id,
        ),
        context,
    )
    try:
        fetched = await asyncio.wait_for(fetch, timeout=max(0.001, deadline - time.monotonic()))
    except TimeoutError:
        raise IntegrityFailure(
            "Population acquisition deadline reached.", code="GEO_DEADLINE"
        ) from None
    try:
        require(
            fetched.observation.status_code == 200
            and fetched.classification == "expected_data"
            and not fetched.warning_codes,
            "GEO_POPULATION_HTTP_INVALID",
        )
        require(
            fetched.size_bytes <= FILE_LIMIT
            and fetched.size_bytes == projection.file_bytes
            and fetched.sha256.hex_digest == projection.file_sha256,
            "GEO_POPULATION_FILE_CHANGED",
        )
        selected = parse_population(fetched.local_spool_path, projection, scratch, run_id)
        require(time.monotonic() < deadline, "GEO_DEADLINE")
        return selected, fetched.sha256.hex_digest, fetched.size_bytes
    finally:
        fetched.local_spool_path.unlink(missing_ok=True)

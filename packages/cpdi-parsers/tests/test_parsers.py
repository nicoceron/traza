from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cpdi_contracts import (
    HashRef,
    IntegrityFailure,
    LocalArtifact,
    ObjectKey,
    ObjectMetadata,
    ParsedBatch,
    RunContext,
    TableContract,
    UnsupportedResource,
)
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_parsers import (
    ArchiveParser,
    GeoJsonArcGisParser,
    ParseService,
    PdfMetadataParser,
    SpatialFileParser,
    default_parser_registry,
    normalize_column_names,
)


def contract() -> TableContract:
    return TableContract(
        contract_id="contract-test",
        contract_version="1.0",
        zone="bronze",
        table_name="fixture_rows",
        owner_package_id="P08",
        columns=[],
        key_columns=[],
        partition_columns=[],
        write_mode="append",
        source_dependencies=["fixture"],
        quality_rule_ids=[],
    )


def context() -> RunContext:
    return RunContext(
        trace_id="trace-test",
        pipeline_run_id="pipeline-test",
        package_id="P08",
        idempotency_key="parser-run-0001",
        requested_by="pytest",
    )


def options(**updates: object) -> dict[str, object]:
    result: dict[str, object] = {
        "source_asset_id": "asset-test",
        "source_revision_id": "revision-test",
        "batch_rows": 1000,
    }
    result.update(updates)
    return result


def put(
    store: LocalFilesystemObjectStore,
    path: Path,
    *,
    media_type: str | None = None,
):
    return store.put_file(
        path,
        ObjectKey(f"fixtures/{path.name}"),
        ObjectMetadata(content_type=media_type),
    )


def service(tmp_path: Path):
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    parser_service = ParseService(
        default_parser_registry(),
        store,
        quarantine_workspace=tmp_path / "quarantine-work",
    )
    return store, parser_service


def prepared(
    tmp_path: Path,
    filename: str,
    payload: bytes,
    media_type: str | None = None,
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    store, parser_service = service(tmp_path)
    source = tmp_path / filename
    source.write_bytes(payload)
    artifact = parser_service.prepare(
        put(store, source, media_type=media_type), tmp_path / "prepared"
    )
    return store, parser_service, artifact


def test_column_normalization_is_stable_accent_aware_and_collision_safe() -> None:
    names, mappings = normalize_column_names(["Año", "Ano", " 123 valor ", "", "AÑO"])
    assert names == ["ano", "ano__2", "col_123_valor", "column", "ano__3"]
    assert [item.source_name for item in mappings] == ["Año", "Ano", " 123 valor ", "", "AÑO"]


def test_csv_is_streamed_in_bounded_batches_with_lineage_and_summary(tmp_path: Path) -> None:
    rows = ["Año,Ano"] + [f"{index},{index + 1}" for index in range(2505)]
    store, parser_service, artifact = prepared(
        tmp_path, "rows.csv", ("\n".join(rows) + "\n").encode(), "text/csv"
    )
    del store
    plan = parser_service.plan(artifact, contract(), options())
    emitted = list(parser_service.parse(artifact, plan, context()))

    assert [batch.batch.num_rows for batch in emitted] == [1000, 1000, 505]
    assert emitted[0].batch.schema.names == ["ano", "ano__2"]
    assert emitted[0].batch.schema.field(0).metadata[b"cpdi:source_name"] == "Año".encode()
    assert emitted[0].lineage.source_row_start == 0
    assert emitted[-1].lineage.source_row_end == 2504
    state = parser_service.last_execution_state
    assert state is not None
    assert state.rows_seen == state.rows_emitted == 2505
    assert state.warning_codes == ["COLUMN_NAME_COLLISION"]
    summary = parser_service.summarize(state)
    assert summary.table_contract_version == "1.0"
    assert summary.rows_emitted == 2505


def test_lenient_csv_reconciles_rejected_rows_without_retaining_values(tmp_path: Path) -> None:
    store, parser_service, artifact = prepared(
        tmp_path,
        "malformed.csv",
        b"a,b\n1,2\nonly-one\n3,4\n",
        "text/csv",
    )
    plan = parser_service.plan(artifact, contract(), options(strict=False))
    emitted = list(parser_service.parse(artifact, plan, context()))
    state = parser_service.last_execution_state

    assert sum(item.batch.num_rows for item in emitted) == 2
    assert state is not None
    assert state.rows_quarantined == 1
    assert state.rows_seen == state.rows_emitted + state.rows_quarantined
    assert state.warning_codes == ["MALFORMED_ROWS_QUARANTINED"]
    assert len(state.quarantine_objects) == 1
    with store.open_reader(state.quarantine_objects[0]) as reader:
        receipt = reader.read()
    assert b"only-one" not in receipt
    assert json.loads(receipt)["rows_quarantined"] == 1


@pytest.mark.parametrize(
    ("filename", "payload", "expected_rows"),
    [
        ("rows.ndjson", b'{"id":1,"name":"a"}\n{"id":2,"name":"b"}\n', 2),
        ("rows.json", b'[{"id":1,"name":"a"},{"id":2,"name":"b"}]', 2),
    ],
)
def test_json_and_ndjson_are_dispatched_and_parsed(
    tmp_path: Path, filename: str, payload: bytes, expected_rows: int
) -> None:
    _store, parser_service, artifact = prepared(tmp_path, filename, payload, "application/json")
    plan = parser_service.plan(artifact, contract(), options())
    emitted = list(parser_service.parse(artifact, plan, context()))
    assert sum(item.batch.num_rows for item in emitted) == expected_rows
    assert plan.format_options["parser_id"] == "json"


def test_parquet_preserves_types_and_respects_max_rows(tmp_path: Path) -> None:
    source = tmp_path / "rows.parquet"
    pq.write_table(
        pa.table({"Id": pa.array(range(2300), type=pa.int64())}), source, row_group_size=700
    )
    store, parser_service = service(tmp_path)
    artifact = parser_service.prepare(
        put(store, source, media_type="application/vnd.apache.parquet"), tmp_path / "prepared"
    )
    plan = parser_service.plan(artifact, contract(), options(max_rows=1500))
    emitted = list(parser_service.parse(artifact, plan, context()))

    assert sum(item.batch.num_rows for item in emitted) == 1500
    assert all(item.batch.num_rows <= 1000 for item in emitted)
    assert emitted[0].batch.schema.field("id").type == pa.int64()
    assert plan.format_options["parser_id"] == "parquet"


def _write_minimal_xlsx(path: Path) -> None:
    files = {
        "[Content_Types].xml": """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml"
 ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml"
 ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>""",
        "_rels/.rels": """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1"
 Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
 Target="xl/workbook.xml"/>
</Relationships>""",
        "xl/workbook.xml": """<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets><sheet name="Datos" sheetId="1" r:id="rId1"/></sheets></workbook>""",
        "xl/_rels/workbook.xml.rels": """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1"
 Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
 Target="worksheets/sheet1.xml"/>
</Relationships>""",
        "xl/worksheets/sheet1.xml": """<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
<row r="1"><c r="A1" t="inlineStr"><is><t>Nombre</t></is></c>
<c r="B1" t="inlineStr"><is><t>Valor</t></is></c></row>
<row r="2"><c r="A2" t="inlineStr"><is><t>Bogota</t></is></c><c r="B2"><f>1+1</f><v>2</v></c></row>
</sheetData></worksheet>""",
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)


def test_spreadsheet_inventory_selection_and_formula_warning(tmp_path: Path) -> None:
    source = tmp_path / "book.xlsx"
    _write_minimal_xlsx(source)
    store, parser_service = service(tmp_path)
    artifact = parser_service.prepare(
        put(
            store,
            source,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        tmp_path / "prepared",
    )
    selection = default_parser_registry().select(artifact)
    assert selection.parser_id == "spreadsheet"
    assert selection.inspection.sheet_names == ["Datos"]
    assert selection.inspection.warning_codes == ["FORMULAS_USE_CACHED_VALUES"]

    plan = parser_service.plan(artifact, contract(), options(selected_sheets=["Datos"]))
    emitted = list(parser_service.parse(artifact, plan, context()))
    assert emitted[0].batch.to_pydict()["valor"] == [2]
    assert emitted[0].batch.to_pydict()["cpdi_sheet_name"] == ["Datos"]
    assert parser_service.last_execution_state.warning_codes == ["FORMULAS_USE_CACHED_VALUES"]


def test_archive_inventory_rejects_traversal_and_extracts_only_selected_safe_members(
    tmp_path: Path,
) -> None:
    source = tmp_path / "package.zip"
    with zipfile.ZipFile(source, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("safe/data.csv", "id\n1\n")
        archive.writestr("../escape.txt", "bad")
        archive.writestr("bomb.txt", "0" * 100_000)
    _store, parser_service, artifact = prepared(
        tmp_path, source.name, source.read_bytes(), "application/zip"
    )
    parser = ArchiveParser()
    plan = parser_service.plan(
        artifact,
        contract(),
        options(
            parser_hint="archive",
            selected_members=["safe/data.csv"],
            max_compression_ratio=20,
        ),
    )
    inventory = parser.inventory(artifact, plan)
    by_name = {item.member_path: item for item in inventory}
    assert by_name["safe/data.csv"].safe
    assert by_name["../escape.txt"].rejection_code == "ARCHIVE_PATH_TRAVERSAL"
    assert by_name["bomb.txt"].rejection_code == "ARCHIVE_COMPRESSION_RATIO_EXCEEDED"

    extracted = parser.extract_selected(artifact, plan, tmp_path / "extracted")
    assert len(extracted) == 1
    assert extracted[0].read_text() == "id\n1\n"
    assert not (tmp_path / "escape.txt").exists()
    emitted = list(parser_service.parse(artifact, plan, context()))
    assert sum(item.batch.num_rows for item in emitted) == 3
    assert parser_service.last_execution_state.rows_quarantined == 2


def test_xml_html_and_geojson_have_explicit_semantics_and_entity_defense(tmp_path: Path) -> None:
    cases = [
        (
            "study.xml",
            b"<study><title>Encuesta</title><variable name='edad'>Edad</variable></study>",
            "xml-ddi",
            2,
        ),
        (
            "page.html",
            b"<!doctype html><html><title>Data</title><p>Public record</p></html>",
            "html-text",
            2,
        ),
        (
            "map.geojson",
            b'{"type":"FeatureCollection","features":[{"type":"Feature","properties":{"Depto":"11"},"geometry":{"type":"Point","coordinates":[-74,4]}}]}',
            "geojson-arcgis",
            1,
        ),
    ]
    for filename, payload, parser_id, expected in cases:
        case_path = tmp_path / parser_id
        case_path.mkdir()
        _store, parser_service, artifact = prepared(case_path, filename, payload)
        plan = parser_service.plan(artifact, contract(), options())
        emitted = list(parser_service.parse(artifact, plan, context()))
        assert plan.format_options["parser_id"] == parser_id
        assert sum(item.batch.num_rows for item in emitted) == expected

    malicious = b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><foo>&xxe;</foo>'
    entity_path = tmp_path / "entity"
    entity_path.mkdir()
    _store, parser_service, artifact = prepared(entity_path, "bad.xml", malicious)
    plan = parser_service.plan(artifact, contract(), options(parser_hint="xml-ddi"))
    with pytest.raises(UnsupportedResource, match="DTD or entities"):
        list(parser_service.parse(artifact, plan, context()))


def test_pdf_and_unknown_binary_are_explicitly_unsupported(tmp_path: Path) -> None:
    _store, parser_service, pdf = prepared(
        tmp_path / "pdf", "file.pdf", b"%PDF-1.7\nfixture", "application/pdf"
    )
    plan = parser_service.plan(pdf, contract(), options())
    assert plan.format_options["parser_id"] == "pdf-metadata-only"
    with pytest.raises(UnsupportedResource, match="metadata-searchable"):
        list(parser_service.parse(pdf, plan, context()))

    unknown_path = tmp_path / "unknown"
    unknown_path.mkdir()
    _store, parser_service, unknown = prepared(
        unknown_path, "file.bin", b"\x00\x01\x02\x03", "application/octet-stream"
    )
    with pytest.raises(UnsupportedResource, match="No registered parser"):
        parser_service.plan(unknown, contract(), options())


def test_spatial_file_handoff_is_explicit_and_contract_checked(tmp_path: Path) -> None:
    path = tmp_path / "fixture.gpkg"
    payload = b"SQLite format 3\x00" + b"\x00" * 100
    path.write_bytes(payload)
    artifact = LocalArtifact(
        object_ref={
            "bucket": "local",
            "key": "fixtures/fixture.gpkg",
            "sha256": {"hex_digest": hashlib.sha256(payload).hexdigest()},
            "size_bytes": len(payload),
        },
        local_path=path,
        filename=path.name,
        media_type="application/geopackage+sqlite3",
        size_bytes=len(payload),
        sha256=HashRef(hex_digest=hashlib.sha256(payload).hexdigest()),
    )
    plan = parser_plan_for_handoff(artifact)
    with pytest.raises(UnsupportedResource, match="P06 handoff"):
        list(SpatialFileParser().parse(artifact, plan))

    batch = pa.record_batch([pa.array([1])], names=["id"])
    parsed = ParsedBatch(
        contract=contract(),
        batch=batch,
        lineage={
            "source_asset_id": "asset-test",
            "source_revision_id": "revision-test",
            "source_file_key": "fixtures/fixture.gpkg",
            "source_row_start": 0,
            "source_row_end": 0,
            "parser_id": "spatial-file-handoff",
            "parser_version": "1.0.0",
            "pipeline_run_id": "pipeline-test",
        },
    )
    parser = SpatialFileParser(lambda _artifact, _plan: [parsed])
    assert list(parser.parse(artifact, plan)) == [parsed]


def parser_plan_for_handoff(artifact: LocalArtifact):
    store = LocalFilesystemObjectStore(artifact.local_path.parent / "objects")
    parser_service = ParseService(
        default_parser_registry(),
        store,
        quarantine_workspace=artifact.local_path.parent / "q",
    )
    return parser_service.plan(
        artifact,
        contract(),
        options(parser_hint="spatial-file-handoff"),
    ).model_copy(
        update={
            "format_options": {
                "parser_id": "spatial-file-handoff",
                "source_asset_id": "asset-test",
                "source_revision_id": "revision-test",
                "pipeline_run_id": "pipeline-test",
            }
        }
    )


def test_prepared_artifact_hash_tampering_is_rejected(tmp_path: Path) -> None:
    _store, parser_service, artifact = prepared(tmp_path, "rows.csv", b"id\n1\n", "text/csv")
    plan = parser_service.plan(artifact, contract(), options())
    artifact.local_path.write_bytes(b"tampered")
    with pytest.raises(IntegrityFailure, match="changed"):
        list(parser_service.parse(artifact, plan, context()))


def test_geojson_beats_generic_json_deterministically(tmp_path: Path) -> None:
    payload = b'{"type":"FeatureCollection","features":[]}'
    _store, _service, artifact = prepared(tmp_path, "data.json", payload, "application/json")
    selection = default_parser_registry().select(artifact)
    assert selection.parser_id == GeoJsonArcGisParser.parser_id
    assert selection.selection_reason == "media_signature"
    assert PdfMetadataParser.parser_id != selection.parser_id

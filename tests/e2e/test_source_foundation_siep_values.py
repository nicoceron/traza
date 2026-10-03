from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path

import pytest
from releases.native_stack_r1.source_foundation_siep_values import (
    END_PERIOD,
    LAST_N_OBSERVATIONS,
    MANIFEST_FILENAME,
    MAX_OBSERVATION_ROWS,
    MAX_RESPONSE_BYTES,
    START_PERIOD,
    _request,
    freeze_assignment,
    independent_validate,
    input_locator,
    load_official_codelist_cache,
    mapping_compatibility,
    parse_observation_body,
    resolve_input_locator,
)
from releases.native_stack_r1.source_foundation_verify import verify_component

ROOT = Path(__file__).parents[2]
FOUNDATION = ROOT / "releases/native_stack_r1/data/source-foundation"
MAPPING = FOUNDATION / "siep-mapping/dataflow-mapping-candidates.jsonl.gz"
CACHE = FOUNDATION / "siep-mapping/official-codelist-metadata-cache.json"
HELD_VALUES = FOUNDATION / "siep-values"
MESSAGE = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message"
GENERIC = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/data/generic"
COMMON = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common"


def _assignment(tmp_path: Path) -> dict[str, object]:
    return freeze_assignment(MAPPING, CACHE, tmp_path / "assignment.json", overwrite=True)


def _flow(tmp_path: Path) -> dict[str, object]:
    assignment = _assignment(tmp_path)
    return next(flow for flow in assignment["flows"] if "M_DEUE_EA_CIIU" in flow["source_identity"])


def test_input_locators_name_the_same_retained_file_in_any_checkout(tmp_path: Path) -> None:
    root = tmp_path / "checkout"
    retained = "releases/native_stack_r1/data/source-foundation/siep-mapping/cache.json"
    cache = root / retained
    cache.parent.mkdir(parents=True)
    cache.write_text("{}", encoding="utf-8")

    assert input_locator(cache, root=root) == retained
    assert resolve_input_locator(retained, root=root) == cache
    # Artifacts frozen on another machine carry its checkout path; only the
    # data-release tail names the file, and it resolves inside this checkout.
    foreign = f"/elsewhere/other-checkout/{retained}"
    assert resolve_input_locator(foreign, root=root) == cache

    fixture = tmp_path / "fixture" / "cache.json"
    assert input_locator(fixture, root=root) == fixture.resolve().as_posix()
    assert resolve_input_locator(fixture.as_posix(), root=root) == fixture
    output = root / "releases/native_stack_r1/data/source-foundation/siep-values"
    assert resolve_input_locator("assignment.json", base=output, root=root) == (
        output / "assignment.json"
    )


@pytest.mark.retained_data("source-foundation")
def test_mapping_refresh_requires_identical_frozen_contract(tmp_path):
    assignment = _assignment(tmp_path)
    assert mapping_compatibility(assignment)["mapping_changed"] is False
    historical = copy.deepcopy(assignment)
    historical["mapping_sha256"] = "a" * 64
    receipt = mapping_compatibility(historical)
    assert receipt["mapping_changed"] is True
    assert receipt["original_mapping_sha256"] == "a" * 64
    assert receipt["all_selected_flow_contracts_identical"] is True
    historical["flows"][0]["time_field_key"] = "WRONG"
    with pytest.raises(ValueError, match="SIEP_VALUES_MAPPING_CONTRACT_CHANGED:flows"):
        mapping_compatibility(historical)


def _payload(flow: dict[str, object], *, count: int = 3, wrong_dataflow: bool = False) -> bytes:
    key_codes = {item["field_id"]: item["code"] for item in flow["key_codes"]}
    dataflow = flow["dataflow_reference"]
    dataflow_id = "WRONG" if wrong_dataflow else dataflow["id"]
    values = []
    for ordinal in range(count):
        values.append(
            "<generic:Obs>"
            f'<generic:ObsDimension value="{2024 - ordinal}"/>'
            f'<generic:ObsValue value="{100 + ordinal}"/>'
            '<generic:Attributes><generic:Value id="OBS_STATUS" value="A"/>'
            '<generic:Value id="UNIT_MEASURE" value="PT"/></generic:Attributes>'
            "</generic:Obs>"
        )
    return (
        f'<message:GenericData xmlns:message="{MESSAGE}" xmlns:generic="{GENERIC}">'
        "<message:Header>"
        f'<message:Structure structureID="DANE_{dataflow_id}_1_0">'
        f'<common:StructureUsage xmlns:common="{COMMON}">'
        f'<Ref agencyID="DANE" id="{dataflow_id}" version="1.0"/>'
        "</common:StructureUsage></message:Structure>"
        "</message:Header>"
        f"<message:DataSet><generic:Series><generic:SeriesKey>"
        + "".join(
            f'<generic:Value id="{field}" value="{value}"/>' for field, value in key_codes.items()
        )
        + "</generic:SeriesKey>"
        + "".join(values)
        + "</generic:Series></message:DataSet></message:GenericData>"
    ).encode()


def _csv(flow: dict[str, object], count: int) -> bytes:
    key_codes = {item["field_id"]: item["code"] for item in flow["key_codes"]}
    headers = [
        *flow["dimension_field_keys"],
        flow["time_field_key"],
        flow["primary_measure_field_key"],
    ]
    headers.extend(flow["attribute_field_keys"])
    lines = [",".join(headers)]
    for ordinal in range(count):
        values = {
            **key_codes,
            flow["time_field_key"]: str(2024 - ordinal % 3),
            flow["primary_measure_field_key"]: str(ordinal),
            "OBS_STATUS": "A",
            "UNIT_MEASURE": "PT",
        }
        lines.append(",".join(str(values.get(header, "")) for header in headers))
    return ("\n".join(lines) + "\n").encode()


def _no_raw_content(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            assert key not in {
                "raw_rows",
                "raw_values",
                "sample_values",
                "sample_records",
                "observed_values",
                "individual_value_hashes",
                "low_entropy_value_hashes",
                "row_values",
            } or child in (None, [], {})
            _no_raw_content(child)
    elif isinstance(value, list):
        for child in value:
            _no_raw_content(child)


@pytest.mark.retained_data("source-foundation")
def test_freeze_selects_exactly_one_flow_per_dsd_and_freezes_bounded_queries(
    tmp_path: Path,
) -> None:
    assignment = _assignment(tmp_path)
    assert assignment["assignment_status"] == "frozen_before_fetch"
    assert assignment["flow_count"] == 10
    assert assignment["dsd_count"] == 10
    assert len({flow["dsd_ref"] for flow in assignment["flows"]}) == 10
    for flow in assignment["flows"]:
        assert flow["query"] == [
            ["startPeriod", START_PERIOD],
            ["endPeriod", END_PERIOD],
            ["lastNObservations", str(LAST_N_OBSERVATIONS)],
        ]
        assert flow["sdmx_key"]
        assert flow["fallback_request_url"].endswith("/all")
        request = _request(flow)
        assert request.host_policy_id == "dane-siep-sdmx-v1"
        assert request.max_response_bytes == MAX_RESPONSE_BYTES


@pytest.mark.retained_data("source-foundation")
def test_wrong_dictionary_or_version_fails_closed(tmp_path: Path) -> None:
    cache = json.loads(CACHE.read_text())
    cache["version"] = "wrong-version"
    wrong_version = tmp_path / "wrong-version.json"
    wrong_version.write_text(json.dumps(cache))
    with pytest.raises(ValueError, match="VERSION_MISMATCH"):
        load_official_codelist_cache(wrong_version)

    cache = json.loads(CACHE.read_text())
    cache["codelists"]["DANE:CL_CIIU(1.1)"]["official_reference"]["version"] = "9.9"
    wrong_reference = tmp_path / "wrong-reference.json"
    wrong_reference.write_text(json.dumps(cache))
    with pytest.raises(ValueError, match="REFERENCE_MISMATCH"):
        load_official_codelist_cache(wrong_reference)


@pytest.mark.retained_data("source-foundation")
def test_xml_profile_is_aggregate_only_and_matches_official_codes(tmp_path: Path) -> None:
    flow = _flow(tmp_path)
    dictionaries = load_official_codelist_cache(CACHE)["codelists"]
    profile = parse_observation_body(
        _payload(flow), flow, dictionaries, content_type="application/xml"
    )
    assert profile["access_success"] is True
    assert profile["rows_observed"] == 3
    assert profile["bounded_access_status"] == "single_series_last_n_bound_observed"
    assert all(
        field["dictionary_code_match_ratio"] in (None, 1.0)
        for field in profile["field_profiles"]
        if field["dictionary_code_observed_count"]
    )
    assert profile["semantics"]["unit"] == "unknown"
    assert b"101" not in json.dumps(profile).encode()


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize(
    ("payload", "content_type", "error"),
    [
        (b"<html><body>not SDMX</body></html>", "application/xml", "SDMX_DATA_ROOT_INVALID"),
        (
            b'<message:Error xmlns:message="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message"><message:ErrorMessage>bad</message:ErrorMessage></message:Error>',
            "application/xml",
            "SDMX_DATA_ERROR_MESSAGE",
        ),
        (b"<html>TIME_PERIOD</html>", "text/html", "SDMX_CONTENT_TYPE_UNSUPPORTED"),
    ],
)
def test_wrong_xml_error_and_html_messages_are_not_empty_success(
    tmp_path: Path, payload: bytes, content_type: str, error: str
) -> None:
    flow = _flow(tmp_path)
    with pytest.raises(ValueError, match=error):
        parse_observation_body(
            payload,
            flow,
            load_official_codelist_cache(CACHE)["codelists"],
            content_type=content_type,
        )


@pytest.mark.retained_data("source-foundation")
def test_response_identity_and_csv_roles_are_checked(tmp_path: Path) -> None:
    flow = _flow(tmp_path)
    dictionaries = load_official_codelist_cache(CACHE)["codelists"]
    with pytest.raises(ValueError, match="DATAFLOW_ID_MISMATCH"):
        parse_observation_body(
            _payload(flow).replace(b'id="M_DEUE_EA_CIIU"', b'id="WRONG"', 1),
            flow,
            dictionaries,
            content_type="application/xml",
        )
    with pytest.raises(ValueError, match="REQUIRED_FIELD_MISSING"):
        parse_observation_body(
            b"<html>one,header</html>", flow, dictionaries, content_type="text/csv"
        )


@pytest.mark.retained_data("source-foundation")
def test_row_cap_is_hard_and_not_access_success(tmp_path: Path) -> None:
    flow = _flow(tmp_path)
    profile = parse_observation_body(
        _csv(flow, MAX_OBSERVATION_ROWS + 1),
        flow,
        load_official_codelist_cache(CACHE)["codelists"],
        content_type="text/csv",
    )
    assert profile["rows_observed"] == MAX_OBSERVATION_ROWS
    assert profile["bounded_access_status"] == "cap_not_access_success"
    assert profile["access_success"] is False
    _no_raw_content(profile)


@pytest.mark.retained_data("source-foundation")
def test_actual_probe_has_generic_manifest_compatibility_and_finite_results() -> None:
    result = independent_validate(HELD_VALUES)
    generic = verify_component(HELD_VALUES)
    manifest = json.loads((HELD_VALUES / MANIFEST_FILENAME).read_text())
    assert result["status"] == "pass"
    assert generic["status"] == "pass"
    assert isinstance(manifest["version"], str)
    assert manifest["raw_rows_retained"] is False
    assert manifest["semantic_auto_promoted"] is False
    assert manifest["resource_ledger_required"] is False
    assert set(manifest["input_pins"]) >= {
        "assignment",
        "held_mapping_artifact",
        "official_codelist_cache",
    }
    assert all(
        Path(pin["path"]).name != MANIFEST_FILENAME for pin in manifest["input_pins"].values()
    )
    assert manifest["coverage"]["expected_flows"] == 10
    assert manifest["coverage"]["access_successful_flows"] == 8
    assert manifest["coverage"]["rows_observed"] == 24
    for name, declaration in manifest["artifacts"].items():
        assert set(declaration) == {"sha256", "records"}
        if name.endswith(".jsonl.gz"):
            assert type(declaration["records"]) is int
        else:
            assert declaration["records"] is None

    for name in ("observation-profiles.jsonl.gz", "errors.jsonl.gz", "error-history.jsonl.gz"):
        with gzip.open(HELD_VALUES / name, "rt", encoding="utf-8") as stream:
            for line in stream:
                _no_raw_content(json.loads(line))

    with gzip.open(HELD_VALUES / "errors.jsonl.gz", "rt", encoding="utf-8") as stream:
        errors = [json.loads(line) for line in stream]
    assert len(errors) == 2
    assert all(error["current_error"]["safe_code"] == "HTTP_ERROR_BODY" for error in errors)
    fallback_receipts = []
    with gzip.open(HELD_VALUES / "receipts.jsonl.gz", "rt", encoding="utf-8") as stream:
        for line in stream:
            receipt = json.loads(line)
            if receipt["stage"] == "observation_fallback":
                fallback_receipts.append(receipt)
    assert {receipt["status_code"] for receipt in fallback_receipts} == {404}
    assert len(fallback_receipts) == 2
    assert all("primary_failure" in error["current_error"].get("details", {}) for error in errors)

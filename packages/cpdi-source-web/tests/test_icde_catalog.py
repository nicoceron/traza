from __future__ import annotations

import pytest

from cpdi_contracts import ContractViolation
from cpdi_source_web import (
    ICDE_HOST_POLICY_REQUIREMENTS,
    ICDE_SOURCE_DESCRIPTORS,
    canonical_public_url,
    extract_external_candidates,
    geonetwork_search_body,
    normalized_title_key,
    parse_geonetwork_search_page,
    parse_icde_geoservice_page,
)


def test_icde_descriptors_are_metadata_only_and_explicitly_host_bounded() -> None:
    assert {str(item.source_system_id) for item in ICDE_SOURCE_DESCRIPTORS} == {
        "icde-geonetwork",
        "icde-geoservices",
    }
    assert {item.host_pattern for item in ICDE_HOST_POLICY_REQUIREMENTS} == {
        "metadatos.icde.gov.co",
        "www.icde.gov.co",
    }
    assert all(item.requires_authentication is False for item in ICDE_HOST_POLICY_REQUIREMENTS)


def test_geonetwork_page_is_stable_bounded_and_excludes_contact_fields() -> None:
    document = {
        "hits": {
            "total": {"value": 1, "relation": "eq"},
            "hits": [
                {
                    "_id": "00042658-99de-4587-9ecf-a499e81494e5",
                    "sort": ["00042658-99de-4587-9ecf-a499e81494e5"],
                    "_source": {
                        "uuid": "00042658-99de-4587-9ecf-a499e81494e5",
                        "resourceType": ["dataset"],
                        "resourceTitleObject": {"default": "Cartografía Básica Digital"},
                        "resourceAbstractObject": {"default": "Literal source abstract"},
                        "OrgForResourceObject": {"default": "IGAC"},
                        "OrgObject": {
                            "default": "IGAC",
                            "email": "must-not-survive@example.test",
                        },
                        "cl_maintenanceAndUpdateFrequency": ["asNeeded"],
                        "crsDetails": [{"code": "EPSG:9377"}],
                        "extra": {"publicNote": "Write must-redact@example.test for details"},
                        "userSavedCount": "7",
                        "contact": [{"email": "must-not-survive@example.test"}],
                        "userinfo": {"username": "must-not-survive"},
                    },
                }
            ],
        }
    }

    records, total, cursor = parse_geonetwork_search_page(document)

    assert total == 1
    assert cursor == "00042658-99de-4587-9ecf-a499e81494e5"
    assert records[0]["external_id"] == cursor
    assert records[0]["resource_kind"] == "geonetwork_dataset"
    assert records[0]["title_untrusted"] == "Cartografía Básica Digital"
    assert records[0]["auto_queryable"] is False
    assert records[0]["review_required"] is True
    assert records[0]["source_metadata"]["countability"] == "non_countable"
    assert records[0]["source_metadata"]["exact_count"] is None
    assert "contact" not in records[0]["source_metadata"]["literal"]
    assert "userinfo" not in records[0]["source_metadata"]["literal"]
    assert "userSavedCount" not in records[0]["source_metadata"]["literal"]
    assert "must-not-survive" not in str(records[0])
    assert records[0]["source_metadata"]["literal"]["crsDetails"] == [{"code": "EPSG:9377"}]
    assert "[redacted-email]" in str(records[0]["source_metadata"]["literal"]["extra"])


def test_geonetwork_request_uses_search_after_and_explicit_privacy_exclusions() -> None:
    body = geonetwork_search_body(page_size=500, search_after="cursor-1")

    assert body["size"] == 500
    assert body["search_after"] == ["cursor-1"]
    excludes = body["_source"]["excludes"]
    assert {"contact", "document", "owner", "record", "userinfo"}.issubset(excludes)
    assert "documentStandard" not in excludes


def test_icde_geoservice_page_preserves_entity_protocol_and_direct_url() -> None:
    page = """
    <div class="count-resume">Mostrando 1 - 2 de 4340</div>
    <h3><span class="name-ide">Servicio Geológico Colombiano - SGC</span></h3>
    <div class="col-sm-5 col-xs-12 id-geo">Amenaza Sísmica : Mapa Nacional</div>
    <div class="col-sm-3 col-xs-4"><span>Tipo de servicio:</span> Web Feature Service (WFS)</div>
    <a class="btn-post" href="https://example.gov.co/geoserver/wfs">Ver</a>
    <div class="col-sm-5 col-xs-12 id-geo">Amenaza Sísmica : Mapa Nacional</div>
    <div class="col-sm-3 col-xs-4"><span>Tipo de servicio:</span> Web Map Service (WMS)</div>
    <a class="btn-post" href="https://example.gov.co/geoserver/wms">Ver</a>
    """

    records, total = parse_icde_geoservice_page(
        page, page_url="https://www.icde.gov.co/geoservicio?page=%2C0"
    )

    assert total == 4340
    assert [record["source_metadata"]["normalized"]["protocol"] for record in records] == [
        "WFS",
        "WMS",
    ]
    assert all(record["materialization_tier"] == 0 for record in records)
    assert all(record["source_metadata"]["countability"] == "non_countable" for record in records)
    assert records[0]["source_metadata"]["normalized"]["entity_untrusted"].startswith(
        "Servicio Geológico"
    )


def test_seed_link_extraction_ranks_data_and_marks_socrata_overlap() -> None:
    page = """
    <a href="/reports/inventory.xlsx">Descargar base</a>
    <a href="https://www.datos.gov.co/d/7y2j-43cv">Datos abiertos</a>
    <iframe src="https://example.gov.co/arcgis/rest/services/risk/MapServer"></iframe>
    <a href="mailto:test@example.test">email</a>
    """

    records = extract_external_candidates(page, base_url="https://example.gov.co/open-data")

    assert records[0]["kind"] == "socrata_dataset"
    assert records[0]["socrata_dataset_id"] == "7y2j-43cv"
    assert {record["kind"] for record in records} >= {"data_download", "geoservice"}
    assert all(not str(record["canonical_url"]).startswith("mailto:") for record in records)


def test_title_key_is_review_only_normalized_exact_key() -> None:
    assert normalized_title_key("  Cartografía Básica—Digital  ") == "cartografia basica digital"


def test_canonical_public_url_normalizes_origin_and_preserves_query_order() -> None:
    assert canonical_public_url("HTTPS://Example.GOV.CO:443//data/?b=2&a=1#section") == (
        "https://example.gov.co/data/?b=2&a=1"
    )


def test_external_candidate_limit_fails_closed_instead_of_truncating() -> None:
    page = '<a href="/one.csv">one</a><a href="/two.csv">two</a>'

    with pytest.raises(ContractViolation) as error:
        extract_external_candidates(page, base_url="https://example.gov.co", max_links=1)

    assert error.value.to_error_detail().code == "EXTERNAL_LINK_LIMIT_EXCEEDED"


def test_geonetwork_oversized_metadata_fails_closed_instead_of_truncating() -> None:
    document = {
        "hits": {
            "total": {"value": 1, "relation": "eq"},
            "hits": [
                {
                    "_id": "record-1",
                    "sort": ["record-1"],
                    "_source": {"uuid": "record-1", "publicNote": "x" * 1_000_001},
                }
            ],
        }
    }

    with pytest.raises(ContractViolation) as error:
        parse_geonetwork_search_page(document)

    assert error.value.to_error_detail().code == "ICDE_METADATA_STRING_TOO_LARGE"


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/private.csv",
        "https://example.gov.co/data?api_key=must-not-survive",
        "https://user:password@example.gov.co/data",
    ],
)
def test_canonical_public_url_rejects_private_or_credentialed_locators(url: str) -> None:
    with pytest.raises(ContractViolation):
        canonical_public_url(url)

"""Synthetic SDMX-ML 2.1 structure fixtures and bounded-parser tests.

The fixture shape follows the official SDMX 2.1 schemas and guidance, without
copying an official sample or carrying source observations:

* https://xml.sdmx.org/2.1/SDMXMessage.xsd
* https://xml.sdmx.org/2.1/SDMXStructureDataStructure.xsd
* https://xml.sdmx.org/2.1/SDMXStructureDataflow.xsd
* https://xml.sdmx.org/2.1/SDMXStructureCodelist.xsd
* https://xml.sdmx.org/2.1/SDMXCommonReferences.xsd
* https://sdmx.org/wp-content/uploads/SDMX_2-1-1-SECTION_07_WebServicesGuidelines_2013-04.pdf
"""

from __future__ import annotations

from dataclasses import replace

import pytest

import cpdi_parsers.sdmx as sdmx_module
from cpdi_contracts import ResourceLimitExceeded, UnsupportedResource
from cpdi_parsers.sdmx import (
    COMMON_NAMESPACE,
    MESSAGE_NAMESPACE,
    STRUCTURE_NAMESPACE,
    SdmxStructureLimits,
    inspect_sdmx_structure,
)

STRUCTURE_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<message:Structure xmlns:message="{MESSAGE_NAMESPACE}"
    xmlns:structure="{STRUCTURE_NAMESPACE}"
    xmlns:common="{COMMON_NAMESPACE}">
  <message:Header />
  <message:Structures>
    <structure:Dataflows>
      <structure:Dataflow agencyID="DANE" id="SIEP" version="1.0">
        <common:Name xml:lang="es">SIEP synthetic flow</common:Name>
        <structure:Structure>
          <Ref agencyID="DANE" id="DSD_SIEP" version="1.2" />
        </structure:Structure>
      </structure:Dataflow>
    </structure:Dataflows>
    <structure:DataStructures>
      <structure:DataStructure agencyID="DANE" id="DSD_SIEP" version="1.2">
        <common:Name xml:lang="es">SIEP synthetic DSD</common:Name>
        <structure:DataStructureComponents>
          <structure:DimensionList>
            <structure:Dimension id="FREQ" position="1">
              <structure:ConceptIdentity>
                <Ref agencyID="DANE" id="FREQ" version="1.0" />
              </structure:ConceptIdentity>
              <structure:LocalRepresentation>
                <structure:Enumeration>
                  <Ref agencyID="DANE" id="CL_FREQ" version="1.0" />
                </structure:Enumeration>
              </structure:LocalRepresentation>
            </structure:Dimension>
            <structure:Dimension id="REF_AREA" position="2">
              <structure:ConceptIdentity>
                <Ref agencyID="DANE" id="REF_AREA" version="1.0" />
              </structure:ConceptIdentity>
              <structure:LocalRepresentation>
                <structure:Enumeration>
                  <Ref agencyID="DANE" id="CL_AREA" version="2.0" />
                </structure:Enumeration>
              </structure:LocalRepresentation>
            </structure:Dimension>
            <structure:TimeDimension id="TIME_PERIOD" position="3">
              <structure:ConceptIdentity>
                <Ref agencyID="DANE" id="TIME_PERIOD" version="1.0" />
              </structure:ConceptIdentity>
              <structure:LocalRepresentation>
                <structure:TextFormat textType="ObservationalTimePeriod" />
              </structure:LocalRepresentation>
            </structure:TimeDimension>
          </structure:DimensionList>
          <structure:AttributeList>
            <structure:Attribute id="OBS_STATUS" assignmentStatus="Conditional">
              <structure:ConceptIdentity>
                <Ref agencyID="DANE" id="OBS_STATUS" version="1.0" />
              </structure:ConceptIdentity>
              <structure:AttributeRelationship>
                <structure:None />
              </structure:AttributeRelationship>
            </structure:Attribute>
          </structure:AttributeList>
          <structure:MeasureList>
            <structure:PrimaryMeasure id="OBS_VALUE">
              <structure:ConceptIdentity>
                <Ref agencyID="DANE" id="OBS_VALUE" version="1.0" />
              </structure:ConceptIdentity>
            </structure:PrimaryMeasure>
          </structure:MeasureList>
        </structure:DataStructureComponents>
      </structure:DataStructure>
    </structure:DataStructures>
    <structure:Codelists>
      <structure:Codelist agencyID="DANE" id="CL_FREQ" version="1.0">
        <common:Name>Frequency</common:Name>
        <structure:Code id="A"><common:Name>Annual</common:Name></structure:Code>
        <structure:Code id="M"><common:Name>Monthly</common:Name></structure:Code>
      </structure:Codelist>
    </structure:Codelists>
  </message:Structures>
</message:Structure>
"""


def _error_code(error: BaseException) -> str:
    assert isinstance(error, (ResourceLimitExceeded, UnsupportedResource))
    return error.to_error_detail().code


def test_structure_mapping_preserves_dsd_roles_order_and_explicit_refs() -> None:
    result = inspect_sdmx_structure(STRUCTURE_XML.encode())

    assert result.version == "2.1"
    assert result.message_namespace_uri == MESSAGE_NAMESPACE
    assert result.structure_namespace_uri == STRUCTURE_NAMESPACE
    assert len(result.dataflows) == 1
    assert len(result.data_structures) == 1
    assert len(result.codelists) == 1

    flow = result.dataflows[0]
    assert flow.reference.agency_id == "DANE"
    assert flow.reference.id == "SIEP"
    assert flow.reference.version == "1.0"
    assert flow.structure_ref == result.data_structures[0].reference

    dsd = result.data_structures[0]
    assert [field.component_id for field in dsd.dimensions] == [
        "FREQ",
        "REF_AREA",
        "TIME_PERIOD",
    ]
    assert [field.role for field in dsd.dimensions] == [
        "dimension",
        "dimension",
        "time_dimension",
    ]
    assert [field.position for field in dsd.dimensions] == [1, 2, 3]
    assert dsd.dimensions[0].codelist_ref is not None
    assert dsd.dimensions[0].codelist_ref.id == "CL_FREQ"
    assert dsd.dimensions[0].codelist_ref.agency_id == "DANE"
    assert dsd.dimensions[0].codelist_ref.version == "1.0"
    assert dsd.dimensions[0].codelist_ref.namespace_uri == STRUCTURE_NAMESPACE
    assert [field.component_id for field in dsd.attributes] == ["OBS_STATUS"]
    assert dsd.attributes[0].assignment_status == "Conditional"
    assert dsd.attributes[0].attribute_relationship is not None
    assert dsd.attributes[0].attribute_relationship.kind == "none"
    assert [field.component_id for field in dsd.measures] == ["OBS_VALUE"]
    assert dsd.measures[0].role == "primary_measure"

    mapping = result.mappings[0]
    assert mapping.dataflow.reference.id == "SIEP"
    assert mapping.data_structure.reference.id == "DSD_SIEP"
    assert [field.role for field in mapping.fields] == [
        "dimension",
        "dimension",
        "time_dimension",
        "attribute",
        "primary_measure",
    ]
    assert [code.id for code in result.codelists[0].codes] == ["A", "M"]


def test_default_message_namespace_and_prefixed_structure_namespace_are_equivalent() -> None:
    payload = f"""<Structure xmlns="{MESSAGE_NAMESPACE}"
        xmlns:s="{STRUCTURE_NAMESPACE}" xmlns:c="{COMMON_NAMESPACE}">
      <Header />
      <Structures>
        <s:DataStructures>
          <s:DataStructure agencyID="BANK" id="DSD_MIN" version="3.0">
            <c:Name>Minimal DSD</c:Name>
            <s:DataStructureComponents>
              <s:DimensionList>
                <s:Dimension id="AREA">
                  <s:ConceptIdentity><Ref agencyID="BANK" id="AREA" /></s:ConceptIdentity>
                </s:Dimension>
              </s:DimensionList>
              <s:MeasureList>
                <s:PrimaryMeasure>
                  <s:ConceptIdentity><Ref agencyID="BANK" id="VALUE" /></s:ConceptIdentity>
                </s:PrimaryMeasure>
              </s:MeasureList>
            </s:DataStructureComponents>
          </s:DataStructure>
        </s:DataStructures>
      </Structures>
    </Structure>"""

    result = inspect_sdmx_structure(payload.encode())

    assert result.data_structures[0].reference.id == "DSD_MIN"
    assert result.data_structures[0].dimensions[0].concept_ref.id == "AREA"
    assert result.data_structures[0].measures[0].component_id == "OBS_VALUE"


def test_codelist_labels_and_parent_refs_are_metadata_only() -> None:
    payload = STRUCTURE_XML.replace(
        '<structure:Code id="M"><common:Name>Monthly</common:Name></structure:Code>',
        '<structure:Code id="M"><common:Name>Monthly</common:Name>'
        '<structure:Parent><Ref id="A" /></structure:Parent></structure:Code>',
    )

    result = inspect_sdmx_structure(payload.encode())

    monthly = result.codelists[0].codes[1]
    assert monthly.parent_id == "A"
    assert monthly.names[0].value == "Monthly"
    assert not hasattr(result, "observations")


def test_measure_dimension_keeps_concept_scheme_enumeration_distinct_from_codelists() -> None:
    payload = STRUCTURE_XML.replace(
        '            <structure:TimeDimension id="TIME_PERIOD" position="3">',
        """            <structure:MeasureDimension id="MEASURE">
              <structure:ConceptIdentity>
                <Ref agencyID="DANE" id="MEASURE" version="1.0" />
              </structure:ConceptIdentity>
              <structure:LocalRepresentation>
                <structure:Enumeration>
                  <Ref agencyID="DANE" id="MEASURE_SCHEME" version="1.0" />
                </structure:Enumeration>
              </structure:LocalRepresentation>
            </structure:MeasureDimension>
            <structure:TimeDimension id="TIME_PERIOD" position="3">""",
    ).encode()

    result = inspect_sdmx_structure(payload)

    measure_dimension = next(
        field for field in result.data_structures[0].dimensions if field.role == "measure_dimension"
    )
    assert measure_dimension.codelist_ref is None
    assert measure_dimension.enumeration_ref is not None
    assert measure_dimension.enumeration_ref.id == "MEASURE_SCHEME"
    assert measure_dimension.representation_kind == "concept_scheme"


def test_concept_references_retain_parent_scheme_scope_and_reference_kind() -> None:
    payload = STRUCTURE_XML.replace(
        '<Ref agencyID="DANE" id="FREQ" version="1.0" />',
        '<Ref agencyID="DANE" id="STATUS" version="1.0" '
        'maintainableParentID="SCHEME_A" maintainableParentVersion="1.0" '
        'class="Concept" package="conceptscheme" />',
    ).replace(
        '<Ref agencyID="DANE" id="REF_AREA" version="1.0" />',
        '<Ref agencyID="DANE" id="STATUS" version="1.0" '
        'maintainableParentID="SCHEME_B" maintainableParentVersion="2.0" '
        'class="Concept" package="conceptscheme" />',
    )

    dimensions = inspect_sdmx_structure(payload.encode()).data_structures[0].dimensions
    first_ref = dimensions[0].concept_ref
    second_ref = dimensions[1].concept_ref

    assert first_ref.id == second_ref.id == "STATUS"
    assert first_ref != second_ref
    assert first_ref.maintainable_parent_id == "SCHEME_A"
    assert first_ref.maintainable_parent_version == "1.0"
    assert first_ref.reference_class == "Concept"
    assert first_ref.package == "conceptscheme"
    assert second_ref.maintainable_parent_id == "SCHEME_B"
    assert second_ref.maintainable_parent_version == "2.0"


def test_xxe_and_dtd_are_rejected_before_any_structure_mapping() -> None:
    payload = f'''<?xml version="1.0"?>
<!DOCTYPE Structure [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<message:Structure xmlns:message="{MESSAGE_NAMESPACE}" />'''.encode()

    with pytest.raises(UnsupportedResource) as captured:
        inspect_sdmx_structure(payload)

    assert _error_code(captured.value) == "SDMX_XML_DTD_OR_ENTITY_FORBIDDEN"


def test_structure_limits_are_enforced_during_secure_iterparse(monkeypatch) -> None:
    events_seen = 0
    original_iterparse = sdmx_module.et.iterparse

    def wrapped_iterparse(*args, **kwargs):
        iterator = original_iterparse(*args, **kwargs)

        def events():
            nonlocal events_seen
            for item in iterator:
                events_seen += 1
                yield item

        return events()

    def forbidden_fromstring(*args, **kwargs):
        raise AssertionError("structure parsing must use bounded iterparse")

    monkeypatch.setattr(sdmx_module.et, "iterparse", wrapped_iterparse)
    monkeypatch.setattr(sdmx_module.et, "fromstring", forbidden_fromstring)

    with pytest.raises(ResourceLimitExceeded) as captured:
        inspect_sdmx_structure(STRUCTURE_XML.encode(), limits=SdmxStructureLimits(max_nodes=4))

    assert _error_code(captured.value) == "SDMX_NODE_LIMIT"
    assert 0 < events_seen < 10


def test_truncated_xml_is_explicitly_rejected() -> None:
    payload = STRUCTURE_XML.encode()[:-20]

    with pytest.raises(UnsupportedResource) as captured:
        inspect_sdmx_structure(payload)

    assert _error_code(captured.value) == "SDMX_XML_TRUNCATED"


@pytest.mark.parametrize(
    ("original", "updated", "expected_code"),
    [
        ('position="1"', 'position="-1"', "SDMX_POSITION_INVALID"),
        (
            '<structure:Dimension id="REF_AREA" position="2">',
            '<structure:Dimension id="REF_AREA" position="1">',
            "SDMX_POSITION_AMBIGUOUS",
        ),
    ],
)
def test_dimension_positions_fail_closed_when_unsafe_or_ambiguous(
    original: str, updated: str, expected_code: str
) -> None:
    payload = STRUCTURE_XML.replace(original, updated).encode()

    with pytest.raises(UnsupportedResource) as captured:
        inspect_sdmx_structure(payload)

    assert _error_code(captured.value) == expected_code


@pytest.mark.parametrize(
    ("limits", "expected_code"),
    [
        (SdmxStructureLimits(max_bytes=len(STRUCTURE_XML.encode()) - 1), "SDMX_BYTES_LIMIT"),
        (SdmxStructureLimits(max_nodes=4), "SDMX_NODE_LIMIT"),
        (SdmxStructureLimits(max_depth=2), "SDMX_DEPTH_LIMIT"),
        (SdmxStructureLimits(max_text_chars=8), "SDMX_TEXT_LIMIT"),
        (SdmxStructureLimits(max_codes=1), "SDMX_CODE_LIMIT"),
    ],
)
def test_structure_limits_fail_closed(limits: SdmxStructureLimits, expected_code: str) -> None:
    error_type = ResourceLimitExceeded
    with pytest.raises(error_type) as captured:
        inspect_sdmx_structure(STRUCTURE_XML.encode(), limits=limits)

    assert _error_code(captured.value) == expected_code


@pytest.mark.parametrize(
    ("payload", "expected_code"),
    [
        (
            (b'<Structure xmlns="http://www.sdmx.org/resources/sdmxml/schemas/v2_0/message" />'),
            "SDMX_UNSUPPORTED_VERSION",
        ),
        (
            f'<message:GenericData xmlns:message="{MESSAGE_NAMESPACE}" />'.encode(),
            "SDMX_UNSUPPORTED_STRUCTURE",
        ),
    ],
)
def test_unsupported_version_and_data_structure_are_explicit(
    payload: bytes, expected_code: str
) -> None:
    with pytest.raises(UnsupportedResource) as captured:
        inspect_sdmx_structure(payload)

    assert _error_code(captured.value) == expected_code


def test_missing_dataflow_dsd_reference_is_not_silently_catalogued() -> None:
    payload = STRUCTURE_XML.replace(
        '<Ref agencyID="DANE" id="DSD_SIEP" version="1.2" />', ""
    ).encode()

    with pytest.raises(UnsupportedResource) as captured:
        inspect_sdmx_structure(payload)

    assert _error_code(captured.value) == "SDMX_REFERENCE_MISSING"


def test_missing_concept_identity_reference_is_explicit() -> None:
    payload = STRUCTURE_XML.replace('<Ref agencyID="DANE" id="FREQ" version="1.0" />', "").encode()

    with pytest.raises(UnsupportedResource) as captured:
        inspect_sdmx_structure(payload)

    assert _error_code(captured.value) == "SDMX_REFERENCE_MISSING"


def test_observation_data_message_is_not_reinterpreted_as_ddi_or_structure() -> None:
    payload = f'''<message:StructureSpecificData xmlns:message="{MESSAGE_NAMESPACE}">
      <message:DataSet><message:Obs OBS_VALUE="1" /></message:DataSet>
    </message:StructureSpecificData>'''.encode()

    with pytest.raises(UnsupportedResource) as captured:
        inspect_sdmx_structure(payload)

    assert _error_code(captured.value) == "SDMX_UNSUPPORTED_STRUCTURE"


def test_limits_dataclass_rejects_invalid_values() -> None:
    with pytest.raises(ValueError, match="max_codes"):
        replace(SdmxStructureLimits(), max_codes=-1)

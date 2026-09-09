# SDMX-ML 2.1 source mapping

This bounded P08 slice inspects an SDMX-ML 2.1 `Structure` message from
already-preserved bytes. It is a metadata profiler, not an observation parser:
it returns the source-declared mapping from each `Dataflow` to its `DataStructure`
(DSD), plus DSD field roles and codelist references. It retains no observations
or raw XML.

The implementation is grounded in the official SDMX 2.1 message and structure
schemas and the SDMX web-services guidance:

- [SDMX 2.1 XML schemas](https://xml.sdmx.org/2.1/)
- [`SDMXMessage.xsd`](https://xml.sdmx.org/2.1/SDMXMessage.xsd)
- [`SDMXStructureDataflow.xsd`](https://xml.sdmx.org/2.1/SDMXStructureDataflow.xsd)
- [`SDMXStructureDataStructure.xsd`](https://xml.sdmx.org/2.1/SDMXStructureDataStructure.xsd)
- [`SDMXStructureCodelist.xsd`](https://xml.sdmx.org/2.1/SDMXStructureCodelist.xsd)
- [`SDMXCommonReferences.xsd`](https://xml.sdmx.org/2.1/SDMXCommonReferences.xsd)
- [SDMX 2.1 web-services guidelines](https://sdmx.org/wp-content/uploads/SDMX_2-1-1-SECTION_07_WebServicesGuidelines_2013-04.pdf)

## Public call

The source layer can call the pure function directly after the P07 raw-preserve
step:

```python
from cpdi_parsers import SdmxStructureLimits, inspect_sdmx_structure

inspection = inspect_sdmx_structure(
    preserved_structure_bytes,
    limits=SdmxStructureLimits(
        max_bytes=8_000_000,
        max_nodes=50_000,
        max_depth=64,
        max_text_chars=1_000_000,
        max_codes=25_000,
    ),
)
for mapping in inspection.mappings:
    flow_id = mapping.dataflow.reference.id
    dsd_id = mapping.data_structure.reference.id
    fields = mapping.fields
```

`inspect_sdmx_structure` and `SdmxStructureLimits` are exported from the public
`cpdi_parsers` API. The inspector is not registered as an observation parser in
`registry.py` or automatically selected by `official.py`.

## Mapping contract

| SDMX-ML 2.1 source construct | Descriptor | Preserved semantics |
| --- | --- | --- |
| `Dataflow/@agencyID`, `@id`, `@version` | `SdmxDataflowDescriptor.reference` | Source agency, ID, explicit version, and the SDMX structure namespace |
| `Dataflow/Structure/Ref` | `SdmxDataflowDescriptor.structure_ref` | Explicit DSD reference; no default version is invented |
| `ConceptIdentity/Ref` and other references | `SdmxReference` | ID, agency, explicit version, maintainable-parent ID/version, explicit class/package, namespace, and URN; absent attributes remain absent |
| `DataStructure/@agencyID`, `@id`, `@version` | `SdmxDataStructureDescriptor.reference` | Source DSD identity and namespace |
| `DimensionList/Dimension` | `SdmxFieldDescriptor(role="dimension")` | XML order, optional explicit position, concept identity, optional codelist reference |
| `DimensionList/TimeDimension` | `role="time_dimension"` | Fixed source role and `TIME_PERIOD` component ID, plus its optional explicit position |
| `DimensionList/MeasureDimension` | `role="measure_dimension"` | Measure dimension remains a dimension and keeps its own concept identity plus explicit concept-scheme enumeration reference |
| `AttributeList/Attribute` | `role="attribute"` | Component ID, concept identity, assignment status, and explicit relationship kind |
| `MeasureList/PrimaryMeasure` | `role="primary_measure"` | Fixed source role and `OBS_VALUE` component ID |
| `LocalRepresentation/Enumeration/Ref` | `SdmxFieldDescriptor.enumeration_ref` (and `codelist_ref` for codelist-backed roles) | Enumeration agency, ID, explicit version, URN when present, namespace, and whether the representation is a codelist or concept scheme |
| `Codelists/Codelist` and `Code` | `SdmxCodelistDescriptor` / `SdmxCode` | Codelist identity, bounded labels, code IDs, and explicit parent IDs |

`SdmxSourceMappingDescriptor.fields` is ordered as DSD dimensions in source
order, then attributes in source order, then primary measures. The DSD also
exposes those three lists separately, so a measure cannot silently become a
dimension. Local XML prefixes and default-versus-prefixed namespace syntax do
not change the resolved namespace URI.

Names are source labels only. They are not title approvals, canonical names, or
semantic assertions. A missing codelist definition may remain an explicit
external reference; the profiler does not fetch or invent its contents.
Reference identity keys retain maintainable-parent scope, class, package, and
URN where supplied, so equal concept IDs from different schemes remain
distinct. Missing reference attributes remain `None`; schema defaults are not
materialized into the descriptor.

## Bounds and failure behavior

The function accepts only bytes-like input and applies limits during secure
`defusedxml.iterparse` events, before the parser is allowed to descend beyond
the configured node/depth/code limits. Attribute text is counted on start
events and element/tail text on end events. The bounded tree remains available
for the metadata walk after those event-time checks complete; no second
post-allocation resource scan is used:

- maximum input bytes;
- maximum XML nodes and nesting depth;
- maximum cumulative text and attribute characters;
- maximum embedded codelist codes.

The SDMX 2.1 schema makes `position` an optional `xs:int` inherited by
`TimeDimension`; the `DimensionList` child order remains authoritative. This
profiler preserves positive explicit positions, rejects non-positive positions,
and rejects duplicate or descending explicit positions as
`SDMX_POSITION_INVALID` or `SDMX_POSITION_AMBIGUOUS`. Missing positions remain
missing; XML order is retained rather than guessed or synthesized.

`defusedxml` is used with DTD, entity, and external-reference denial. The
following are explicit `cpdi_contracts` failures rather than empty success:

- `SDMX_UNSUPPORTED_VERSION` for non-2.1 SDMX namespaces;
- `SDMX_UNSUPPORTED_STRUCTURE` for non-Structure messages or unsupported roots;
- `SDMX_DATA_MESSAGE_UNSUPPORTED` for observation/data payloads;
- `SDMX_REFERENCE_MISSING` and the more specific DSD/component reference codes
  for missing structural references;
- `SDMX_POSITION_INVALID` or `SDMX_POSITION_AMBIGUOUS` for unsafe dimension
  position metadata;
- `SDMX_XML_TRUNCATED` or `SDMX_XML_INVALID` for malformed input;
- `SDMX_*_LIMIT` for bytes, nodes, depth, text, or codelist limits;
- `SDMX_XML_DTD_OR_ENTITY_FORBIDDEN` for DTD/entity/external-reference input.

The implementation does not parse generic or structure-specific observations,
does not reinterpret SDMX as DDI, does not guess units, statistical grain, or
geography, and does not perform network access. It also does not validate a
DSD against an external registry or fetch an external codelist.

## Proposed main integration

After review, the source layer can use the following bounded sequence:

1. Preserve the SDMX Structure response through the existing P07/P12 raw-byte
   and revision path.
2. Call `inspect_sdmx_structure(raw_bytes, limits=...)` from the official SDMX
   metadata lane.
3. Persist or pass `inspection.mappings` as source metadata descriptors, keyed
   by the source revision and the explicit Dataflow/DSD references.
4. Use `mapping.fields` to build a reviewed parser/table mapping. Keep source
   labels and reviewed/canonical names separate; require an explicit review for
   any semantic mapping.
5. Keep observations on the existing data lane. This module should not be
   invoked as the DDI parser and should not make metadata-only content look like
   a successfully materialized table.

No registry, source-profile, or package export changes are included here so the
integration owner can choose the right parser-selection and persistence boundary.

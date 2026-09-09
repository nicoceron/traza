"""Bounded, metadata-only inspection for SDMX-ML 2.1 Structure messages.

This module deliberately does not parse SDMX data messages.  It extracts the
small structural slice needed to map a dataflow to its DSD and to expose the
explicit field semantics declared by that DSD.  The parser keeps source
references and labels; it does not approve metadata or infer statistical
meaning that is not stated by the message.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from typing import Final, Literal

from defusedxml import ElementTree as et
from defusedxml.common import DefusedXmlException

from cpdi_contracts import ResourceLimitExceeded, UnsupportedResource

MESSAGE_NAMESPACE: Final = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message"
STRUCTURE_NAMESPACE: Final = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure"
COMMON_NAMESPACE: Final = "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common"
XML_NAMESPACE: Final = "http://www.w3.org/XML/1998/namespace"

SdmxComponentRole = Literal[
    "dimension",
    "time_dimension",
    "measure_dimension",
    "attribute",
    "primary_measure",
]
SdmxRelationshipKind = Literal["none", "group", "dimensions", "primary_measure"]
SdmxRepresentationKind = Literal["codelist", "concept_scheme"]

_ALLOWED_NAMESPACES = frozenset({"", MESSAGE_NAMESPACE, STRUCTURE_NAMESPACE, COMMON_NAMESPACE})
_VERSION_NAMESPACE = re.compile(
    r"^http://www\.sdmx\.org/resources/sdmxml/schemas/v(?P<version>[^/]+)/"
    r"(?P<package>[^/]+)$"
)
_TRUNCATION_ERRORS = ("no element found", "unclosed token", "unclosed CDATA section")


@dataclass(frozen=True, slots=True)
class SdmxStructureLimits:
    """Hard limits applied before and during a structure inspection."""

    max_bytes: int = 8_000_000
    max_nodes: int = 50_000
    max_depth: int = 64
    max_text_chars: int = 1_000_000
    max_codes: int = 25_000

    def __post_init__(self) -> None:
        for name in ("max_bytes", "max_nodes", "max_depth", "max_text_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if type(self.max_codes) is not int or self.max_codes < 0:
            raise ValueError("max_codes must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class SdmxReference:
    """A source reference with no defaulted or guessed identity fields."""

    id: str | None
    agency_id: str | None
    version: str | None
    namespace_uri: str
    urn: str | None = None
    maintainable_parent_id: str | None = None
    maintainable_parent_version: str | None = None
    reference_class: str | None = None
    package: str | None = None


@dataclass(frozen=True, slots=True)
class SdmxText:
    """One bounded, source-provided localized label."""

    value: str
    language: str | None = None


@dataclass(frozen=True, slots=True)
class SdmxCode:
    """One codelist code and its optional explicit parent."""

    id: str
    names: tuple[SdmxText, ...]
    parent_id: str | None = None


@dataclass(frozen=True, slots=True)
class SdmxCodelistDescriptor:
    """A codelist definition embedded in the Structure message."""

    reference: SdmxReference
    names: tuple[SdmxText, ...]
    codes: tuple[SdmxCode, ...]


@dataclass(frozen=True, slots=True)
class SdmxAttributeRelationship:
    """Explicit attachment relationship declared for an attribute."""

    kind: SdmxRelationshipKind
    component_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SdmxFieldDescriptor:
    """One DSD field with only source-declared structural semantics."""

    component_id: str
    role: SdmxComponentRole
    position: int | None
    concept_ref: SdmxReference
    codelist_ref: SdmxReference | None = None
    enumeration_ref: SdmxReference | None = None
    representation_kind: SdmxRepresentationKind | None = None
    assignment_status: str | None = None
    attribute_relationship: SdmxAttributeRelationship | None = None


@dataclass(frozen=True, slots=True)
class SdmxDataStructureDescriptor:
    """A DSD split into the lists defined by the SDMX 2.1 Structure schema."""

    reference: SdmxReference
    names: tuple[SdmxText, ...]
    dimensions: tuple[SdmxFieldDescriptor, ...]
    attributes: tuple[SdmxFieldDescriptor, ...]
    measures: tuple[SdmxFieldDescriptor, ...]


@dataclass(frozen=True, slots=True)
class SdmxDataflowDescriptor:
    """A Dataflow and its explicit DSD reference."""

    reference: SdmxReference
    names: tuple[SdmxText, ...]
    structure_ref: SdmxReference


@dataclass(frozen=True, slots=True)
class SdmxSourceMappingDescriptor:
    """Resolved metadata-only mapping from one Dataflow to one DSD."""

    dataflow: SdmxDataflowDescriptor
    data_structure: SdmxDataStructureDescriptor
    fields: tuple[SdmxFieldDescriptor, ...]


@dataclass(frozen=True, slots=True)
class SdmxStructureInspection:
    """Bounded output of :func:`inspect_sdmx_structure`."""

    version: Literal["2.1"]
    message_namespace_uri: str
    structure_namespace_uri: str
    dataflows: tuple[SdmxDataflowDescriptor, ...]
    data_structures: tuple[SdmxDataStructureDescriptor, ...]
    codelists: tuple[SdmxCodelistDescriptor, ...]
    mappings: tuple[SdmxSourceMappingDescriptor, ...]
    node_count: int
    max_depth_observed: int
    code_count: int


@dataclass
class _Budget:
    limits: SdmxStructureLimits
    node_count: int = 0
    text_chars: int = 0
    code_count: int = 0
    max_depth_observed: int = 0

    def observe_start(self, element: et.Element, depth: int) -> None:
        """Account for a start event before the parser descends further."""

        self.node_count += 1
        self.max_depth_observed = max(self.max_depth_observed, depth)
        if self.node_count > self.limits.max_nodes:
            raise ResourceLimitExceeded(
                "SDMX XML node limit exceeded.",
                code="SDMX_NODE_LIMIT",
                details={"limit": self.limits.max_nodes},
            )
        if depth > self.limits.max_depth:
            raise ResourceLimitExceeded(
                "SDMX XML depth limit exceeded.",
                code="SDMX_DEPTH_LIMIT",
                details={"limit": self.limits.max_depth},
            )
        self._add_text(*element.attrib.values())
        if _local_name(element.tag) == "Code":
            self.code_count += 1
            if self.code_count > self.limits.max_codes:
                raise ResourceLimitExceeded(
                    "SDMX codelist code limit exceeded.",
                    code="SDMX_CODE_LIMIT",
                    details={"limit": self.limits.max_codes},
                )

    def observe_end(self, element: et.Element) -> None:
        """Account for text once the secure parser has populated the element."""

        self._add_text(element.text, element.tail)

    def _add_text(self, *values: str | None) -> None:
        for value in values:
            if value:
                self.text_chars += len(value)
                if self.text_chars > self.limits.max_text_chars:
                    raise ResourceLimitExceeded(
                        "SDMX XML text limit exceeded.",
                        code="SDMX_TEXT_LIMIT",
                        details={"limit": self.limits.max_text_chars},
                    )


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _namespace(tag: object) -> str:
    if not isinstance(tag, str) or not tag.startswith("{"):
        return ""
    return tag[1:].split("}", 1)[0]


def _is_allowed(element: et.Element) -> bool:
    return _namespace(element.tag) in _ALLOWED_NAMESPACES


def _children(element: et.Element, name: str) -> tuple[et.Element, ...]:
    return tuple(
        child for child in list(element) if _local_name(child.tag) == name and _is_allowed(child)
    )


def _first_child(element: et.Element, name: str) -> et.Element | None:
    children = _children(element, name)
    if len(children) > 1:
        raise UnsupportedResource(
            "SDMX Structure contains an ambiguous component.", code="SDMX_STRUCTURE_AMBIGUOUS"
        )
    return children[0] if children else None


def _descendants(root: et.Element, name: str) -> tuple[et.Element, ...]:
    return tuple(
        element
        for element in root.iter()
        if element is not root and _local_name(element.tag) == name and _is_allowed(element)
    )


def _attribute(element: et.Element, name: str) -> str | None:
    value = element.attrib.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _text(element: et.Element) -> str:
    return "".join(element.itertext()).strip()


def _texts(element: et.Element) -> tuple[SdmxText, ...]:
    output: list[SdmxText] = []
    for name in _children(element, "Name"):
        value = _text(name)
        if value:
            output.append(
                SdmxText(
                    value=value,
                    language=name.attrib.get(f"{{{XML_NAMESPACE}}}lang")
                    or _attribute(name, "lang"),
                )
            )
    return tuple(output)


def _raise_unsupported(message: str, code: str) -> None:
    raise UnsupportedResource(message, code=code)


def _version_or_none(namespace_uri: str) -> str | None:
    match = _VERSION_NAMESPACE.fullmatch(namespace_uri)
    return match.group("version") if match else None


def _validate_namespaces(root: et.Element) -> None:
    for element in root.iter():
        namespace_uri = _namespace(element.tag)
        version = _version_or_none(namespace_uri)
        if version is not None and version != "2_1":
            _raise_unsupported(
                "Only SDMX-ML 2.1 namespaces are supported.", "SDMX_UNSUPPORTED_VERSION"
            )


def _parse_reference(container: et.Element, *, required: bool) -> SdmxReference | None:
    references = tuple(
        element
        for element in container.iter()
        if element is not container and _local_name(element.tag) == "Ref" and _is_allowed(element)
    )
    urns = tuple(
        element
        for element in container.iter()
        if element is not container and _local_name(element.tag) == "URN" and _is_allowed(element)
    )
    if len(references) > 1 or len(urns) > 1:
        _raise_unsupported(
            "SDMX reference contains multiple identities.", "SDMX_REFERENCE_AMBIGUOUS"
        )
    if references:
        ref = references[0]
        ref_id = _attribute(ref, "id")
        if ref_id is None:
            _raise_unsupported("SDMX reference is missing its id.", "SDMX_REFERENCE_MISSING")
        return SdmxReference(
            id=ref_id,
            agency_id=_attribute(ref, "agencyID"),
            version=_attribute(ref, "version"),
            namespace_uri=STRUCTURE_NAMESPACE,
            urn=_text(urns[0]) if urns else None,
            maintainable_parent_id=_attribute(ref, "maintainableParentID"),
            maintainable_parent_version=_attribute(ref, "maintainableParentVersion"),
            reference_class=_attribute(ref, "class"),
            package=_attribute(ref, "package"),
        )
    if urns:
        urn = _text(urns[0])
        if not urn:
            _raise_unsupported("SDMX URN reference is empty.", "SDMX_REFERENCE_MISSING")
        return SdmxReference(
            id=None,
            agency_id=None,
            version=None,
            namespace_uri=STRUCTURE_NAMESPACE,
            urn=urn,
        )
    if required:
        _raise_unsupported("SDMX reference is missing.", "SDMX_REFERENCE_MISSING")
    return None


def _maintainable_reference(element: et.Element, kind: str) -> SdmxReference:
    ref_id = _attribute(element, "id")
    if ref_id is None:
        _raise_unsupported(f"SDMX {kind} is missing its id.", "SDMX_MAINTAINABLE_ID_MISSING")
    return SdmxReference(
        id=ref_id,
        agency_id=_attribute(element, "agencyID"),
        version=_attribute(element, "version"),
        namespace_uri=STRUCTURE_NAMESPACE,
        urn=_attribute(element, "urn"),
        maintainable_parent_id=_attribute(element, "maintainableParentID"),
        maintainable_parent_version=_attribute(element, "maintainableParentVersion"),
        reference_class=_attribute(element, "class"),
        package=_attribute(element, "package"),
    )


def _parse_position(element: et.Element) -> int | None:
    raw = _attribute(element, "position")
    if raw is None:
        return None
    try:
        position = int(raw)
    except ValueError as error:
        raise UnsupportedResource(
            "SDMX dimension position is invalid.", code="SDMX_POSITION_INVALID"
        ) from error
    if position < 1:
        raise UnsupportedResource(
            "SDMX dimension position must be positive.", code="SDMX_POSITION_INVALID"
        )
    return position


def _validate_dimension_positions(dimensions: tuple[SdmxFieldDescriptor, ...]) -> None:
    seen: set[int] = set()
    previous: int | None = None
    for dimension in dimensions:
        position = dimension.position
        if position is None:
            continue
        if position in seen or (previous is not None and position <= previous):
            raise UnsupportedResource(
                "SDMX dimension positions do not define an unambiguous order.",
                code="SDMX_POSITION_AMBIGUOUS",
            )
        seen.add(position)
        previous = position


def _parse_relationship(attribute: et.Element) -> SdmxAttributeRelationship | None:
    relationship = _first_child(attribute, "AttributeRelationship")
    if relationship is None:
        return None
    children = tuple(child for child in list(relationship) if _is_allowed(child))
    if not children:
        _raise_unsupported(
            "SDMX attribute relationship is missing or ambiguous.",
            "SDMX_ATTRIBUTE_RELATIONSHIP_INVALID",
        )
    child_names = {_local_name(child.tag) for child in children}
    if child_names == {"Dimension"}:
        return SdmxAttributeRelationship(
            kind="dimensions",
            component_ids=tuple(
                identifier
                for child in children
                for identifier in _relationship_ids(child, "SDMX_DIMENSION_REFERENCE_MISSING")
            ),
        )
    if len(children) != 1:
        _raise_unsupported(
            "SDMX attribute relationship is ambiguous.", "SDMX_ATTRIBUTE_RELATIONSHIP_INVALID"
        )
    child = children[0]
    name = _local_name(child.tag)
    if name == "None":
        return SdmxAttributeRelationship(kind="none")
    if name == "PrimaryMeasure":
        return SdmxAttributeRelationship(kind="primary_measure")
    if name == "Group":
        return SdmxAttributeRelationship(
            kind="group", component_ids=_relationship_ids(child, "SDMX_GROUP_REFERENCE_MISSING")
        )
    _raise_unsupported(
        "SDMX attribute relationship type is unsupported.",
        "SDMX_ATTRIBUTE_RELATIONSHIP_UNSUPPORTED",
    )


def _relationship_ids(element: et.Element, code: str) -> tuple[str, ...]:
    candidates = (element, *tuple(child for child in list(element) if _is_allowed(child)))
    identifiers: list[str] = []
    for candidate in candidates:
        if _local_name(candidate.tag) not in {"Dimension", "Group", "PrimaryMeasure", "Ref"}:
            continue
        value = _attribute(candidate, "id")
        if value is not None:
            identifiers.append(value)
    if not identifiers:
        _raise_unsupported("SDMX relationship reference is missing.", code)
    return tuple(identifiers)


def _parse_field(element: et.Element, role: SdmxComponentRole) -> SdmxFieldDescriptor:
    identity = _first_child(element, "ConceptIdentity")
    if identity is None:
        _raise_unsupported(
            "SDMX DSD component has no ConceptIdentity.", "SDMX_CONCEPT_REFERENCE_MISSING"
        )
    concept_ref = _parse_reference(identity, required=True)
    if concept_ref is None:
        _raise_unsupported(
            "SDMX DSD component has no ConceptIdentity reference.",
            "SDMX_CONCEPT_REFERENCE_MISSING",
        )

    representation = _first_child(element, "LocalRepresentation")
    codelist_ref: SdmxReference | None = None
    enumeration_ref: SdmxReference | None = None
    representation_kind: SdmxRepresentationKind | None = None
    if representation is not None:
        enumeration = _first_child(representation, "Enumeration")
        if enumeration is not None:
            enumeration_ref = _parse_reference(enumeration, required=True)
            if enumeration_ref is not None:
                representation_kind = (
                    "concept_scheme" if role == "measure_dimension" else "codelist"
                )
                if representation_kind == "codelist":
                    codelist_ref = enumeration_ref
    if role == "measure_dimension" and enumeration_ref is None:
        _raise_unsupported(
            "SDMX measure dimension has no concept-scheme enumeration.",
            "SDMX_MEASURE_DIMENSION_ENUMERATION_MISSING",
        )
    if role == "time_dimension" and enumeration_ref is not None:
        _raise_unsupported(
            "SDMX time dimension cannot use a coded enumeration.",
            "SDMX_TIME_DIMENSION_ENUMERATION_UNSUPPORTED",
        )

    explicit_id = _attribute(element, "id")
    fixed_id = {
        "time_dimension": "TIME_PERIOD",
        "primary_measure": "OBS_VALUE",
    }.get(role)
    if _local_name(element.tag) == "ReportingYearStartDay":
        fixed_id = "REPORTING_YEAR_START_DAY"
    if fixed_id is not None:
        if explicit_id is not None and explicit_id != fixed_id:
            _raise_unsupported(
                "SDMX fixed component id does not match its component type.",
                "SDMX_FIXED_COMPONENT_ID_INVALID",
            )
        component_id = fixed_id
    else:
        component_id = explicit_id or concept_ref.id
        if component_id is None:
            _raise_unsupported(
                "SDMX component identity cannot determine an id.", "SDMX_COMPONENT_ID_MISSING"
            )

    assignment_status = _attribute(element, "assignmentStatus") if role == "attribute" else None
    relationship = _parse_relationship(element) if role == "attribute" else None
    return SdmxFieldDescriptor(
        component_id=component_id,
        role=role,
        position=_parse_position(element)
        if role in {"dimension", "time_dimension", "measure_dimension"}
        else None,
        concept_ref=concept_ref,
        codelist_ref=codelist_ref,
        enumeration_ref=enumeration_ref,
        representation_kind=representation_kind,
        assignment_status=assignment_status,
        attribute_relationship=relationship,
    )


def _ensure_unique(items: tuple[object, ...], key) -> None:
    seen: set[object] = set()
    for item in items:
        value = key(item)
        if value in seen:
            _raise_unsupported("SDMX Structure contains a duplicate identity.", "SDMX_DUPLICATE_ID")
        seen.add(value)


def _reference_key(
    reference: SdmxReference,
) -> tuple[str | None, ...]:
    return (
        reference.namespace_uri,
        reference.agency_id,
        reference.maintainable_parent_id,
        reference.maintainable_parent_version,
        reference.id,
        reference.version,
        reference.reference_class,
        reference.package,
        reference.urn,
    )


def _reference_matches(requested: SdmxReference, candidate: SdmxReference) -> bool:
    if requested.id is None or candidate.id != requested.id:
        return False
    for field in ("maintainable_parent_id", "maintainable_parent_version"):
        requested_value = getattr(requested, field)
        if requested_value is not None and getattr(candidate, field) != requested_value:
            return False
    for field in (
        "namespace_uri",
        "agency_id",
        "version",
        "reference_class",
        "package",
        "urn",
    ):
        requested_value = getattr(requested, field)
        candidate_value = getattr(candidate, field)
        if requested_value is not None and candidate_value is not None:
            if requested_value != candidate_value:
                return False
    return True


def _parse_dataflows(root: et.Element) -> tuple[SdmxDataflowDescriptor, ...]:
    output: list[SdmxDataflowDescriptor] = []
    for element in _descendants(root, "Dataflow"):
        structure = _first_child(element, "Structure")
        if structure is None:
            _raise_unsupported(
                "SDMX Dataflow has no DSD Structure reference.",
                "SDMX_DATAFLOW_STRUCTURE_REFERENCE_MISSING",
            )
        structure_ref = _parse_reference(structure, required=True)
        if structure_ref is None:
            _raise_unsupported(
                "SDMX Dataflow has no DSD reference.", "SDMX_DATAFLOW_STRUCTURE_REFERENCE_MISSING"
            )
        output.append(
            SdmxDataflowDescriptor(
                reference=_maintainable_reference(element, "Dataflow"),
                names=_texts(element),
                structure_ref=structure_ref,
            )
        )
    result = tuple(output)
    _ensure_unique(result, lambda item: _reference_key(item.reference))
    return result


def _parse_data_structures(root: et.Element) -> tuple[SdmxDataStructureDescriptor, ...]:
    output: list[SdmxDataStructureDescriptor] = []
    for element in _descendants(root, "DataStructure"):
        components = _first_child(element, "DataStructureComponents")
        if components is None:
            _raise_unsupported(
                "SDMX DataStructure has no component lists.", "SDMX_DSD_COMPONENTS_MISSING"
            )
        dimension_list = _first_child(components, "DimensionList")
        measure_list = _first_child(components, "MeasureList")
        if dimension_list is None or measure_list is None:
            _raise_unsupported(
                "SDMX DataStructure is missing a dimension or measure list.",
                "SDMX_DSD_LIST_MISSING",
            )

        dimensions: list[SdmxFieldDescriptor] = []
        dimension_roles: dict[str, SdmxComponentRole] = {
            "Dimension": "dimension",
            "TimeDimension": "time_dimension",
            "MeasureDimension": "measure_dimension",
        }
        for child in list(dimension_list):
            role = dimension_roles.get(_local_name(child.tag))
            if role is not None and _is_allowed(child):
                dimensions.append(_parse_field(child, role))
        if not dimensions:
            _raise_unsupported(
                "SDMX DataStructure has no dimensions.", "SDMX_DSD_DIMENSIONS_MISSING"
            )
        _validate_dimension_positions(tuple(dimensions))
        measures = tuple(
            _parse_field(child, "primary_measure")
            for child in _children(measure_list, "PrimaryMeasure")
        )
        if len(measures) != 1:
            _raise_unsupported(
                "SDMX DataStructure must declare exactly one primary measure.",
                "SDMX_PRIMARY_MEASURE_INVALID",
            )

        attribute_list = _first_child(components, "AttributeList")
        attributes = (
            tuple(
                _parse_field(child, "attribute")
                for child in list(attribute_list)
                if _local_name(child.tag) in {"Attribute", "ReportingYearStartDay"}
                and _is_allowed(child)
            )
            if attribute_list is not None
            else ()
        )
        fields = (*dimensions, *attributes, *measures)
        _ensure_unique(tuple(fields), lambda item: item.component_id)
        output.append(
            SdmxDataStructureDescriptor(
                reference=_maintainable_reference(element, "DataStructure"),
                names=_texts(element),
                dimensions=tuple(dimensions),
                attributes=attributes,
                measures=measures,
            )
        )
    result = tuple(output)
    _ensure_unique(result, lambda item: _reference_key(item.reference))
    return result


def _parse_parent_id(element: et.Element) -> str | None:
    parent = _first_child(element, "Parent")
    if parent is None:
        return None
    direct_id = _attribute(parent, "id")
    if direct_id is not None:
        return direct_id
    reference = _parse_reference(parent, required=True)
    if reference is None:
        _raise_unsupported("SDMX code parent reference is missing.", "SDMX_CODE_PARENT_MISSING")
    if reference.id is None:
        _raise_unsupported("SDMX code parent reference has no id.", "SDMX_CODE_PARENT_MISSING")
    return reference.id


def _parse_codelists(root: et.Element) -> tuple[SdmxCodelistDescriptor, ...]:
    output: list[SdmxCodelistDescriptor] = []
    for element in _descendants(root, "Codelist"):
        codes: list[SdmxCode] = []
        for code in _children(element, "Code"):
            code_id = _attribute(code, "id")
            if code_id is None:
                _raise_unsupported("SDMX Code is missing its id.", "SDMX_CODE_ID_MISSING")
            codes.append(SdmxCode(id=code_id, names=_texts(code), parent_id=_parse_parent_id(code)))
        codelist = SdmxCodelistDescriptor(
            reference=_maintainable_reference(element, "Codelist"),
            names=_texts(element),
            codes=tuple(codes),
        )
        _ensure_unique(codelist.codes, lambda item: item.id)
        output.append(codelist)
    result = tuple(output)
    _ensure_unique(result, lambda item: _reference_key(item.reference))
    return result


def _resolve_structure(
    reference: SdmxReference, structures: tuple[SdmxDataStructureDescriptor, ...]
) -> SdmxDataStructureDescriptor:
    if reference.id is None:
        _raise_unsupported(
            "SDMX Dataflow DSD reference has no resolvable id.", "SDMX_DSD_REFERENCE_MISSING"
        )
    matches = tuple(
        structure for structure in structures if _reference_matches(reference, structure.reference)
    )
    if not matches:
        _raise_unsupported(
            "SDMX Dataflow DSD reference is not present in the message.",
            "SDMX_DSD_REFERENCE_MISSING",
        )
    if len(matches) > 1:
        _raise_unsupported(
            "SDMX Dataflow DSD reference is ambiguous.", "SDMX_DSD_REFERENCE_AMBIGUOUS"
        )
    return matches[0]


def _parse_xml(payload: bytes, limits: SdmxStructureLimits) -> tuple[et.Element, _Budget]:
    if len(payload) > limits.max_bytes:
        raise ResourceLimitExceeded(
            "SDMX XML byte limit exceeded.",
            code="SDMX_BYTES_LIMIT",
            details={"limit": limits.max_bytes},
        )
    upper_payload = payload.upper()
    if b"<!DOCTYPE" in upper_payload or b"<!ENTITY" in upper_payload:
        raise UnsupportedResource(
            "SDMX XML DTD, entity, or external reference is forbidden.",
            code="SDMX_XML_DTD_OR_ENTITY_FORBIDDEN",
        )
    budget = _Budget(limits)
    source = BytesIO(payload)
    depth = 0
    root: et.Element | None = None
    try:
        events = et.iterparse(
            source,
            events=("start", "end"),
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
        for event, element in events:
            if event == "start":
                depth += 1
                if root is None:
                    root = element
                budget.observe_start(element, depth)
            else:
                budget.observe_end(element)
                depth -= 1
        if root is None:
            raise et.ParseError("no element found")
        return root, budget
    except DefusedXmlException as error:
        raise UnsupportedResource(
            "SDMX XML DTD, entity, or external reference is forbidden.",
            code="SDMX_XML_DTD_OR_ENTITY_FORBIDDEN",
        ) from error
    except ResourceLimitExceeded:
        raise
    except et.ParseError as error:
        message = str(error).casefold()
        code = (
            "SDMX_XML_TRUNCATED"
            if not payload.rstrip().endswith(b">")
            or any(item in message for item in _TRUNCATION_ERRORS)
            else "SDMX_XML_INVALID"
        )
        raise UnsupportedResource("SDMX XML could not be parsed.", code=code) from error
    finally:
        source.close()


def inspect_sdmx_structure(
    payload: bytes | bytearray | memoryview,
    *,
    limits: SdmxStructureLimits | None = None,
) -> SdmxStructureInspection:
    """Inspect one SDMX-ML 2.1 Structure message from bounded bytes.

    The result contains no observations and no raw XML.  A data message,
    another SDMX version, an incomplete structural reference, malformed XML,
    or any configured resource-limit violation fails explicitly.
    """

    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TypeError("payload must be bytes-like")
    active_limits = limits or SdmxStructureLimits()
    payload_size = payload.nbytes if isinstance(payload, memoryview) else len(payload)
    if payload_size > active_limits.max_bytes:
        raise ResourceLimitExceeded(
            "SDMX XML byte limit exceeded.",
            code="SDMX_BYTES_LIMIT",
            details={"limit": active_limits.max_bytes},
        )
    bounded_payload = bytes(payload)
    root, budget = _parse_xml(bounded_payload, active_limits)
    root_namespace = _namespace(root.tag)
    root_version = _version_or_none(root_namespace)
    if root_version is not None and root_version != "2_1":
        _raise_unsupported(
            "Only SDMX-ML 2.1 Structure messages are supported.", "SDMX_UNSUPPORTED_VERSION"
        )
    if _local_name(root.tag) != "Structure":
        _raise_unsupported(
            "Only SDMX-ML Structure messages are supported.", "SDMX_UNSUPPORTED_STRUCTURE"
        )
    if root_namespace != MESSAGE_NAMESPACE:
        _raise_unsupported(
            "SDMX Structure message namespace is unsupported.", "SDMX_UNSUPPORTED_STRUCTURE"
        )
    _validate_namespaces(root)

    unsupported_data_names = {
        "Data",
        "DataSet",
        "GenericData",
        "StructureSpecificData",
        "Series",
        "Obs",
        "Observation",
    }
    if any(_local_name(element.tag) in unsupported_data_names for element in root.iter()):
        _raise_unsupported(
            "SDMX data messages are not accepted by the metadata profiler.",
            "SDMX_DATA_MESSAGE_UNSUPPORTED",
        )

    dataflows = _parse_dataflows(root)
    data_structures = _parse_data_structures(root)
    codelists = _parse_codelists(root)
    if not dataflows and not data_structures and not codelists:
        _raise_unsupported(
            "SDMX Structure message contains no supported structure packages.",
            "SDMX_STRUCTURE_EMPTY",
        )

    mappings: list[SdmxSourceMappingDescriptor] = []
    for dataflow in dataflows:
        data_structure = _resolve_structure(dataflow.structure_ref, data_structures)
        mappings.append(
            SdmxSourceMappingDescriptor(
                dataflow=dataflow,
                data_structure=data_structure,
                fields=(
                    *data_structure.dimensions,
                    *data_structure.attributes,
                    *data_structure.measures,
                ),
            )
        )
    return SdmxStructureInspection(
        version="2.1",
        message_namespace_uri=MESSAGE_NAMESPACE,
        structure_namespace_uri=STRUCTURE_NAMESPACE,
        dataflows=dataflows,
        data_structures=data_structures,
        codelists=codelists,
        mappings=tuple(mappings),
        node_count=budget.node_count,
        max_depth_observed=budget.max_depth_observed,
        code_count=budget.code_count,
    )


__all__ = [
    "COMMON_NAMESPACE",
    "MESSAGE_NAMESPACE",
    "STRUCTURE_NAMESPACE",
    "SdmxAttributeRelationship",
    "SdmxCode",
    "SdmxCodelistDescriptor",
    "SdmxComponentRole",
    "SdmxDataStructureDescriptor",
    "SdmxDataflowDescriptor",
    "SdmxFieldDescriptor",
    "SdmxReference",
    "SdmxRelationshipKind",
    "SdmxRepresentationKind",
    "SdmxSourceMappingDescriptor",
    "SdmxStructureInspection",
    "SdmxStructureLimits",
    "SdmxText",
    "inspect_sdmx_structure",
]

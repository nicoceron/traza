"""Reviewed buyer-industry correspondences; a declaration never becomes a join.

The retained artifact ``reviewed/industry-crosswalk-v1.json`` (built by
``releases/native_stack_r1/build_industry_crosswalk.py``) records DANE's published
CIIU Rev. 4 A.C. 2022 hierarchy and explicit relations to other schemes, each with
its relation type, review status and evidence. Resolution follows only the official
hierarchy of the declared class plus one recorded relation: no scheme chaining, no
label matching. Pending or related relations stay discoverable, but only a reviewed
relation selects a sector pack and only a reviewed exact one could authorize a
calculation or join (C122). This module has no I/O beyond its own package resource.
"""

from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from importlib.resources import files
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.buyer_intent import BuyerIndustry, IndustryDeclaration
from cpdi_contracts.canonical import canonical_json_hash

RESOURCE = "reviewed/industry-crosswalk-v1.json"
# Pinned in code: an edited artifact without a reviewed code change fails closed.
CROSSWALK_SHA256 = "0570524e97e23cb44a8b23b09e7f0df7c50c63cb1c020754b7118faedf09d759"
SUPPORTED_SCHEME = "CIIU"
SUPPORTED_VERSION = "Rev. 4 A.C. 2022"

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Code = Annotated[str, Field(pattern=r"^(?:[A-U]|[0-9]{2,4})$")]
Identifier = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9.-]{0,79}$")]
RelationId = Annotated[str, Field(pattern=r"^ciiu-[0-9A-U]{1,4}--[a-z]+-[A-Za-z0-9+-]{1,40}$")]
Text = Annotated[str, Field(min_length=1, max_length=2000)]
Level = Literal["section", "division", "group", "class"]
RelationType = Literal["exact", "broader", "narrower", "related"]
ReviewStatus = Literal["reviewed", "pending_review", "rejected"]
TargetScheme = Literal["DANE-PIB-ACTIVIDAD", "CPDI-PAQUETE-SECTORIAL", "UNSPSC"]
Basis = Literal["official_grouping", "pack_scope", "roadmap_proposal", "same_activity_domain"]
RecipeId = Literal["tourism-register", "crop-supply"]
ResolutionStatus = Literal[
    "unknown",
    "scheme_not_covered",
    "version_not_covered",
    "code_not_in_classification",
    "resolved",
]
LEVEL_LENGTH = {"division": 2, "group": 3, "class": 4}
REVIEWED_BASES = frozenset({"official_grouping", "pack_scope"})


class CrosswalkModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ClassificationNode(CrosswalkModel):
    level: Level
    code: Code
    label: Text
    parent: Code | None


class Evidence(CrosswalkModel):
    evidence_id: Identifier
    kind: Literal["official_document", "retained_artifact", "official_index", "repository_document"]
    title: Text
    locator: Text
    sha256: Digest | None
    observed_on: date
    quotes: Annotated[list[Text], Field(min_length=1, max_length=5)]


class Relation(CrosswalkModel):
    relation_id: RelationId
    source_level: Level
    source_code: Code
    target_scheme: TargetScheme
    target_code: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9+-]{0,39}$")]
    relation: RelationType
    status: ReviewStatus
    basis: Basis
    evidence_ids: Annotated[list[Identifier], Field(min_length=1, max_length=5)]
    note: Annotated[str, Field(max_length=500)]


class SectorPack(CrosswalkModel):
    code: Identifier
    label: Text
    executable: bool
    recipe_id: RecipeId | None
    source_ids: list[Text]
    scope: Text
    limitations: Annotated[list[Text], Field(min_length=1, max_length=5)]
    evidence_ids: Annotated[list[Identifier], Field(min_length=1, max_length=5)]

    @model_validator(mode="after")
    def runnable(self) -> Self:
        if self.executable != (self.recipe_id is not None) or self.executable != bool(
            self.source_ids
        ):
            raise ValueError("CROSSWALK_PACK_INVALID")
        return self


class Target(CrosswalkModel):
    scheme: Literal["DANE-PIB-ACTIVIDAD", "UNSPSC"]
    code: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9+-]{0,39}$")]
    label: Text


class SchemeInfo(CrosswalkModel):
    scheme: TargetScheme
    version: Text
    title: Text


class SourceScheme(CrosswalkModel):
    scheme: Literal["CIIU"]
    version: Literal["Rev. 4 A.C. 2022"]
    title: Text
    publisher: Literal["DANE"]
    evidence_id: Identifier
    counts: dict[Level, Annotated[int, Field(ge=1)]]


class Unmapped(CrosswalkModel):
    source_level: Level
    source_code: Code
    target_scheme: TargetScheme
    reason: Text


class IndustryCrosswalk(CrosswalkModel):
    schema_version: Literal["industry-crosswalk/1"]
    crosswalk_version: Literal["ciiu-rev4ac2022-cpdi/1"]
    reviewed_on: date
    source: SourceScheme
    target_schemes: Annotated[list[SchemeInfo], Field(min_length=3, max_length=3)]
    targets: list[Target]
    packs: list[SectorPack]
    nodes: Annotated[list[ClassificationNode], Field(max_length=2000)]
    relations: Annotated[list[Relation], Field(max_length=500)]
    unmapped: list[Unmapped]
    evidence: list[Evidence]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("CROSSWALK_HASH_MISMATCH")
        nodes = {(item.level, item.code): item for item in self.nodes}
        if len(nodes) != len(self.nodes) or {
            level: sum(1 for key in nodes if key[0] == level) for level in self.source.counts
        } != dict(self.source.counts):
            raise ValueError("CROSSWALK_STRUCTURE_INVALID")
        for item in self.nodes:
            # The code itself encodes the hierarchy below a section; the section is explicit.
            parent = {
                "section": None,
                "division": ("section", item.parent),
                "group": ("division", item.code[:2]),
                "class": ("group", item.code[:3]),
            }[item.level]
            if (
                (item.level == "section") != (item.parent is None)
                or (item.level == "section") != item.code.isalpha()
                or (item.level != "section" and len(item.code) != LEVEL_LENGTH[item.level])
                or (parent and (parent not in nodes or parent[1] != item.parent))
            ):
                raise ValueError("CROSSWALK_STRUCTURE_INVALID")
        evidence = {item.evidence_id for item in self.evidence}
        packs = {item.code: item for item in self.packs}
        targets = {(item.scheme, item.code) for item in self.targets}
        if len(evidence) != len(self.evidence) or len(packs) != len(self.packs):
            raise ValueError("CROSSWALK_IDENTITY_DUPLICATE")
        if (
            not {value for item in (*self.relations, *self.packs) for value in item.evidence_ids}
            | {self.source.evidence_id}
            <= evidence
        ):
            raise ValueError("CROSSWALK_EVIDENCE_UNKNOWN")
        seen: set[str] = set()
        for item in self.relations:
            known = (
                item.target_code in packs
                if item.target_scheme == "CPDI-PAQUETE-SECTORIAL"
                else (item.target_scheme, item.target_code) in targets
            )
            if (
                item.relation_id in seen
                or (item.source_level, item.source_code) not in nodes
                or not known
                or not set(item.evidence_ids) <= evidence
                # Review must rest on official structure or a retained official artifact.
                or (item.status == "reviewed") != (item.basis in REVIEWED_BASES)
                # No official CIIU-UNSPSC correspondence exists; never a reviewed relation.
                or (item.target_scheme == "UNSPSC" and item.status == "reviewed")
                or (
                    item.basis == "pack_scope"
                    and (item.target_code not in packs or not packs[item.target_code].executable)
                )
            ):
                raise ValueError("CROSSWALK_RELATION_INVALID")
            seen.add(item.relation_id)
        return self


class IndustryMatch(CrosswalkModel):
    """One recorded relation reached through the declared class or an official ancestor."""

    relation_id: RelationId
    target_scheme: TargetScheme
    target_code: str
    target_label: Text
    relation: RelationType
    status: ReviewStatus
    basis: Basis
    via_level: Level
    via_code: Code
    selects_pack: bool
    authorizes_join: bool


class ClassMatches(CrosswalkModel):
    code: Annotated[str, Field(pattern=r"^[0-9]{4}$")]
    matches: list[IndustryMatch]


class IndustryResolution(CrosswalkModel):
    """What the declared buyer industry selects; never a verified industry membership."""

    crosswalk_version: Literal["ciiu-rev4ac2022-cpdi/1"]
    status: ResolutionStatus
    declared_scheme: str | None
    declared_version: str | None
    declared_code: str | None
    path: list[ClassificationNode]
    matches: list[IndustryMatch]
    selected_packs: list[Identifier]
    reason: Text


@lru_cache(maxsize=1)
def load_industry_crosswalk() -> IndustryCrosswalk:
    raw = files("cpdi_contracts").joinpath(RESOURCE).read_text(encoding="utf-8")
    value = IndustryCrosswalk.model_validate(json.loads(raw))
    if value.sha256 != CROSSWALK_SHA256:
        raise ValueError("CROSSWALK_VERSION_UNREVIEWED")
    return value


def _derived(relation: RelationType, via_level: Level) -> RelationType:
    """An ancestor's exact or broader target is broader than the class; never exact."""
    if via_level == "class":
        return relation
    return "broader" if relation in {"exact", "broader"} else "related"


@lru_cache(maxsize=1)
def _class_matches() -> dict[str, tuple[IndustryMatch, ...]]:
    crosswalk = load_industry_crosswalk()
    nodes = {(item.level, item.code): item for item in crosswalk.nodes}
    packs = {item.code: item for item in crosswalk.packs}
    labels = {(item.scheme, item.code): item.label for item in crosswalk.targets}
    by_source: dict[tuple[str, str], list[Relation]] = {}
    for item in crosswalk.relations:
        by_source.setdefault((item.source_level, item.source_code), []).append(item)
    result: dict[str, tuple[IndustryMatch, ...]] = {}
    for item in crosswalk.nodes:
        if item.level != "class":
            continue
        division = nodes[("division", item.code[:2])]
        ancestry = (
            ("class", item.code),
            ("group", item.code[:3]),
            ("division", item.code[:2]),
            ("section", division.parent),
        )
        matches: list[IndustryMatch] = []
        for level, code in ancestry:
            for relation in by_source.get((level, code), []):
                derived = _derived(relation.relation, level)
                pack = packs.get(relation.target_code)
                reviewed = relation.status == "reviewed"
                matches.append(
                    IndustryMatch(
                        relation_id=relation.relation_id,
                        target_scheme=relation.target_scheme,
                        target_code=relation.target_code,
                        target_label=pack.label
                        if relation.target_scheme == "CPDI-PAQUETE-SECTORIAL"
                        else labels[(relation.target_scheme, relation.target_code)],
                        relation=derived,
                        status=relation.status,
                        basis=relation.basis,
                        via_level=level,
                        via_code=code,
                        selects_pack=bool(
                            relation.target_scheme == "CPDI-PAQUETE-SECTORIAL"
                            and reviewed
                            and pack is not None
                            and pack.executable
                            and derived in {"exact", "broader"}
                        ),
                        authorizes_join=reviewed and derived == "exact",
                    )
                )
        result[item.code] = tuple(matches)
    return result


def class_matches() -> list[ClassMatches]:
    """Precomputed per-class matches, so a browser never re-derives a relation."""
    return [
        ClassMatches(code=code, matches=list(matches))
        for code, matches in sorted(_class_matches().items())
    ]


def resolve_industry(industry: BuyerIndustry | None) -> IndustryResolution:
    crosswalk = load_industry_crosswalk()
    base = {"crosswalk_version": crosswalk.crosswalk_version, "path": [], "matches": []}
    if not isinstance(industry, IndustryDeclaration):
        return IndustryResolution(
            **base,
            status="unknown",
            declared_scheme=None,
            declared_version=None,
            declared_code=None,
            selected_packs=[],
            reason="Industria del comprador desconocida explícitamente; no se selecciona un "
            "paquete sectorial.",
        )
    declared = {
        "declared_scheme": industry.scheme,
        "declared_version": industry.version,
        "declared_code": industry.code,
    }
    if industry.scheme != SUPPORTED_SCHEME:
        return IndustryResolution(
            **base,
            **declared,
            status="scheme_not_covered",
            selected_packs=[],
            reason="Solo la CIIU Rev. 4 A.C. 2022 tiene correspondencias revisadas; la "
            "relación ISIC-CIIU no se infiere.",
        )
    if industry.version != SUPPORTED_VERSION:
        return IndustryResolution(
            **base,
            **declared,
            status="version_not_covered",
            selected_packs=[],
            reason="La versión declarada no es la CIIU Rev. 4 A.C. 2022; las correlativas entre "
            "versiones no se aplican aquí.",
        )
    matches = _class_matches().get(industry.code)
    if matches is None:
        return IndustryResolution(
            **base,
            **declared,
            status="code_not_in_classification",
            selected_packs=[],
            reason="El código no es una clase de la estructura publicada de la CIIU Rev. 4 "
            "A.C. 2022.",
        )
    nodes = {(item.level, item.code): item for item in crosswalk.nodes}
    division = nodes[("division", industry.code[:2])]
    path = [
        nodes[("section", division.parent)],
        division,
        nodes[("group", industry.code[:3])],
        nodes[("class", industry.code)],
    ]
    return IndustryResolution(
        crosswalk_version=crosswalk.crosswalk_version,
        status="resolved",
        **declared,
        path=path,
        matches=list(matches),
        selected_packs=sorted({item.target_code for item in matches if item.selects_pack}),
        reason="Clase publicada; la declaración del cliente no verifica que el comprador "
        "pertenezca a ella.",
    )

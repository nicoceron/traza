// Isolated public relationship observations, not production source acceptance.
import { expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type { Relationship } from "../src/models";
import { companyRelationshipView, emptyRelationshipSelection, graphCounterparties, relationshipInspection } from "../src/company-relationships";
import { RelationshipWorkspace, type CompanyRelationshipView } from "../src/components/RelationshipWorkspace";

const row = (id: string, other: string, date?: string): Relationship => ({ relationship_id: id, source_entity_id: "subject", target_entity_id: other, relationship_type: "procurement", review_status: "source_asserted", valid_from: date, evidence: [{ evidence_id: `receipt-${id}`, evidence_type: "source_record", access_class: "public", source_revision_id: `revision-${id}`, uri: "https://example.org/source" }] });
const rows = [row("a", "Alpha", "2025-01-01"), row("b", "Alpha", "2026-01-01"), row("c", "Beta")];
const selected = { ...emptyRelationshipSelection("subject"), selected: "Alpha" };

it("shares the exact subject and filtered observation set across every relationship view", () => {
  const foreign = { ...row("foreign", "Alpha"), source_entity_id: "another-company" };
  const view = companyRelationshipView("subject", [...rows, foreign], { ...selected, filter: "alp" });
  expect(view.clusters.map(item => item.counterpartyId)).toEqual(["Alpha"]);
  expect(view.relationships.map(item => item.relationship_id)).toEqual(["a", "b"]);
  expect(view.timeline.map(item => item.relationship_id)).toEqual(["b", "a"]);
  expect(view.selected?.counterpartyId).toBe("Alpha");
  expect(relationshipInspection("subject", view.relationships, view.selected!).evidence.map(item => item.evidence_id)).toEqual(["receipt-a", "receipt-b"]);
});

it("invalidates a selection that belongs to another company, disappears, or is filtered out", () => {
  expect(companyRelationshipView("another-company", rows, selected).selected).toBeNull();
  expect(companyRelationshipView("subject", [rows[2]!], selected).selected).toBeNull();
  expect(companyRelationshipView("subject", rows, { ...selected, filter: "Beta" }).selected).toBeNull();
  expect(companyRelationshipView("another-company", rows, { ...selected, filter: "private filter" }).current.filter).toBe("");
});

it("never carries an old receipt into the selected counterpart's refreshed source view", () => {
  const old = companyRelationshipView("subject", rows, selected);
  const fresh = companyRelationshipView("subject", [row("new", "Alpha", "2026-10-02")], selected);
  expect(relationshipInspection("subject", old.relationships, old.selected!).evidence).toHaveLength(2);
  expect(relationshipInspection("subject", fresh.relationships, fresh.selected!).evidence.map(item => item.source_revision_id)).toEqual(["revision-new"]);
});

it("pins an explicit selection beyond the bounded graph without inflating the full set", () => {
  const view = companyRelationshipView("subject", Array.from({ length: 100 }, (_, i) => row(String(i), `Other-${String(i).padStart(3, "0")}`)), { ...selected, selected: "Other-099" });
  const shown = graphCounterparties(view.clusters, view.selected!.counterpartyId);
  expect(shown).toHaveLength(80);
  expect(new Set(shown.map(item => item.counterpartyId)).size).toBe(80);
  expect(shown.at(-1)!.counterpartyId).toBe("Other-099");
  expect(view.clusters).toHaveLength(100);
});

it("keeps undated observations and sorts deterministically without invented dates", () => {
  const view = companyRelationshipView("subject", rows, { ...selected, sort: "recent" });
  expect(view.clusters.map(item => item.counterpartyId)).toEqual(["Alpha", "Beta"]);
  expect(view.timeline.at(-1)!.valid_from).toBeUndefined();
});

it("renders keyboard-operable selection and the same selected chronology in both views", () => {
  const view: CompanyRelationshipView = { ...companyRelationshipView("subject", rows, selected), select: () => {}, update: () => {}, clear: () => {} };
  for (const mode of ["table", "network"] as const) {
    const html = renderToStaticMarkup(createElement(RelationshipWorkspace, { view, subjectId: "subject", subjectName: "Subject", mode }));
    expect(html).toContain("Seleccionada: ");
    expect(html).toContain('aria-pressed="true"');
    expect(html).toContain("Cronología de relaciones");
    expect(html).toContain("2 relaciones · página ");
    expect(html).toContain("Quitar selección");
    expect(html).not.toContain("receipt-c");
  }
});

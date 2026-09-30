// Isolated unit fixtures; not real suppliers, quotations or reviewers.
import { expect, it } from "vitest";
import { attributeAssessments, comparisonColumns, comparisonRows, normalizeDecimal, quoteBasis, relationshipHandoff } from "../src/shortlist-comparison";
import { initialContent, type Work, type WorkContent } from "../src/workflows";

const id = (letter: string) => "company-candidate-" + letter.repeat(64);
const quote = (receipt: string, total: string, extra: Partial<NonNullable<NonNullable<WorkContent["shortlist"]>["candidates"][number]["quote"]>> = {}) => ({ origin: "customer_record" as const, receipt, currency: "COP", quantity: "10", unit: "litro", total, tax_basis: "IVA incluido", delivery_basis: "Bogotá planta", incoterm: "No aplica", quoted_on: "2026-09-01", valid_until: "2026-12-31", ...extra });
const candidate = (evidence: string, value: ReturnType<typeof quote> | null) => ({ evidence_id: evidence, identity: "source_observation" as const, identity_receipt: "", capability: "", capability_receipt: "", operating_site: "", certificate_holder: "", certificate_scope: "", certificate_expiry: null, certificate_receipt: "", delivery_evidence: "", unknowns: "", quote: value });
function work(revision = 3, changes: Partial<NonNullable<WorkContent["shortlist"]>> = {}, updatedBy = "actor-c"): Work {
  const content = initialContent("owner-test");
  content.scope = { ...content.scope, question: "Comparar proveedores aislados", geography: "Bogotá", as_of: "2026-09-30", specification: "Especificación privada aislada" };
  content.shortlist = { status: "selected", selected_id: "we-b", rationale: "Selección de prueba", candidates: [candidate("we-a", quote("Receipt-A-private", "1000")), candidate("we-b", quote("Receipt-B-private", "900.0")), candidate("we-c", null)], ...changes };
  return { case_id: "case-test", tenant_id: "tenant-test", kind: "shortlist", revision, title: "Lista aislada", content, evidence: ["a", "b", "c"].map(letter => ({ evidence_id: `we-${letter}`, kind: "directory" as const, source_identity: id(letter), source_revision: "rev", observed_at: "2026-09-01T00:00:00Z", complete: true, payload: { name: `Proveedor ${letter.toUpperCase()} aislado`, identifier_masked: "******123", source_ids: ["test"] }, sha256: "0".repeat(64) })), updated_by: updatedBy, updated_at: "2026-09-30T00:00:00Z", decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null, sha256: "1".repeat(64) };
}
const cell = (rows: ReturnType<typeof comparisonRows>, key: string, index: number) => rows.find(row => row.key === key)!.cells[index]!;

it("never shows a missing price as zero and never ranks incompatible or incomplete bases", () => {
  const value = work(); const columns = comparisonColumns(value);
  const rows = comparisonRows(value, columns, { comparable: false, reasons: ["QUOTE_MISSING"], ranking: [] }, null);
  expect(cell(rows, "quote", 2)).toMatchObject({ text: "Sin cotización", tone: "missing" });
  expect(rows.flatMap(row => row.cells).some(item => /^(?:[A-Z]{3} )?0(?:\.0+)?$/.test(item.text.trim()))).toBe(false);
  expect(cell(rows, "comparability", 0).text).toContain("sin orden");
  expect(cell(rows, "comparability", 0).detail).toContain("al menos un candidato no tiene cotización");
  // Equal decimal quantities share a basis; a different unit is a separate basis.
  expect(quoteBasis(quote("x", "1", { quantity: "10.00" }))).toBe(quoteBasis(quote("y", "2")));
  expect(quoteBasis(quote("x", "1", { unit: "galón" }))).not.toBe(quoteBasis(quote("y", "2")));
  expect(normalizeDecimal("010.500")).toBe("10.5");
});

it("uses only the authoritative server ranking when bases are comparable", () => {
  const value = work(3, { candidates: [candidate("we-a", quote("Receipt-A-private", "1000")), candidate("we-b", quote("Receipt-B-private", "900"))] });
  const rows = comparisonRows(value, comparisonColumns(value), { comparable: true, reasons: [], ranking: [{ evidence_id: "we-b", total: "900", unit_price: "90" }, { evidence_id: "we-a", total: "1000", unit_price: "100" }] }, null);
  expect(cell(rows, "comparability", 1)).toMatchObject({ text: "Posición 1 de 2 por valor total", tone: "known" });
  expect(cell(rows, "comparability", 1).detail).toContain("COP 90 por litro");
});

it("attributes each candidate evaluation to the revision that last changed it", () => {
  const newest = work(3, {}, "actor-c");
  const middle = work(2, { candidates: [candidate("we-a", quote("Receipt-A-private", "1000")), candidate("we-b", quote("Receipt-B-private", "950")), candidate("we-c", null)] }, "actor-b");
  const oldest = work(1, { candidates: [candidate("we-a", quote("Receipt-A-private", "1000")), candidate("we-b", null), candidate("we-c", null)] }, "actor-a");
  const result = attributeAssessments([newest, middle, oldest]);
  expect(result.get("we-b")).toMatchObject({ actor: "actor-c", revision: 3 });
  expect(result.get("we-a")).toMatchObject({ actor: "actor-a", revision: 1 });
  expect(attributeAssessments([newest, middle]).get("we-a")).toBe("before_window");
});

it("hands off only the selected supplier and its own quotation, never other candidates", () => {
  const draft = relationshipHandoff(work(), "reviewer-test", "2026-09-30");
  expect(draft.candidateIds).toEqual([id("b")]);
  expect(draft.content.shortlist).toBeNull();
  expect(draft.content.decision.disposition).toBe("pending");
  const serialized = JSON.stringify(draft);
  expect(serialized).toContain("Receipt-B-private");
  for (const leaked of ["Receipt-A-private", "1000", id("a"), id("c"), "we-a", "we-c", "Proveedor A", "Proveedor C"]) expect(serialized).not.toContain(leaked);
  expect(() => relationshipHandoff(work(3, { status: "comparable" }), "reviewer-test", "2026-09-30")).toThrow("SELECTION_REQUIRED");
});

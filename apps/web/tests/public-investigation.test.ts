import { describe, expect, it, vi } from "vitest";
import { runPublicInvestigation, type InvestigationSource } from "../src/public-investigation";
import type { EntityDetail, Relationship } from "../src/models";
const company = { entity_id: "subject", facts: [], identifiers: [], evidence: [], source_asset_ids: [], warnings: [], names: [], preferred_name: "Test", entity_type: "legal_entity", status: "active", updated_at: "2026-09-04" } satisfies EntityDetail;
const relationship = (id: string): Relationship => ({ relationship_id: id, source_entity_id: "subject", target_entity_id: "other", relationship_type: "procurement", review_status: "pending", evidence: [] });
const source = (): InvestigationSource => ({ company: vi.fn(async () => company), relationships: vi.fn(async () => ({ items: [relationship("one")], next_cursor: null })), territory: vi.fn(async () => { throw new Error("must not load unrequested territory"); }) });
describe("bounded public investigation", () => {
  it("does not fetch a territory unless selected and emits actual stages", async () => {
    const api = source(), stages: number[] = [];
    const result = await runPublicInvestigation(api, "subject", "", new AbortController().signal, stage => stages.push(stage));
    expect(result.complete).toBe(true); expect(result.pages).toBe(1); expect(stages).toEqual([0, 1, 2, 3]); expect(api.territory).not.toHaveBeenCalled();
  });
  it("stops at five pages / 500 relationships and reports partial coverage", async () => {
    const api = source(); let calls = 0;
    api.relationships = vi.fn(async () => ({ items: Array.from({ length: 100 }, (_, i) => relationship(`${calls}-${i}`)), next_cursor: String(++calls) }));
    const result = await runPublicInvestigation(api, "subject", "", new AbortController().signal, () => {});
    expect(result.relationships).toHaveLength(500); expect(result.pages).toBe(5); expect(result.complete).toBe(false);
  });
  it("honors cancellation between pages without returning a dossier", async () => {
    const api = source(), controller = new AbortController();
    api.relationships = vi.fn(async () => { controller.abort(); return { items: [], next_cursor: "next" }; });
    await expect(runPublicInvestigation(api, "subject", "", controller.signal, () => {})).rejects.toThrow();
    expect(api.relationships).toHaveBeenCalledTimes(1);
  });
  it("rejects cyclic pagination", async () => {
    const api = source(); api.relationships = vi.fn(async () => ({ items: [], next_cursor: "same" }));
    await expect(runPublicInvestigation(api, "subject", "", new AbortController().signal, () => {})).rejects.toThrow("repitió");
    expect(api.relationships).toHaveBeenCalledTimes(2);
  });
  it("rejects oversized pages and wrong identities", async () => {
    const api = source(); api.relationships = async () => ({ items: Array.from({ length: 101 }, (_, i) => relationship(String(i))) });
    await expect(runPublicInvestigation(api, "subject", "", new AbortController().signal, () => {})).rejects.toThrow("excedió");
    await expect(runPublicInvestigation(api, "different", "", new AbortController().signal, () => {})).rejects.toThrow("identidad diferente");
  });
});

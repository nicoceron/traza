import { describe, expect, it } from "vitest";
import { buildInvestigationPlan, deduplicateCatalogItems, relationshipClusters } from "../src/product-model";
import type { CatalogItem, Relationship } from "../src/models";

describe("product workflow model", () => {
  it("turns a mixed decision question into bounded source domains", () => {
    const plan = buildInvestigationPlan("¿Está creciendo la demanda pública de software en Antioquia y qué empresas contratan con SECOP?");
    expect(plan.domains).toContain("company");
    expect(plan.domains).toContain("procurement");
    expect(plan.domains).toContain("territory");
    expect(plan.sourceQueries).toContain("SECOP");
    expect(plan.limitations.some((item) => item.includes("no demuestra"))).toBe(true);
  });

  it("deduplicates catalog discovery by canonical asset ID", () => {
    const item = { asset_id: "asset-1", title: "DANE", resource_kind: "dataset", source_system_id: "dane", status: "active", access_class: "PUBLIC", evidence: [] } satisfies CatalogItem;
    expect(deduplicateCatalogItems([[item], [item]])).toEqual([item]);
  });

  it("clusters repeated relationships without inferring ownership", () => {
    const relationships: Relationship[] = [
      { relationship_id: "r1", relationship_type: "SOURCE_PROCUREMENT_COUNTERPARTY", source_entity_id: "subject", target_entity_id: "buyer", target_entity_name: "Buyer", valid_from: "2024-01-01", valid_to: null, review_status: "source_asserted", evidence: [] },
      { relationship_id: "r2", relationship_type: "SOURCE_PROCUREMENT_COUNTERPARTY", source_entity_id: "subject", target_entity_id: "buyer", target_entity_name: "Buyer", valid_from: "2025-01-01", valid_to: null, review_status: "source_asserted", evidence: [] },
    ];
    expect(relationshipClusters(relationships, "subject")).toEqual([expect.objectContaining({ counterpartyId: "buyer", relationshipCount: 2, earliestDate: "2024-01-01", latestDate: "2025-01-01" })]);
  });
});

import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { sourceSemanticsSchema } from "../src/source-semantics";

const rule = { mapping_id: "trm/1", source_identity: "www.datos.gov.co:32sa-8pi3",
  status: "validated_source_scope", grain: "inclusive validity interval", whole_resource_usable: false,
  current_source_verified: false, product_workflow_enabled: false,
  fields: [{ source: "valor", target: "ExchangeRate.quote_per_base", rule: "positive exact decimal", unit: "COP_per_USD" }],
  warnings: ["Not a bank quote."] };

describe("source rules are distinct from product workflows", () => {
  it("parses every retained source rule used by the actual API reader", () => {
    const ontology = JSON.parse(readFileSync(new URL("../../../releases/native_stack_r1/data/ontology-mappings.json", import.meta.url), "utf8"));
    const rules = sourceSemanticsSchema.array().parse(ontology.source_semantic_contracts);
    expect(rules).toHaveLength(14);
    expect(new Set(rules.map(rule => rule.source_identity)).size).toBe(9);
    expect(rules.reduce((sum, rule) => sum + rule.fields.length, 0)).toBe(85);
    expect(rules.find(rule => rule.mapping_id === "upra-eva-municipal-crop-observation/1")?.fields).toHaveLength(18);
    expect(rules.every(rule => !rule.product_workflow_enabled && !rule.whole_resource_usable)).toBe(true);
  });
  it("preserves exact source, units, limits and review outcomes", () => {
    expect(sourceSemanticsSchema.parse(rule).fields[0].unit).toBe("COP_per_USD");
    for (const status of ["blocked", "review_only", "rejected"]) {
      expect(sourceSemanticsSchema.parse({ ...rule, status }).status).toBe(status);
    }
  });
  it("rejects promotions and implicit readiness", () => {
    for (const key of ["whole_resource_usable", "current_source_verified", "product_workflow_enabled"]) {
      expect(sourceSemanticsSchema.safeParse({ ...rule, [key]: true }).success).toBe(false);
    }
    expect(sourceSemanticsSchema.safeParse({ ...rule, status: "executable_projection" }).success).toBe(false);
  });
});

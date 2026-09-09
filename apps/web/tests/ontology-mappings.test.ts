import { describe, expect, it } from "vitest";
import { mappingSchema } from "../src/components/OntologyCoverageWorkbench";

const mapping = {
  mapping_id: "dane-aggregate:capital-ipc", grain: "department + municipality + month",
  serving_scope: "department", statistical_scope: "municipality",
  whole_resource_usable: false, current_source_verified: false,
  warnings: ["City comparator, not a department-wide estimate."],
  provider_caveats: ["GEIH series breaks remain explicit."],
  derivation_method: "Pinned provider projection",
  fields: [{ source: "monthly_variation_percent", target: "IndicatorObservation.measure",
    rule: "Monthly city IPC variation; not additive across months.", unit: "percent_month_over_month",
    measure_identity: "capital-ipc:monthly_variation_percent",
    source_layer: "normalized_public_aggregate_not_raw_workbook_column" }],
};
describe("ontology projection scope", () => {
  it("preserves city vs department scope and normalized field provenance", () => {
    const parsed = mappingSchema.parse(mapping);
    expect(parsed.statistical_scope).toBe("municipality");
    expect(parsed.serving_scope).toBe("department");
    expect(parsed.fields[0].unit).toBe("percent_month_over_month");
    expect(parsed.fields[0].source_layer).toBe("normalized_public_aggregate_not_raw_workbook_column");
    expect(parsed.fields[0].measure_identity).toBe("capital-ipc:monthly_variation_percent");
    expect(parsed.provider_caveats).toEqual(mapping.provider_caveats);
    expect(parsed.derivation_method).toBe(mapping.derivation_method);
  });
  it("rejects whole-source and currentness approval in a scoped projection", () => {
    expect(mappingSchema.safeParse({ ...mapping, whole_resource_usable: true }).success).toBe(false);
    expect(mappingSchema.safeParse({ ...mapping, current_source_verified: true }).success).toBe(false);
  });
  it("keeps earlier source-field contracts compatible", () => {
    expect(mappingSchema.parse({ mapping_id: "existing", grain: "source listing", fields: [{ source: "id", target: "Identifier", rule: "source-scoped" }] }).mapping_id).toBe("existing");
  });
});

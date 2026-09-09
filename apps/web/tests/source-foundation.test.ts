import { describe, expect, it } from "vitest";
import { currentRecoverySchema, foundationSchema } from "../src/source-foundation";

const example = () => ({ available: true, accounting_validation: "pass", known_resource_records: 12,
  current_inventory_records: 10, exact_api_field_ownerships: 100, whole_resource_usable: 0,
  first_layer_complete: false, field_evidence_kinds: { declaration_only: 1 },
  missing_field_recovery: { target_fields: 4, resources_profiled: 2, resources_failed: 0,
    completed_batches: 1, field_statuses: { non_null_values_profiled: 3, absent_in_bounded_sample: 1 } },
  source_evidence_enrichments: {},
});

const current = () => ({version: "source-foundation-current-recovery/1", target_fields: 4,
  field_statuses: {non_null_values_profiled: 4}, historical_field_statuses: {non_null_values_profiled: 3, absent_in_bounded_sample: 1},
  corrected_fields: 1, corrections: [{source_identity: "www.datos.gov.co:abcd-1234", source_field_key: "x", prior_status: "absent_in_bounded_sample", status: "non_null_values_profiled", observed_at: "2026-09-08T00:00:00Z", record_sha256: "a".repeat(64)}],
  scope: "latest_retained_target_evidence_not_current_source_or_semantic_approval", semantic_auto_promoted: false});
describe("current versus historical recovery", () => {
  it("reconciles the correction while preserving the original pending count", () => {
    const result = currentRecoverySchema.parse(current());
    expect(result.field_statuses.non_null_values_profiled).toBe(4);
    expect(result.historical_field_statuses.absent_in_bounded_sample).toBe(1);
    expect(result.semantic_auto_promoted).toBe(false);
  });
  it("rejects unsupported increases and duplicate corrections", () => {
    const bad = current(); bad.field_statuses.non_null_values_profiled = 5;
    expect(currentRecoverySchema.safeParse(bad).success).toBe(false);
    const duplicate = current(); duplicate.corrections.push(duplicate.corrections[0]); duplicate.corrected_fields = 2;
    expect(currentRecoverySchema.safeParse(duplicate).success).toBe(false);
  });
});
describe("source foundation evidence", () => {
  it("ties the current recovery to the same historical statuses and denominator", () => {
    const valid = {...example(), current_field_recovery: current()};
    expect(foundationSchema.safeParse(valid).success).toBe(true);
    const statuses = structuredClone(valid);
    statuses.missing_field_recovery.field_statuses.non_null_values_profiled = 2;
    statuses.missing_field_recovery.field_statuses.absent_in_bounded_sample = 2;
    expect(foundationSchema.safeParse(statuses).success).toBe(false);
    const targets = structuredClone(valid);
    targets.missing_field_recovery.target_fields = 5;
    targets.missing_field_recovery.field_statuses.non_null_values_profiled = 4;
    expect(foundationSchema.safeParse(targets).success).toBe(false);
    expect(foundationSchema.safeParse({...valid, current_field_recovery: null}).success).toBe(true);
  });
  it("keeps accounting distinct from semantic approval", () => {
    const result = foundationSchema.parse(example());
    expect(result.accounting_validation).toBe("pass");
    expect(result.first_layer_complete).toBe(false);
    expect(result.missing_field_recovery.field_statuses.absent_in_bounded_sample).toBe(1);
  });
  it("rejects incomplete field accounting and negative counts", () => {
    const bad = example(); bad.missing_field_recovery.target_fields = 5;
    expect(foundationSchema.safeParse(bad).success).toBe(false);
    expect(foundationSchema.safeParse({ ...example(), whole_resource_usable: -1 }).success).toBe(false);
  });
});

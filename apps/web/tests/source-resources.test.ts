import { describe, expect, it } from "vitest";
import { resourcePageSchema } from "../src/components/SourceResourceWorkbench";

const item = {
  source_identity: "test:resource", title_untrusted: "Publisher title", resource_kind: "dataset",
  disposition: "needs_review", current_inventory_present: true, access_status: "tested_error",
  canonical_locator: null, source_system_id: "test", family: "test",
  declared_endpoint_count: 1, tested_endpoint_count: 1,
  schema_coverage: { declared_field_count: 3, bound_field_count: 0, profile_evidence_field_count: 0, unknown_field_count: 3 },
  semantic_gaps: ["units_unknown"], existing_projection_ids: [],
  next_action: { action: "retry", protocol: "https", reason: "Unavailable publisher", bounded: true },
};
const page = {
  items: [item], total: 121711, next_offset: 1, version: "a".repeat(64),
  filters: { kinds: ["dataset"], access_statuses: ["tested_error"] },
  semantic_approval_from_accounting: false,
};

describe("source resource page contract", () => {
  it("retains a native count with its observation scope and rejects unverified totals", () => {
    const observation = { row_count: 93989182, observed_at: "2026-09-08T04:00:00Z", source_native_receipt_verified: true, scope: "at_source_query_time_only" };
    const value = { ...page, items: [{ ...item, schema_coverage: { ...item.schema_coverage, row_count_observation: observation } }] };
    expect(resourcePageSchema.parse(value).items[0].schema_coverage.row_count_observation?.row_count).toBe(93989182);
    observation.source_native_receipt_verified = false;
    expect(resourcePageSchema.safeParse(value).success).toBe(false);
  });
  it("retains a known but inaccessible resource without claiming readiness", () => {
    const parsed = resourcePageSchema.parse(page);
    expect(parsed.items[0].access_status).toBe("tested_error");
    expect(parsed.items[0].semantic_gaps).toEqual(["units_unknown"]);
  });
  it("rejects semantic approval inferred from accounting", () => {
    expect(resourcePageSchema.safeParse({ ...page, semantic_approval_from_accounting: true }).success).toBe(false);
  });
  it("rejects negative counters and unbounded actions", () => {
    expect(resourcePageSchema.safeParse({ ...page, total: -1 }).success).toBe(false);
    expect(resourcePageSchema.safeParse({ ...page, items: [{ ...item, next_action: { ...item.next_action, bounded: false } }] }).success).toBe(false);
  });
  it("rejects oversized pages and unknown source access states", () => {
    expect(resourcePageSchema.safeParse({ ...page, items: Array(101).fill(item) }).success).toBe(false);
    expect(resourcePageSchema.safeParse({ ...page, items: [{ ...item, access_status: "approved" }] }).success).toBe(false);
  });
});

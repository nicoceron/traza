import { describe, expect, it, vi } from "vitest";
import { organizationCaseDraft, lookupSchema, screeningSchema, screeningCheckSchema, lookupOrganization } from "../src/organization";
import { safePrivateOrigin } from "../src/private-cases";

describe("organization and private case boundary", () => {
  it("requires secure or loopback transport for operator credentials", () => {
    expect(safePrivateOrigin("https://cpdi.test")).toBe(true);
    expect(safePrivateOrigin("http://127.0.0.1:8080")).toBe(true);
    expect(safePrivateOrigin("http://192.168.80.178")).toBe(false);
    expect(safePrivateOrigin("http://127.0.0.1.attacker.test")).toBe(false);
  });
  it("never treats a browser export as an approved identity or clearance", () => {
    const draft = JSON.parse(organizationCaseDraft(null, "Synthetic", null).body);
    expect(draft.source_identity_confirmed).toBe(false);
    expect(draft.clearance).toBe(false);
    expect(draft.classification).toBe("analyst_submitted_snapshot_review_required");
  });
  it("rejects fake source and screening success payloads", () => {
    expect(() => lookupSchema.parse({ observations: [] })).toThrow();
    expect(() => screeningSchema.parse({ status: "cleared", clearance: true })).toThrow();
  });
  it("represents independent source failure without implying clearance", () => {
    const check = { source_id: "UN_SECURITY_COUNCIL", normalization_version: "unsc-organization-names/3:primary-strong/1", status: "unavailable", candidates: [], evidence: [], errors: ["SOURCE_TIMEOUT"], list_version: null, source_updated_at: null, checked_at: "2026-09-07T00:00:00Z", cache_status: "unavailable", aliases_complete: false, primary_organizations_checked: 0, strong_aliases_checked: 0, truncated: false, clearance: false, auto_merge: false, not_checked: ["unavailable_source"] };
    expect(screeningCheckSchema.parse(check).status).toBe("unavailable");
    expect(() => screeningCheckSchema.parse({ ...check, clearance: true })).toThrow();
    expect(() => screeningCheckSchema.parse({ ...check, status: "cleared" })).toThrow();
    expect(() => screeningCheckSchema.parse({ ...check, list_version: "latest" })).toThrow();
  });
  it("uses the organization endpoint and validates its own contract, not a decision recipe", async () => {
    const original = globalThis.fetch;
    globalThis.fetch = vi.fn(async url => {
      expect(String(url)).toContain("organizations%2Flookup");
      return new Response(JSON.stringify({ error: { code: "ORGANIZATION_SOURCE_UNAVAILABLE", safe_message: "not echoed" } }), { status: 503 });
    }) as typeof fetch;
    try { await expect(lookupOrganization("name", "Synthetic", new AbortController().signal)).rejects.toThrow("ORGANIZATION_SOURCE_UNAVAILABLE"); }
    finally { globalThis.fetch = original; }
  });
});

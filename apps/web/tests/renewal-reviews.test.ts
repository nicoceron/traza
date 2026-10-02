// Isolated source/protocol fixtures; no live contract, customer or provider request.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import raw from "../../../fixtures/opportunities/contract-renewal-review.json";
import { canonicalHash } from "../src/opportunities";
import { privateCaseRequest } from "../src/private-cases";
import { previewRenewal, renewalRequest, saveRenewal } from "../src/renewal-reviews";
import { renewalEvaluation, verifyRenewalPreview, verifyRenewalReview } from "../src/renewal-review-schema";
import { RenewalProofView } from "../src/components/RenewalReviewPanel";
import { initialContent, mutateWork, reconcileWork, validateWork, workPending, } from "../src/workflows";

class Storage {
  values = new Map<string, string>();
  getItem(key: string) { return this.values.get(key) ?? null; }
  setItem(key: string, value: string) { this.values.set(key, value); }
  removeItem(key: string) { this.values.delete(key); }
}
const scope = { tenant: "tenant-test", actor: "actor-test" };
const token = "isolated-renewal-token";
const json = (value: unknown, status = 200) => Response.json(value, { status });
beforeEach(() => {
  vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } });
  vi.stubGlobal("sessionStorage", new Storage());
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

async function sign<T extends object>(value: T) {
  return { ...value, sha256: await canonicalHash(value) };
}
async function fixture() {
  const snapshotBody = {
    schema_version: "buyer-discovery/1", scope: { stage: "contracts", term: "aseo", year: 2025, department: null, limit: 20 },
    dataset_id: "jbjy-vk9h", source_url: "https://www.datos.gov.co/d/jbjy-vk9h", source_revision: "1789100000",
    date_basis: "signature", geography_basis: "buyer_registration", observed_at: "2026-09-11T12:00:00Z",
    query_sha256: "c".repeat(64), schema_sha256: raw.proof.schema_sha256,
    projection_sha256: await canonicalHash([raw.proof.row]), rows: [raw.proof.row], returned_count: 1,
    truncated: false, limitations: ["Synthetic retained observation only"],
  };
  const snapshot = { ...snapshotBody, snapshot_id: `bd-${await canonicalHash(snapshotBody)}` };
  const intent = {
    snapshot_id: snapshot.snapshot_id, observation_ids: [raw.proof.row.observation_id],
    title: "Isolated contract", offering_kind: "service", specification: "Private scope never sent upstream", note: "",
  };
  const payload = {
    case_id: "case-test", tenant_id: scope.tenant, case_version: 1, snapshot, intent,
    saved_at: "2026-09-11T12:05:00Z", evidence_sha256: await canonicalHash({ snapshot, intent }),
  };
  const evidence = {
    evidence_id: "procurement", kind: "procurement", source_identity: "jbjy-vk9h", source_revision: snapshot.source_revision,
    observed_at: snapshot.observed_at, complete: true, payload, sha256: await canonicalHash(payload),
  };
  const base = await validateWork(await sign({
    case_id: "case-test", tenant_id: scope.tenant, kind: "opportunity", revision: 1,
    title: "Isolated contract", content: initialContent(scope.actor), evidence: [evidence],
    updated_by: scope.actor, updated_at: payload.saved_at, decision_by: null, decision_at: null,
    previous_sha256: null, reopened_reason: null,
  }), scope.tenant);
  const request = renewalRequest(base, evidence.evidence_id, raw.proof.row.observation_id, "2026-10-02", 30);
  const { sha256: _previewHash, ...previewBody } = raw.preview;
  const preview = await verifyRenewalPreview(await sign({ ...previewBody, request }));
  const { sha256: _recordHash, ...recordBody } = raw.review;
  const record = await verifyRenewalReview(await sign({ ...recordBody, preview }));
  const { sha256: _workHash, ...workBody } = base;
  const work = await validateWork(await sign({
    ...workBody, revision: 2, previous_sha256: base.sha256,
    content: { ...base.content, renewal_reviews: [record] },
  }), scope.tenant);
  return { base, request, preview, work };
}

it("verifies the shared source proof and recomputes calendar dates without timezone conversion", async () => {
  const value = await verifyRenewalPreview(raw.preview);
  expect(value.evaluation.days_to_published_end).toBe(29);
  expect(renewalEvaluation(value.proof.row, { ...value.request, planning_date: "2026-10-31" }).days_to_published_end).toBe(0);
  expect(renewalEvaluation({ ...value.proof.row, end_date: "2026-10-31T00:00:00Z" }, value.request).reason).toBe("end_invalid");
  expect(renewalEvaluation({ ...value.proof.row, reference_date: null }, value.request).reason).toBe("signature_missing");
  expect(() => renewalEvaluation(value.proof.row, { ...value.request, planning_date: "2026-02-30" })).toThrow("INPUT_INVALID");
});

it.each(["row", "proof", "identity", "source", "rule", "limits"])("rejects altered %s even if the outer preview is rehashed", async fault => {
  const value = structuredClone(raw.preview);
  if (fault === "row") value.proof.row.description = "Altered";
  if (fault === "proof") value.proof.proof_id = `cr-${"0".repeat(64)}`;
  if (fault === "identity") value.proof.identity.buyer_name = "Other";
  if (fault === "source") value.proof.responses[1]!.url = "https://example.test/source";
  if (fault === "rule") value.evaluation.days_to_published_end = 0;
  if (fault === "limits") value.limitations = ["Omitted limitations"];
  const { sha256: _, ...body } = value;
  await expect(verifyRenewalPreview(await sign(body))).rejects.toThrow();
});

it("previews only the selected exact work and rejects another actor's otherwise valid response", async () => {
  const { base, request, preview } = await fixture();
  const fetcher = vi.fn(async (_url: string, init: RequestInit) => {
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>)["Idempotency-Key"]).toBeTruthy();
    expect(JSON.parse(String(init.body))).toEqual(request);
    return json(preview);
  });
  vi.stubGlobal("fetch", fetcher);
  await expect(previewRenewal(token, scope, base, request, () => true)).resolves.toEqual(preview);
  expect(workPending(scope)).toBeNull();
  const { sha256: _, ...body } = preview;
  fetcher.mockImplementation(async () => json(await sign({ ...body, principal_id: "other-actor" })));
  await expect(previewRenewal(token, scope, base, request, () => true)).rejects.toThrow("SCOPE_INVALID");
});

it("discards a fresh read when the session or selection changes while its response is pending", async () => {
  const { base, request, preview } = await fixture();
  let current = true;
  vi.stubGlobal("fetch", vi.fn(async () => { current = false; return json(preview); }));
  await expect(previewRenewal(token, scope, base, request, () => current)).rejects.toThrow("WORK_SCOPE_CHANGED");
  expect(workPending(scope)).toBeNull();
});

it("sends no save or marker if the token scope changes during proof hashing", async () => {
  const { base, preview } = await fixture();
  let current = true;
  const digest = crypto.subtle.digest.bind(crypto.subtle);
  vi.spyOn(crypto.subtle, "digest").mockImplementation(async (...args) => {
    const value = await digest(...args); current = false; return value;
  });
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(saveRenewal(token, scope, base, preview, "Review later", () => current)).rejects.toThrow("WORK_SCOPE_CHANGED");
  expect(fetcher).not.toHaveBeenCalled(); expect(workPending(scope)).toBeNull();
});

it("retains a lost save through role revocation and recovers its exact work without another source preview", async () => {
  const { base, preview, work } = await fixture();
  let revoked = false;
  const keys: string[] = [];
  const paths: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    paths.push(new URL(url, window.location.origin).searchParams.get("path")!);
    if (init.method === "POST") {
      keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!);
      if (revoked) return json({ error: { code: "PERMISSION_DENIED" } }, 403);
      throw new Error("Committed save reply lost");
    }
    return json(work);
  }));
  await expect(saveRenewal(token, scope, base, preview, "Review later", () => true)).rejects.toThrow("lost");
  const marker = workPending(scope); revoked = true;
  await expect(saveRenewal(token, scope, base, preview, "Review later", () => true)).rejects.toThrow("PERMISSION_DENIED");
  expect(workPending(scope)).toEqual(marker); expect(keys[0]).toBe(keys[1]);
  await expect(reconcileWork(token, scope)).resolves.toEqual(work);
  expect(workPending(scope)).toBeNull();
  expect(paths.every(path => !path.endsWith("/preview"))).toBe(true);
});

it("clears a correctable save refusal only after exact authorized operation absence", async () => {
  const { base, preview } = await fixture();
  let absent = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => init.method === "POST"
    ? json({ error: { code: "RENEWAL_PREVIEW_CHANGED" } }, 409)
    : json({ error: { code: absent ? "WORK_OPERATION_NOT_FOUND" : "PERMISSION_DENIED" } }, absent ? 404 : 403)));
  await expect(saveRenewal(token, scope, base, preview, "Review later", () => true)).rejects.toThrow("PREVIEW_CHANGED");
  expect(workPending(scope)).not.toBeNull(); absent = true;
  await expect(saveRenewal(token, scope, base, preview, "Review later", () => true)).rejects.toThrow("PREVIEW_CHANGED");
  expect(workPending(scope)).toBeNull();
});

it("ordinary case edits preserve the complete immutable review object rather than trimming source literals", async () => {
  const { work } = await fixture();
  expect(work.content.renewal_reviews![0]!.preview.proof.row.description).toMatch(/^  .*  $/);
  const body = { expected_revision: 2, content: work.content, title: work.title };
  const fetcher = vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "POST") expect(JSON.parse(String(init.body)).content.renewal_reviews).toEqual(work.content.renewal_reviews);
    return json(work);
  });
  vi.stubGlobal("fetch", fetcher);
  await expect(mutateWork(token, scope, "update:case-test", "/v1/workflows/case-test", body)).resolves.toEqual(work);
});

it("shows raw status, explicit unconfirmed scope and inseparable limits in human output", async () => {
  const preview = await verifyRenewalPreview(raw.preview);
  const html = renderToStaticMarkup(createElement(RenewalProofView, { preview }));
  expect(html).toContain("hipótesis sin confirmar");
  expect(html).toContain(raw.proof.row.source_status);
  expect(html).toContain("2026-10-02");
  expect(html).toContain("horizonte de 30 días");
  for (const limitation of preview.limitations) expect(html).toContain(limitation);
  expect(html).not.toContain("Enviar oferta");
});

it("rejects read methods, query overrides and arbitrary descendants before transport", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  for (const path of ["/v1/workflows/case-test/renewal-review", "/v1/workflows/case-test/renewal-review/preview"]) {
    await expect(privateCaseRequest(token, path)).rejects.toThrow("PRIVATE_QUERY_INVALID");
    await expect(privateCaseRequest(token, path + "?tenant_id=other", {}, crypto.randomUUID())).rejects.toThrow("PRIVATE_QUERY_INVALID");
    await expect(privateCaseRequest(token, path + "/extra", {}, crypto.randomUUID())).rejects.toThrow("PRIVATE_PATH_INVALID");
  }
  expect(fetcher).not.toHaveBeenCalled();
});

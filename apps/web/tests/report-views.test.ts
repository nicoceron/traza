import { beforeEach, describe, expect, it, vi } from "vitest";
import renewalFixture from "../../../fixtures/opportunities/contract-renewal-review.json";
import { canonicalHash } from "../src/opportunities";
import { compareRetainedReports, createDerivative, pendingDerivative, previewRedaction, readRetainedReport, recoverDerivative, resendDerivative, type RedactionPreview, type RetainedView } from "../src/report-views";

const scope = { tenant: "tenant-a", actor: "actor-a", caseId: "case-a" };
const token = "operator-test", current = () => true;
const parent = { tenant_id: scope.tenant, case_id: scope.caseId, case_revision: 2, work_sha256: "a".repeat(64), report_id: "original-a", report_version: 3, input_sha256: "b".repeat(64), template_code: "case_workflow_v1", template_version: 1, template_sha256: "c".repeat(64), cutoff: "2026-10-02T12:00:00Z" };
const question = { field_id: "scope.question", label: "Pregunta", value: "Allowed question", context: "Campo conservado del informe original." };
const note = { field_id: "note", label: "Notas", value: "PRIVATE_CANARY", context: "Campo conservado del informe original." };
async function hashed<T extends object>(body: T) { return { ...body, sha256: await canonicalHash(body) }; }
const view = async () => await hashed({ schema_version: "retained-report-view/1" as const, binding: parent, title: "Original title", author: "Original author", reviewer: null, caveats: ["Original decision"], fields: [note, question], derivative: false, parent_report_id: null });
const preview = async () => await hashed({ schema_version: "report-redaction-preview/1" as const, parent, fields: [question], omitted_fields: 1, policy_sha256: await canonicalHash({ schema_version: "report-redaction-policy/1", field_ids: [question.field_id] }), mandatory_caveats: ["Selected fields only"] });
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const failure = (code: string, status = 409) => new Response(JSON.stringify({ error: { code } }), { status });
const selected = { reportId: parent.report_id, version: parent.report_version, revision: parent.case_revision };
async function receipt(update: Record<string, unknown> = {}) {
  const marker = pendingDerivative(scope)!;
  return hashed({ schema_version: "report-derivative/1", report_id: "derived-a", parent: marker.parent, field_ids: marker.field_ids, policy_sha256: await canonicalHash({ schema_version: "report-redaction-policy/1", field_ids: marker.field_ids }), preview_sha256: marker.preview_sha256, created_by: scope.actor, created_at: "2026-10-02T12:30:00Z", operation_key_sha256: await canonicalHash(marker.key), request_sha256: marker.digest, ...update });
}
beforeEach(() => {
  const store = new Map<string, string>(); vi.stubGlobal("sessionStorage", { getItem: (key: string) => store.get(key) ?? null, setItem: (key: string, value: string) => store.set(key, value), removeItem: (key: string) => store.delete(key) });
  vi.stubGlobal("window", { location: { origin: "https://cpdi.test" } }); vi.restoreAllMocks();
});

it("reads exactly the chosen retained report version and never requests the case head", async () => {
  const value = await view(); const fetcher = vi.fn(async () => json(value)); vi.stubGlobal("fetch", fetcher);
  expect(await readRetainedReport(token, scope, selected, current)).toEqual(value);
  const url = new URL(fetcher.mock.calls[0]![0] as string, "https://cpdi.test");
  expect(url.searchParams.get("path")).toBe("/v1/workflows/case-a/reports/original-a/view"); expect(url.searchParams.get("version")).toBe("3"); expect(fetcher).toHaveBeenCalledTimes(1);
});
it.each(["tenant_id", "case_id", "report_id", "work_sha256"])("rejects unverified binding hash after %s changes", async key => {
  const value = await view(); vi.stubGlobal("fetch", vi.fn(async () => json({ ...value, binding: { ...value.binding, [key]: "d".repeat(64) } })));
  await expect(readRetainedReport(token, scope, selected, current)).rejects.toThrow("REPORT_VIEW_INTEGRITY_INVALID");
});
it("rejects a valid hash for another report/case revision", async () => {
  const value = await view(), { sha256: _, ...body } = value;
  vi.stubGlobal("fetch", vi.fn(async () => json(await hashed({ ...body, binding: { ...parent, case_revision: 4 } }))));
  await expect(readRetainedReport(token, scope, selected, current)).rejects.toThrow("REPORT_VIEW_SCOPE_MISMATCH");
});
it("does not deliver an old actor or selection response after its generation changes", async () => {
  let active = true; vi.stubGlobal("fetch", vi.fn(async () => { active = false; return json(await view()); }));
  await expect(readRetainedReport(token, scope, selected, () => active)).rejects.toThrow("REPORT_REQUEST_SUPERSEDED");
});
it("compares retained values and field presence without claiming source deletion or supersession", async () => {
  const a = await view(), b: RetainedView = { ...a, binding: { ...parent, report_id: "original-b", case_revision: 3 }, fields: [{ ...question, value: "New retained question" }] };
  expect(compareRetainedReports(a, b).map(row => [row.field_id, row.change])).toEqual([["note", "only_left"], ["scope.question", "changed"]]);
  expect(() => compareRetainedReports(a, { ...b, binding: { ...b.binding, case_id: "case-b" } })).toThrow("REPORT_COMPARISON_SCOPE_INVALID");
});
it("validates server selection, original binding, values, omitted count and policy before execution", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json(await preview())));
  expect(await previewRedaction(token, scope, await view(), [question.field_id], current)).toEqual(await preview());
  const value = await preview(), { sha256: _, ...body } = value;
  vi.stubGlobal("fetch", vi.fn(async () => json(await hashed({ ...body, fields: [{ ...question, value: "INJECTED" }] }))));
  await expect(previewRedaction(token, scope, await view(), [question.field_id], current)).rejects.toThrow("REPORT_PREVIEW_SCOPE_MISMATCH");
  expect(pendingDerivative(scope)).toBeNull();
});
it("requires exact immutable receipt readback before clearing a completed request marker", async () => {
  let reads = 0;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => { if (options.method === "GET") reads++; return json(await receipt()); }));
  const result = await createDerivative(token, scope, await preview(), current);
  expect(result.report_id).toBe("derived-a"); expect(reads).toBe(1); expect(pendingDerivative(scope)).toBeNull();
});
it("retains uncertainty and resends exactly the same key/body, then recovers through authorized receipt", async () => {
  const fetcher = vi.fn(async () => { throw new TypeError("lost response"); }); vi.stubGlobal("fetch", fetcher);
  await expect(createDerivative(token, scope, await preview(), current)).rejects.toThrow("lost response");
  const marker = pendingDerivative(scope)!; expect(JSON.stringify(marker)).not.toContain("Allowed question"); expect(JSON.stringify(marker)).not.toContain("PRIVATE_CANARY");
  const resent = vi.fn(async (_url: string, options: RequestInit) => { if (options.method === "POST") expect((options.headers as Record<string, string>)["Idempotency-Key"]).toBe(marker.key); return json(await receipt()); }); vi.stubGlobal("fetch", resent);
  await resendDerivative(token, scope, current); expect(pendingDerivative(scope)).toBeNull();
});
it("does not replace an uncertain command with another selection", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("lost"); }));
  await expect(createDerivative(token, scope, await preview(), current)).rejects.toThrow(); const marker = pendingDerivative(scope);
  const value = await preview(), { sha256: _, ...body } = value;
  const changed = await hashed({ ...body, fields: [note], policy_sha256: await canonicalHash({ schema_version: "report-redaction-policy/1", field_ids: [note.field_id] }) });
  await expect(createDerivative(token, scope, changed, current)).rejects.toThrow("REPORT_RECONCILE_REQUIRED"); expect(pendingDerivative(scope)).toEqual(marker);
  expect(pendingDerivative({ ...scope, actor: "actor-b" })).toBeNull();
});
it.each(["created_by", "request_sha256", "operation_key_sha256", "preview_sha256"])("retains a marker when %s in the authorized receipt disagrees", async key => {
  vi.stubGlobal("fetch", vi.fn(async () => json(await receipt({ [key]: key === "created_by" ? "actor-b" : "d".repeat(64) }))));
  await expect(createDerivative(token, scope, await preview(), current)).rejects.toThrow("REPORT_DERIVATIVE_SCOPE_MISMATCH"); expect(pendingDerivative(scope)).not.toBeNull();
});
it("retains a marker if a session changes during write/readback", async () => {
  let active = true; vi.stubGlobal("fetch", vi.fn(async () => { active = false; return json(await receipt()); }));
  await expect(createDerivative(token, scope, await preview(), () => active)).rejects.toThrow("REPORT_REQUEST_SUPERSEDED"); expect(pendingDerivative(scope)).not.toBeNull();
});
it("clears a rejected preview only after an authorized operation404", async () => {
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure("REPORT_REDACTION_PREVIEW_CHANGED") : failure("REPORT_DERIVATIVE_OPERATION_NOT_FOUND", 404)));
  await expect(createDerivative(token, scope, await preview(), current)).rejects.toThrow("REPORT_REDACTION_PREVIEW_CHANGED"); expect(pendingDerivative(scope)).toBeNull();
});
it.each([401, 403, 429, 500, 503])("retains an uncertain HTTP%s response without general 4xx/5xx clearing", async status => {
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure("REPORT_REDACTION_PREVIEW_CHANGED", status) : failure("REPORT_DERIVATIVE_OPERATION_NOT_FOUND", 404)));
  await expect(createDerivative(token, scope, await preview(), current)).rejects.toThrow(); expect(pendingDerivative(scope)).not.toBeNull();
});
it("recovery validates receipt and readback but never executes a new command", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("lost"); })); await expect(createDerivative(token, scope, await preview(), current)).rejects.toThrow();
  const fetcher = vi.fn(async (_url: string, options: RequestInit) => { expect(options.method).toBe("GET"); return json(await receipt()); }); vi.stubGlobal("fetch", fetcher);
  await recoverDerivative(token, scope, current); expect(fetcher).toHaveBeenCalledTimes(2); expect(pendingDerivative(scope)).toBeNull();
});

it("retains the exact complete private relationship group through the public report field schema", async () => {
  const before = await view();
  const { sha256: _, ...body } = before;
  const group = {
    field_id: "relationship_assertions", label: "Relaciones privadas declaradas",
    value: [{ assertion_id: "synthetic-one", relation: "operates_at", review: "proposed" }],
    context: "Complete historical human declaration with inseparable references and limits.",
  };
  const value = await hashed({ ...body, fields: [group] });
  vi.stubGlobal("fetch", vi.fn(async () => json(value)));
  expect((await readRetainedReport(token, scope, selected, current)).fields).toEqual([group]);
  const projected = await hashed({
    schema_version: "report-redaction-preview/1" as const, parent, fields: [group], omitted_fields: 0,
    policy_sha256: await canonicalHash({ schema_version: "report-redaction-policy/1", field_ids: [group.field_id] }),
    mandatory_caveats: [group.context],
  });
  vi.stubGlobal("fetch", vi.fn(async () => json(projected)));
  expect((await previewRedaction(token, scope, value, [group.field_id], current)).fields).toEqual([group]);
  await expect(previewRedaction(token, scope, value, ["relationship_assertions.review"], current)).rejects.toThrow("SELECTION");
});

it("retains the complete renewal proof and limitations through report selection and receipt", async () => {
  const original = await view();
  const renewal = {
    field_id: "renewal_reviews",
    label: "Hipótesis de renovación sin confirmar",
    value: [renewalFixture.review],
    context: "Grupo completo: prueba, regla declarada, autor y límites inseparables.",
  };
  const { sha256: _originalHash, ...originalBody } = original;
  const retained = await hashed({ ...originalBody, fields: [renewal, question] });
  vi.stubGlobal("fetch", vi.fn(async () => json(retained)));
  const reopened = await readRetainedReport(token, scope, selected, current);
  expect(reopened.fields[0]!.value).toEqual([renewalFixture.review]);
  const reviewed = await hashed({
    schema_version: "report-redaction-preview/1" as const,
    parent,
    fields: [renewal],
    omitted_fields: 1,
    policy_sha256: await canonicalHash({
      schema_version: "report-redaction-policy/1",
      field_ids: [renewal.field_id],
    }),
    mandatory_caveats: ["Selected fields only"],
  });
  vi.stubGlobal("fetch", vi.fn(async () => json(reviewed)));
  const verified = await previewRedaction(token, scope, reopened, [renewal.field_id], current);
  expect(verified.fields[0]!.value).toEqual([renewalFixture.review]);
  vi.stubGlobal("fetch", vi.fn(async () => json(await receipt())));
  expect((await createDerivative(token, scope, verified, current)).field_ids)
    .toEqual(["renewal_reviews"]);
  expect(pendingDerivative(scope)).toBeNull();

  for (const partial of ["renewal_reviews.outcome", "renewal_reviews:0", "renewal_reviews_fake"]) {
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    await expect(previewRedaction(token, scope, reopened, [partial], current))
      .rejects.toThrow("REPORT_FIELD_SELECTION_INVALID");
    expect(fetcher).not.toHaveBeenCalled();
  }
});

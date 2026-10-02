// Isolated contract responses only; no customer work is created.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SourceImpactNotice } from "../src/components/WorkflowSourceImpact";
import { displayedSourceImpact, readWorkSourceImpact, sourceImpactScope, sourceImpactSessionScope, validateSourceImpact, type WorkflowSourceImpact } from "../src/workflow-source-impact";
import type { Work } from "../src/workflows";

const work = { tenant_id: "tenant-isolated", case_id: "case-isolated", revision: 2, sha256: "a".repeat(64), evidence: [{ evidence_id: "directory-isolated" }, { evidence_id: "unassessed-isolated" }] } as Work;
function response(): WorkflowSourceImpact {
  return { schema_version: "workflow-source-impact/1", tenant_id: work.tenant_id, case_id: work.case_id, revision: 2, work_sha256: work.sha256, checked_at: "2026-10-02T12:00:00Z", capabilities: [{ capability_id: "company_directory", label: "Directorio", evidence_ids: ["directory-isolated"], serving_state: "active", since: null, customer_message: null, decision_revision: null }], unassessed_evidence_ids: ["unassessed-isolated"] };
}
beforeEach(() => vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } }));
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("requests the exact revision and verifies all workflow bindings", async () => {
  const fetcher = vi.fn(async (_url: string) => Response.json(response()));
  vi.stubGlobal("fetch", fetcher);
  await expect(readWorkSourceImpact("isolated-token", work)).resolves.toEqual(response());
  const url = new URL(fetcher.mock.calls[0]![0], window.location.origin);
  expect(url.searchParams.get("path")).toBe("/v1/workflows/case-isolated/source-impact");
  expect(url.searchParams.get("revision")).toBe("2");
});

it.each([{ tenant_id: "other-tenant" }, { case_id: "other-case" }, { revision: 1 }, { revision: 3 }, { work_sha256: "b".repeat(64) }])("rejects foreign, historic/head or changed-content responses %j", async changes => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ...response(), ...changes })));
  await expect(readWorkSourceImpact("isolated-token", work)).rejects.toThrow("SOURCE_IMPACT_SCOPE_MISMATCH");
});

it.each(["foreign", "missing", "duplicate", "overlap", "duplicate-capability", "unknown-capability", "message-missing"])("rejects malformed assessment coverage: %s", fault => {
  const result = response();
  if (fault === "foreign") result.capabilities[0]!.evidence_ids = ["other-evidence"];
  if (fault === "missing") result.unassessed_evidence_ids = [];
  if (fault === "duplicate") result.capabilities[0]!.evidence_ids.push("directory-isolated");
  if (fault === "overlap") result.unassessed_evidence_ids.push("directory-isolated");
  if (fault === "duplicate-capability") result.capabilities.push(result.capabilities[0]!);
  if (fault === "unknown-capability") Object.assign(result.capabilities[0]!, { capability_id: "publisher-script" });
  if (fault === "message-missing") result.capabilities[0]!.serving_state = "quarantined";
  expect(() => validateSourceImpact(result, work)).toThrow();
});

it("never renders an old successful annotation after the displayed revision or hash changes", () => {
  const saved = { scope: sourceImpactScope(work), result: { status: "ready" as const, value: response() } };
  for (const change of [{ revision: 3 }, { sha256: "b".repeat(64) }, { tenant_id: "another" }, { case_id: "another" }]) {
    expect(displayedSourceImpact(saved, sourceImpactScope({ ...work, ...change }))).toEqual({ status: "pending" });
  }
});

it("a late old request cannot describe the newly displayed revision", async () => {
  let resolve!: (value: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(finish => { resolve = finish; })));
  const pending = readWorkSourceImpact("isolated-token", work);
  const current = { ...work, revision: 3, sha256: "b".repeat(64) };
  resolve(Response.json(response()));
  const old = await pending;
  expect(displayedSourceImpact({ scope: sourceImpactScope(work), result: { status: "ready", value: old } }, sourceImpactScope(current))).toEqual({ status: "pending" });
});

it.each(["pending", "error"] as const)("%s does not imply unblocked sources", status => {
  const html = renderToStaticMarkup(createElement(SourceImpactNotice, { state: { status }, revision: 2 }));
  expect(html).not.toContain("Sin bloqueo");
  expect(html).toContain(status === "pending" ? "pendiente de verificar" : "No se pudo verificar");
});

it("operational availability remains distinct from unmapped evidence and source freshness", () => {
  const html = renderToStaticMarkup(createElement(SourceImpactNotice, { state: { status: "ready", value: response() }, revision: 2 }));
  expect(html).toContain("Sin bloqueo operativo registrado");
  expect(html).toContain("sin evaluación de estado");
  expect(html).toContain("No determina frescura, sustitución de fuentes ni aprobación");
});

it("shows a current quarantine beside its exact evidence and preserves the report cutoff", () => {
  const value = response();
  Object.assign(value.capabilities[0]!, { serving_state: "quarantined", customer_message: "Fuente en revisión de su contrato." });
  const html = renderToStaticMarkup(createElement(SourceImpactNotice, { state: { status: "ready", value }, revision: 2, evidenceId: "directory-isolated" }));
  expect(html).toContain("En cuarentena");
  expect(html).toContain("mantienen su contenido y fecha de corte");
  expect(html).not.toContain("Sin bloqueo");
  expect(html).not.toContain("sin evaluación de estado");
});

it("invalidates saved-case and report annotations synchronously on token rotation", () => {
  for (const binding of [sourceImpactScope(work), JSON.stringify([work.tenant_id, work.case_id, work.revision])]) {
    const prior = { scope: sourceImpactSessionScope("old-isolated-token", binding), result: { status: "ready" as const, value: response() } };
    expect(displayedSourceImpact(prior, sourceImpactSessionScope("new-isolated-token", binding))).toEqual({ status: "pending" });
  }
});

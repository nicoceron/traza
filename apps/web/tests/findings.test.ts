// Isolated finding fixtures: synthetic source observations, never a real listing or company.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { findingSearch, validFindingAddress } from "../src/finding-links";
import { findingActions, findingEvidenceRefs, findingsOf, findingSubject, screeningDetail, selectedFinding } from "../src/findings";
import { canonicalHash } from "../src/opportunities";
import { initialContent, validateWork, type Work } from "../src/workflows";
import { FindingAccess } from "../src/screens/FindingScreen";
import { FindingDetail, FindingReadFailure } from "../src/components/FindingWorkspace";
import { PrivateRequestError } from "../src/private-cases";

const access = vi.hoisted(() => ({ session: null as null | { token: string; expiresAt?: string; principal: { tenant_id: string; principal_id: string; permissions: string[] } } }));
vi.mock("@tanstack/react-router", () => ({ getRouteApi: () => ({}), Link: ({ children }: { children: unknown }) => children }));
vi.mock("../src/components/PrivateWorkspace", () => ({ usePrivateWorkspace: () => access, PrivateWorkspaceAccess: () => "Private sign-in control" }));
afterEach(() => { access.session = null; });

async function evidence(evidence_id: string, kind: string, payload: Record<string, unknown>) {
  return { evidence_id, kind, source_identity: `isolated-${kind}`, source_revision: "isolated-r1", observed_at: "2026-09-01T00:00:00Z", complete: true, payload, sha256: await canonicalHash(payload) };
}
const check = (check_id: string, outcome: string, review = "unreviewed", evidence_ids: string[] = []) => ({ check_id, label: `Isolated ${check_id}`, required: true, execution: "succeeded", identity: "unresolved", outcome, provenance: "official_publication", processing: "deterministic_calculation", review, evidence_ids, receipt: review === "unreviewed" ? "" : "Isolated receipt", rationale: review === "unreviewed" ? "" : "Isolated rationale", valid_until: null });

async function fixture(revision = 4): Promise<Work> {
  const screening = await evidence("screening-ofac", "screening", { subject_name: "Isolated subject", check: { source_id: "OFAC_SDN", status: "matched", candidates: [{ listing_id: "isolated-1", name: "ISOLATED LISTED NAME", matched_name: "ISOLATED SUBJECT", method: "normalized_primary_name" }], not_checked: ["date_of_birth"], list_version: "isolated-version", evidence: [{ source_url: "https://example.test/isolated-list" }] } });
  const subject = await evidence("directory-subject", "directory", { name: "Isolated subject SAS", identifier_masked: "******123", identifier_scheme: "NIT_CO_BASE" });
  const policy = await evidence("policy-isolated", "policy", { isolated: true });
  const content = initialContent("owner-a");
  content.checks = [check("source-OFAC_SDN", "candidate_finding", "unreviewed", ["screening-ofac"]), check("source-UN", "no_match_within_scope"), check("manual-reviewed", "candidate_finding", "rejected_match")] as Work["content"]["checks"];
  const record = { case_id: "case-test", tenant_id: "tenant-a", kind: "relationship", revision, title: "Isolated relationship", content, evidence: [screening, subject, policy], updated_by: "owner-a", updated_at: "2026-09-01T00:00:00Z", decision_by: null, decision_at: null, previous_sha256: "a".repeat(64), reopened_reason: null };
  return validateWork({ ...record, sha256: await canonicalHash(record) }, "tenant-a");
}
const scope = (permissions: string[], actor = "reviewer-a") => ({ tenant: "tenant-a", actor, permissions });

it("validates workspace-bound addresses and closed search parameters", () => {
  expect(validFindingAddress("tenant-a", "case-test")).toBe(true);
  expect(validFindingAddress("tenant-a", "<script>")).toBe(false);
  expect(findingSearch({ revision: "3", check: "source-OFAC_SDN" })).toEqual({ revision: 3, check: "source-OFAC_SDN" });
  expect(findingSearch({ revision: 0, check: "bad check" })).toEqual({});
  expect(findingSearch({ revision: "1e3" })).toEqual({});
});

it("separates candidate findings from other source outcomes and prefers unresolved ones", async () => {
  const work = await fixture();
  const findings = findingsOf(work);
  expect(findings.map(item => [item.check.check_id, item.pending])).toEqual([["source-OFAC_SDN", true], ["manual-reviewed", false]]);
  expect(selectedFinding(findings, undefined)?.check.check_id).toBe("source-OFAC_SDN");
  expect(selectedFinding(findings, "manual-reviewed")?.check.check_id).toBe("manual-reviewed");
  expect(screeningDetail(findings[0]!.evidence[0]!)?.check.candidates[0]?.listing_id).toBe("isolated-1");
  expect(findingSubject(work)).toMatchObject({ name: "Isolated subject SAS", identifier_masked: "******123" });
  const refs = findingEvidenceRefs(work, findings[0]!);
  expect(refs).toEqual([expect.objectContaining({ evidence_id: "screening-ofac", object_id: "case-test:4", access_class: "TENANT_PRIVATE", uri: "https://example.test/isolated-list" })]);
});

it("offers only actions the current authority supports and never a finding-based approval", async () => {
  const work = await fixture(), finding = findingsOf(work)[0]!;
  const writer = findingActions(work, finding, { actor: "reviewer-a", permissions: ["case:read", "case:write"], current: true });
  expect(Object.fromEntries(writer.map(action => [action.id, action.available]))).toEqual({ review: true, escalate: true, approve: false });
  const reader = findingActions(work, finding, { actor: "reviewer-a", permissions: ["case:read"], current: true });
  expect(reader.filter(action => action.available)).toEqual([]);
  const historical = findingActions(work, finding, { actor: "reviewer-a", permissions: ["*"], current: false });
  expect(historical.map(action => [action.id, action.available])).toEqual([["current", true], ["review", false], ["escalate", false], ["approve", false]]);
});

it("keeps direct addresses private until the matching workspace signs in", () => {
  const render = (workspaceId = "tenant-a", caseId = "case-test") => renderToStaticMarkup(createElement(FindingAccess, { workspaceId, caseId, search: {} }));
  expect(render()).toContain("Inicia sesión para abrir este hallazgo");
  access.session = { token: "isolated", principal: { tenant_id: "tenant-b", principal_id: "actor-b", permissions: ["*"] } };
  expect(render()).toContain("No se consultó el caso con la sesión actual");
  expect(render("tenant-a", "<script>")).toContain("Dirección de hallazgo no válida");
});

it("renders evidence, identifiers, outcome, rationale, reviewer and boundaries", async () => {
  const work = await fixture();
  const html = renderToStaticMarkup(createElement(FindingDetail, { work, head: 5, checkId: undefined, onSelect() {}, scope: scope(["case:read", "case:write"]) }));
  for (const text of ["Revisión histórica. La revisión actual del caso es la 5", "Isolated subject SAS · NIT_CO_BASE ******123", "Hallazgo: Isolated source-OFAC_SDN", "Hallazgo candidato", "isolated-1", "ISOLATED LISTED NAME", "No verificado en esta fuente: date_of_birth", "no registra un revisor individual", "no confirma identidad", "Un hallazgo no decide el caso", "Abrir la revisión actual del caso"]) expect(html).toContain(text);
  expect(html).not.toContain("source-UN)");
});

it.each([404, 403, 401, 503])("distinguishes access and service failure %s without inventing an empty result", status => {
  const html = renderToStaticMarkup(createElement(FindingReadFailure, { error: new PrivateRequestError("PRIVATE_TEST", status), retry() {} }));
  expect(html).toContain(status === 404 ? "Caso no disponible" : status === 403 ? "No se muestra contenido conservado" : status === 401 ? "Vuelve a iniciar sesión" : "no significa que no existan hallazgos");
  expect(html).not.toContain("Sin hallazgos candidatos");
});

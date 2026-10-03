// Synthetic retained responses; no live records or credentials.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { RelationshipViews } from "../src/components/PrivateRelationships";
import { canonicalHash } from "../src/opportunities";
import { privateCaseRequest } from "../src/private-cases";
import { readRelationships, recordRelationship, reviewRelationship } from "../src/relationship-assertions";
import type { RelationshipAssertion, RelationshipView } from "../src/relationship-schema";
import { reportSearch } from "../src/unfinished-work";
import { initialContent, reconcileWork, workPending, type Work } from "../src/workflows";

class Storage {
  values = new Map<string, string>();
  getItem(key: string) { return this.values.get(key) ?? null; }
  setItem(key: string, value: string) { this.values.set(key, value); }
  removeItem(key: string) { this.values.delete(key); }
}
const scope = { tenant: "tenant-test", actor: "actor-test" };
const token = "synthetic-relationship-token";
const quote = "  Synthetic company operates Synthetic site. <script>inert</script>  ";
const current = () => true;

async function fixture() {
  const selection = {
    kind: "document_extraction" as const, document_id: "document-one", document_revision: 3,
    document_sha256: "d".repeat(64), extraction_id: "extraction-one", extraction_revision: 2,
    extraction_sha256: "e".repeat(64),
  };
  const quoteHash = await canonicalHash(quote);
  const citation = {
    selection, provenance: "customer_record" as const, processing: "extracted_value" as const,
    source_identity: "document-one", source_revision: "3", artifact_sha256: "f".repeat(64),
    locator: { document_id: "document-one", object_sha256: "f".repeat(64), page_number: 1,
      method: "text_layer_span" as const, start: 0, end: quote.length,
      page_text_sha256: "a".repeat(64), quote_sha256: quoteHash },
    extraction_review: "accepted" as const, quote_sha256: quoteHash,
  };
  const source = { kind: "directory" as const, evidence_id: "directory-one", evidence_sha256: "b".repeat(64) };
  const target = { kind: "document" as const, entity_kind: "site" as const, citation: selection };
  const raw = {
    schema_version: "private-relationship/1" as const, assertion_id: "site-one", version: 1,
    terms: { source, target, relation: "operates_at" as const, as_of: "2026-10-02",
      valid_from: null, valid_to: null, date_basis: "reviewer_declared" as const },
    source: { selection: source, label_sha256: await canonicalHash("Synthetic company"), citation: null },
    target: { selection: target, label_sha256: await canonicalHash("Synthetic site"), citation },
    citations: [citation], scope_sha256: "c".repeat(64), rationale: "Human declaration, not legal title or ownership.",
    material_authors: [scope.actor], review: "proposed" as const, review_reason: "", reviewed_by: null,
    reviewed_at: null, updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", previous_sha256: null,
  };
  const record: RelationshipAssertion = { ...raw, sha256: await canonicalHash(raw) };
  const value = {
    case_id: "case-test", tenant_id: scope.tenant, kind: "relationship" as const, revision: 2,
    title: "Synthetic relationships", content: { ...initialContent(scope.actor), relationship_assertions: [record] },
    evidence: [], updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", decision_by: null,
    decision_at: null, previous_sha256: "b".repeat(64), reopened_reason: null,
  };
  const work: Work = { ...value, sha256: await canonicalHash(value) };
  const view: RelationshipView = {
    tenant_id: scope.tenant, case_id: work.case_id, revision: work.revision, work_sha256: work.sha256,
    checked_at: "2026-10-02T12:00:00Z", items: [{
      assertion_id: record.assertion_id, assertion_sha256: record.sha256, evidence_state: "current",
      date_coverage: "unknown", source_label: "Synthetic company", target_label: "Synthetic site", quotes: [quote],
    }],
  };
  const body = {
    expected_revision: work.revision, expected_sha256: work.sha256, assertion_id: record.assertion_id,
    prior_sha256: record.sha256, terms: record.terms, citations: [selection], rationale: record.rationale,
  };
  return { work, record, view, body };
}

beforeEach(() => {
  vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } });
  vi.stubGlobal("sessionStorage", new Storage());
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("checks exact retained assertion, current labels and literal quote hashes", async () => {
  const { work, view } = await fixture();
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(view)));
  expect(await readRelationships(token, work, current)).toEqual(view);
});

it.each(["tenant", "case", "revision", "work", "assertion", "label", "quote", "duplicate", "withheld"])("rejects %s binding failure", async fault => {
  const { work, view } = await fixture();
  const item = view.items[0]!;
  if (fault === "tenant") view.tenant_id = "other";
  if (fault === "case") view.case_id = "other";
  if (fault === "revision") view.revision = 1;
  if (fault === "work") view.work_sha256 = "f".repeat(64);
  if (fault === "assertion") item.assertion_sha256 = "f".repeat(64);
  if (fault === "label") item.target_label = "Unbound label";
  if (fault === "quote") item.quotes = ["Unbound quote"];
  if (fault === "duplicate") view.items.push(item);
  if (fault === "withheld") item.evidence_state = "evidence_unavailable";
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(view)));
  await expect(readRelationships(token, work, current)).rejects.toThrow();
});

it.each(["evidence_unavailable", "evidence_changed", "assertion_changed", "scope_changed", "withdrawn"] as const)("withholds %s text while preserving immutable references", async state => {
  const { work, view } = await fixture();
  Object.assign(view.items[0]!, { evidence_state: state, source_label: null, target_label: null, quotes: [] });
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(view)));
  expect((await readRelationships(token, work, current)).items[0]!.quotes).toEqual([]);
  expect(work.content.relationship_assertions![0]!.target.citation!.selection.kind).toBe("document_extraction");
});

it("stops a deferred read after session replacement", async () => {
  const { work, view } = await fixture();
  let live = true;
  let resolve!: (value: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(done => { resolve = done; })));
  const pending = readRelationships(token, work, () => live);
  live = false;
  resolve(Response.json(view));
  await expect(pending).rejects.toThrow("WORK_SCOPE_CHANGED");
});

it("keeps lost-reply intent opaque and recovers the exact historical readback", async () => {
  const { work, body, record } = await fixture();
  const keys: string[] = [];
  let fail = true;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "POST") {
      keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!);
      if (fail) { fail = false; throw Error("Reply lost"); }
    }
    return Response.json(work);
  }));
  await expect(recordRelationship(token, scope, work, body, current)).rejects.toThrow("Reply lost");
  const original = workPending(scope);
  expect(original).not.toBeNull();
  expect(JSON.stringify([...((sessionStorage as unknown as Storage).values).values()])).not.toContain(record.rationale);
  await expect(recordRelationship(token, scope, work, { ...body, rationale: "Different private intent" }, current)).rejects.toThrow("RECONCILE");
  expect(workPending(scope)).toEqual(original);
  expect(await recordRelationship(token, scope, work, body, current)).toEqual(work);
  expect(keys[0]).toBe(keys[1]);
  expect(workPending(scope)).toBeNull();
});

it("does not send an obsolete command or discard a denied recovery marker", async () => {
  const { work, body } = await fixture();
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  await expect(recordRelationship(token, scope, work, body, () => false)).rejects.toThrow("WORK_SCOPE_CHANGED");
  expect(fetcher).not.toHaveBeenCalled();
  vi.stubGlobal("fetch", vi.fn(async () => { throw Error("lost"); }));
  await expect(recordRelationship(token, scope, work, body, current)).rejects.toThrow("lost");
  const marker = workPending(scope);
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ error: { code: "PERMISSION_DENIED" } }, { status: 403 })));
  await expect(reconcileWork(token, scope, current)).rejects.toThrow("PERMISSION_DENIED");
  expect(workPending(scope)).toEqual(marker);
});

it("clears a validation refusal only with an authorized exact operation absence", async () => {
  const { work, body } = await fixture();
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => Response.json({ error: {
    code: init.method === "POST" ? "RELATIONSHIP_EVIDENCE_CHANGED" : "WORK_OPERATION_NOT_FOUND",
  } }, { status: init.method === "POST" ? 409 : 404 })));
  await expect(recordRelationship(token, scope, work, body, current)).rejects.toThrow("RELATIONSHIP_EVIDENCE_CHANGED");
  expect(workPending(scope)).toBeNull();
});

it("normalizes review rationale before digest and uses the exact retained assertion", async () => {
  const { work, record } = await fixture();
  let posted: Record<string, unknown> | undefined;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "POST") posted = JSON.parse(String(init.body));
    return Response.json(work);
  }));
  await reviewRelationship(token, scope, work, record.assertion_id, "withdrawn", "  Withdraw this private declaration.  ", current);
  expect(posted).toMatchObject({ assertion_sha256: record.sha256, rationale: "Withdraw this private declaration." });
  expect(posted).not.toHaveProperty("review");
});

it.each(["", "?revision=0", "?revision=1&revision=2", "?revision=1&tenant_id=other"])("refuses ambiguous private relationship query %s without fetch", async query => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(privateCaseRequest(token, "/v1/workflows/case-test/relationships" + query)).rejects.toThrow("QUERY");
  expect(fetcher).not.toHaveBeenCalled();
});

it("renders the same finite IDs in table, directed graph and timeline with explicit unknown dates", async () => {
  const { record, view } = await fixture();
  const html = renderToStaticMarkup(createElement(RelationshipViews, {
    rows: [record], view, selected: record.assertion_id, select: () => {},
  }));
  expect(html.match(/aria-pressed="true"/g)).toHaveLength(3);
  expect(html).toContain("Grafo dirigido equivalente · 1 aristas");
  expect(html).toContain("Inicio desconocido");
  expect(html).toContain("Fin desconocido");
  expect(html).toContain('<g role="button" tabindex="0"');
  expect(html).toContain('<div class="table-scroll" role="region" aria-label="Tabla de relaciones privadas" tabindex="0">');
  expect(html).not.toContain("<script>");
  expect(html).not.toContain(quote);
  const empty = renderToStaticMarkup(createElement(RelationshipViews, { rows: [], view, selected: record.assertion_id, select: () => {} }));
  expect(empty).not.toContain('aria-pressed="true"');
});

it("retains a closed tenant-bound section URL without interfering with report deep links", () => {
  expect(reportSearch({ tenant: scope.tenant, tab: "relationships" })).toEqual({ tenant: scope.tenant, tab: "relationships" });
  expect(reportSearch({ tab: "relationships" }).invalid).toBe(true);
  expect(reportSearch({ tenant: scope.tenant, tab: "arbitrary" }).invalid).toBe(true);
});

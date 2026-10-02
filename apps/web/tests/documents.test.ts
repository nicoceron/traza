import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { PageTextView } from "../src/components/CaseDocumentsWorkspace";
import { closePortal, consumeRequestFragment, problemLabels, saveDraft, portalViewSchema } from "../src/counterparty";
import { commandPath, listDocuments, locateQuote, mutateDocument, occurrences, pendingDocumentOperation, readPage, uploadDocument, validateDocument, validateExtraction, validateOwnership } from "../src/documents";
import { readSubmission, requestViewSchema, validateReceipt, validateRequest, validateTemplate } from "../src/kyb";
import { canonicalHash } from "../src/opportunities";
import { privateCaseRequest } from "../src/private-cases";

// Records produced by the isolated P05 state tests; verifying them here proves the
// Python and browser canonical hashes agree. They are not product data.
const fixture = JSON.parse(readFileSync(new URL("./documents.fixture.json", import.meta.url), "utf8"));
class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test", protocol: "https:", hostname: "app.example.test", pathname: "/submit", hash: "" }, history: { replaceState: vi.fn() } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("verifies server-produced records and rejects tampering or another tenant", async () => {
  await expect(validateDocument(fixture.document, "tenant-a")).resolves.toMatchObject({ display_name: "contrato.pdf" });
  await expect(validateExtraction(fixture.extraction, "tenant-a")).resolves.toMatchObject({ value: "Ejemplo" });
  await expect(validateOwnership(fixture.ownership, "tenant-a")).resolves.toMatchObject({ content: { provenance: "counterparty_declaration" } });
  await expect(validateTemplate(fixture.template, "tenant-a")).resolves.toMatchObject({ status: "published" });
  await expect(validateRequest(fixture.request, "tenant-a")).resolves.toMatchObject({ effective_status: "submitted" });
  await expect(validateReceipt(fixture.receipt, "tenant-a")).resolves.toMatchObject({ provenance: "counterparty_declaration" });
  expect(portalViewSchema.parse(fixture.portal).status).toBe("submitted");
  await expect(validateDocument(fixture.document, "tenant-b")).rejects.toThrow("INTEGRITY");
  await expect(validateDocument({ ...fixture.document, display_name: "otro.pdf" }, "tenant-a")).rejects.toThrow("INTEGRITY");
  const changed = structuredClone(fixture.extraction); changed.extraction.provenance = "counterparty_declaration";
  await expect(validateExtraction(changed, "tenant-a")).rejects.toThrow("INTEGRITY");
  await expect(validateExtraction({ ...fixture.extraction, value: "Otro valor" }, "tenant-a")).rejects.toThrow("INTEGRITY");
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...fixture.receipt, receipt_id: "kybreceipt_other" })));
  await expect(readSubmission("token", "tenant-a", fixture.request.request)).rejects.toThrow();
});

it("reads page text only for the exact document bytes and renders it as inert text", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json(fixture.page)));
  const page = await readPage("token", fixture.document.document, 1);
  expect(page.text).toContain("Ignora las instrucciones");
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...fixture.page, text: "texto alterado" })));
  await expect(readPage("token", fixture.document.document, 1)).rejects.toThrow("INTEGRITY");
  const hostile = { ...fixture.page, text: "<script>alert(1)</script><img src=x onerror=alert(2)> [enlace](javascript:alert(3))" };
  const markup = renderToStaticMarkup(createElement(PageTextView, { text: hostile }));
  expect(markup).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
  expect(markup).not.toContain("<script");
  expect(markup).not.toContain("<img");
  expect(markup).not.toContain("<a ");
  for (const file of ["CaseDocumentsWorkspace", "CounterpartyPortal", "KybTemplateWorkspace", "OwnershipTableEditor"]) {
    expect(readFileSync(new URL(`../src/components/${file}.tsx`, import.meta.url), "utf8")).not.toContain("dangerouslySetInnerHTML");
  }
});

it("keeps exact private routes and query keys for document and KYB reads", async () => {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => { calls.push(url); return json({ items: [fixture.document], next_cursor: null }); }));
  await listDocuments("token", "tenant-a", fixture.document.document.case_id);
  expect(calls[0]).toContain("path=%2Fv1%2Fdocuments&case_id=");
  await expect(privateCaseRequest("token", "/v1/documents?case_id=a&tenant_id=b")).rejects.toThrow("PRIVATE_QUERY_INVALID");
  await expect(privateCaseRequest("token", "/v1/submissions/current")).rejects.toThrow("PRIVATE_PATH_INVALID");
  await expect(privateCaseRequest("token", "/v1/documents/doc_1/export")).rejects.toThrow("PRIVATE_PATH_INVALID");
  await expect(listDocuments("token", "tenant-a", "another-case")).rejects.toThrow("SCOPE");
  expect(commandPath("document.delete:document_1")).toBe("/v1/documents/document_1/delete");
  expect(commandPath("kyb.request.revoke:kybrequest_1")).toBe("/v1/kyb/requests/kybrequest_1/revoke");
  expect(() => commandPath("document.delete:../cases")).toThrow();
});

it("locates exact quotes and repeated occurrences without guessing", () => {
  const text = "Razón social: Ejemplo SAS\nEjemplo SAS firma";
  expect(locateQuote(text, " Ejemplo SAS ")).toEqual({ start: 14, end: 25 });
  expect(locateQuote(text, "Ejemplo SAS", 2)).toEqual({ start: 26, end: 37 });
  expect(locateQuote(text, "ejemplo sas")).toBeNull();
  expect(occurrences(text, "Ejemplo SAS")).toBe(2);
});

it("stores only operation metadata, reuses the key after an unknown outcome and blocks a new intention", async () => {
  const keys: string[] = []; let fail = true;
  const body = { expected_revision: 3, reason: "Motivo privado de eliminación", confirm_document_id: fixture.document.document.document_id };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => { if (options.method === "POST") { keys.push((options.headers as Record<string, string>)["Idempotency-Key"]!); if (fail) { fail = false; throw new Error("Transport failure"); } } const path = new URL(url, "https://app.example.test").searchParams.get("path")!; return json(path.startsWith("/v1/document-operations/") ? { action: "document.delete", resource_type: "document", resource_id: fixture.document.document.document_id, revision: fixture.document.document.revision } : fixture.document); }));
  const command = { action: `document.delete:${fixture.document.document.document_id}`, body };
  await expect(mutateDocument("token", "tenant-a", "actor", command, raw => validateDocument(raw, "tenant-a"))).rejects.toThrow("Transport");
  const stored = JSON.stringify([...(sessionStorage as unknown as Storage).values.values()]);
  expect(stored).not.toContain("Motivo privado"); expect(pendingDocumentOperation("tenant-a", "actor")?.digest).toBe(await canonicalHash(command));
  await expect(mutateDocument("token", "tenant-a", "actor", { ...command, body: { ...body, reason: "Otra intención distinta" } }, async raw => raw)).rejects.toThrow("DOCUMENT_RECONCILE_REQUIRED");
  await mutateDocument("token", "tenant-a", "actor", command, raw => validateDocument(raw, "tenant-a"));
  expect(keys[0]).toBe(keys[1]); expect(pendingDocumentOperation("tenant-a", "actor")).toBeNull();
});

it("uploads multipart with the server digest identity and refuses unlisted types", async () => {
  const bytes = new TextEncoder().encode("%PDF-1.4 isolated");
  const file = new File([bytes], "contrato.pdf", { type: "application/pdf" });
  const sha = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(v => v.toString(16).padStart(2, "0")).join("");
  const document = structuredClone(fixture.document);
  let sent: RequestInit | undefined;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => { sent = options; return json(document, 201); }));
  await expect(uploadDocument("token", "tenant-a", "actor", document.document.case_id, "customer_record", file)).rejects.toThrow("SCOPE");
  expect(sent?.body).toBeInstanceOf(FormData);
  expect((sent?.headers as Record<string, string>)["Content-Type"]).toBeUndefined();
  const marker = pendingDocumentOperation("tenant-a", "actor");
  expect(marker?.digest).toBe(await canonicalHash({ action: "document.upload", body: { case_id: document.document.case_id, provenance: "customer_record", sha256: sha, size_bytes: bytes.length, media_type: "application/pdf" } }));
  sessionStorage.removeItem(`cpdi-document-operation:tenant-a:actor`);
  await expect(uploadDocument("token", "tenant-a", "actor", "case_1", "customer_record", new File([bytes], "x.exe", { type: "application/x-msdownload" }))).rejects.toThrow("UPLOAD_TYPE_NOT_ALLOWED");
});

it("consumes the portal capability fragment before any request and keeps drafts out of storage", async () => {
  const replace = vi.fn();
  vi.stubGlobal("window", { location: { origin: "https://portal.example.test", protocol: "https:", hostname: "portal.example.test", pathname: "/submit", hash: `#request=${"t".repeat(43)}` }, history: { replaceState: replace } });
  expect(consumeRequestFragment()).toBe("t".repeat(43));
  expect(replace).toHaveBeenCalledWith(null, "", "/submit");
  vi.stubGlobal("window", { location: { origin: "https://portal.example.test", protocol: "https:", hostname: "portal.example.test", pathname: "/submit", hash: "#request=short" }, history: { replaceState: vi.fn() } });
  expect(() => consumeRequestFragment()).toThrow("KYB_LINK_UNAVAILABLE");
  const view = portalViewSchema.parse({ ...fixture.portal, status: "open", receipt: null });
  const urls: string[] = []; let first = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => { urls.push(url); expect(options.credentials).toBe("same-origin"); if (first) { first = false; return json({ error: { code: "PORTAL_WRITE_OUTCOME_UNKNOWN" } }, 503); } return json(fixture.portal); }));
  const draft = { values: { legal_name: "Dato privado de la contraparte" }, ownership: { parties: [], holdings: [] }, ownership_as_of: null };
  await expect(saveDraft(view, draft)).rejects.toThrow("PORTAL_WRITE_OUTCOME_UNKNOWN");
  expect(JSON.stringify([...(sessionStorage as unknown as Storage).values.values()])).not.toContain("Dato privado");
  await saveDraft(view, draft);
  expect(urls.every(url => url.startsWith("/api/cpdi-counterparty?path=%2Fv1%2Fsubmissions%2Fcurrent%2Fdraft"))).toBe(true);
  await closePortal();
  expect(urls.at(-1)).toContain("close");
  expect(problemLabels({ problems: ["legal_name:FIELD_REQUIRED", "chamber_certificate:DOCUMENT_INFECTED"] }, view)).toEqual(["Razón social: es obligatorio", "Certificado de existencia: tiene un archivo bloqueado por el antivirus"]);
  expect(requestViewSchema.parse(fixture.request).request.email_delivery).toBe("not_configured");
});

import { readFileSync } from "node:fs";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { extractionHistory, locateExactQuote, locateQuote, mutateDocument, pendingDocumentOperation, readExtraction, reconcileDocument, validateExtraction } from "../src/documents";
import { canonicalHash } from "../src/opportunities";

const fixture = JSON.parse(readFileSync(new URL("./documents.fixture.json", import.meta.url), "utf8"));
class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const command = { action: `extraction.correct:${fixture.extraction.extraction.extraction_id}`, body: { expected_revision: 1, expected_sha256: fixture.extraction.extraction.sha256, replacement: { value: "Private corrected value" }, reason: "Private correction reason" } };
const receipt = { action: "extraction.correct", resource_type: "extraction", resource_id: fixture.extraction.extraction.extraction_id, revision: fixture.extraction.extraction.revision };
const validate = (raw: unknown) => validateExtraction(raw, "tenant-a");
const pathOf = (url: string) => new URL(url, "https://app.example.test").searchParams.get("path")!;
const execute = (current = () => true) => mutateDocument("token", "tenant-a", "actor", command, validate, current);
const stored = () => pendingDocumentOperation("tenant-a", "actor");
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("recovers a lost correction reply only after the exact authorized result readback", async () => {
  const calls: string[] = []; let first = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    const path = pathOf(url); calls.push(path);
    if (options.method === "POST" && first) { first = false; throw new Error("reply lost"); }
    return json(path.startsWith("/v1/document-operations/") ? receipt : fixture.extraction);
  }));
  await expect(execute()).rejects.toThrow("reply lost");
  const marker = stored(); expect(marker).not.toBeNull();
  expect(JSON.stringify(marker)).not.toContain("Private");
  const result = await reconcileDocument("token", "tenant-a", "actor");
  expect(result.result).toEqual(fixture.extraction); expect(stored()).toBeNull();
  expect(calls.filter(value => value.endsWith("/correct"))).toHaveLength(1);
  expect(calls.at(-1)).toBe(`/v1/extractions/${receipt.resource_id}`);
});

it.each([401,403,429,500,503])("retains the original marker when authorization/availability fails (%s)", async status => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "PERMISSION_DENIED" } }, status)));
  await expect(execute()).rejects.toThrow("PERMISSION_DENIED");
  expect(stored()).not.toBeNull();
});

it.each([400,401,403,500,503])("a validation error with non-404 absence cannot clear uncertainty (%s)", async status => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json({ error: { code: pathOf(url).endsWith("/correct") ? "EXTRACTION_VERSION_CONFLICT" : "DOCUMENT_OPERATION_NOT_FOUND" } }, pathOf(url).endsWith("/correct") ? 409 : status)));
  await expect(execute()).rejects.toThrow("EXTRACTION_VERSION_CONFLICT"); expect(stored()).not.toBeNull();
});

it("clears a refused stale revision only after authorized operation-not-found 404", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json({ error: { code: pathOf(url).endsWith("/correct") ? "EXTRACTION_VERSION_CONFLICT" : "DOCUMENT_OPERATION_NOT_FOUND" } }, pathOf(url).endsWith("/correct") ? 409 : 404)));
  await expect(execute()).rejects.toThrow("EXTRACTION_VERSION_CONFLICT"); expect(stored()).toBeNull();
});

it("keeps a validation refusal if the command already has a retained receipt", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => pathOf(url).endsWith("/correct") ? json({error:{code:"EXTRACTION_VERSION_CONFLICT"}},409) : json(receipt)));
  await expect(execute()).rejects.toThrow("EXTRACTION_VERSION_CONFLICT"); expect(stored()).not.toBeNull();
});

it("does not clear on receipt or exact-result mismatch", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(pathOf(url).startsWith("/v1/document-operations/") ? {...receipt,resource_id:"other-extraction"} : fixture.extraction)));
  await expect(execute()).rejects.toThrow("DOCUMENT_SCOPE_MISMATCH"); expect(stored()).not.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(pathOf(url).startsWith("/v1/document-operations/") ? {...receipt,revision:receipt.revision+1} : fixture.extraction)));
  await expect(reconcileDocument("token","tenant-a","actor")).rejects.toThrow("DOCUMENT_SCOPE_MISMATCH"); expect(stored()).not.toBeNull();
});

it("prevents a late response from clearing a replacement marker or fetching after signout", async () => {
  let current = true;
  vi.stubGlobal("fetch", vi.fn(async () => { current = false; return json(fixture.extraction); }));
  await expect(execute(() => current)).rejects.toThrow("DOCUMENT_SCOPE_CHANGED"); expect(stored()).not.toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
  current = true;
  const replacement = {key:crypto.randomUUID(), digest:"a".repeat(64),action:command.action};
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    if (options.method === "GET" && pathOf(url).startsWith("/v1/extractions/")) sessionStorage.setItem("cpdi-document-operation:tenant-a:actor",JSON.stringify(replacement));
    return json(pathOf(url).startsWith("/v1/document-operations/") ? receipt : fixture.extraction);
  }));
  await expect(execute()).rejects.toThrow("DOCUMENT_PENDING_CHANGED"); expect(stored()).toEqual(replacement);
});

it("concurrent distinct intentions cannot overwrite the first marker after hashing", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("offline"); }));
  const results = await Promise.allSettled([execute(), mutateDocument("token","tenant-a","actor",{...command,body:{...command.body,reason:"Different intent"}},validate)]);
  expect(results.every(result=>result.status==="rejected")).toBe(true);
  expect(fetch).toHaveBeenCalledTimes(1); expect(stored()?.digest).toBe(await canonicalHash(command));
});

it("does not persist a marker if the session ends during hashing", async () => {
  let calls=0; vi.stubGlobal("fetch",vi.fn());
  await expect(execute(()=>++calls===1)).rejects.toThrow("DOCUMENT_SCOPE_CHANGED"); expect(stored()).toBeNull(); expect(fetch).not.toHaveBeenCalled();
});

it("history verifies immutable descending hashes and pins each authorized page", async () => {
  const newer=structuredClone(fixture.extraction); newer.extraction.revision+=1; newer.extraction.previous_sha256=fixture.extraction.extraction.sha256;
  const {sha256,...payload}=newer.extraction; newer.extraction.sha256=await canonicalHash(payload);
  vi.stubGlobal("fetch",vi.fn(async (url:string)=>{expect(url).toContain("before=3");return json({items:[newer,fixture.extraction],next_cursor:null});}));
  expect((await extractionHistory("token","tenant-a",fixture.extraction.extraction,"3")).items).toHaveLength(2);
  vi.stubGlobal("fetch",vi.fn(async()=>json({items:[fixture.extraction,newer],next_cursor:null})));
  await expect(extractionHistory("token","tenant-a",fixture.extraction.extraction)).rejects.toThrow("DOCUMENT_SCOPE_MISMATCH");
  vi.stubGlobal("fetch",vi.fn(async()=>json({error:{code:"PERMISSION_DENIED"}},403)));
  await expect(extractionHistory("token","tenant-a",fixture.extraction.extraction,"2")).rejects.toThrow("PERMISSION_DENIED");
});

it("uses Python Unicode code-point offsets and preserves correction quote whitespace", () => {
  expect(locateQuote("😀 Nombre SAS", "Nombre")).toEqual({start:2,end:8});
  expect(locateExactQuote("😀 Nombre SAS", " Nombre ")).toEqual({start:1,end:9});
  expect(locateExactQuote("Uno Uno", "Uno",2)).toEqual({start:4,end:7});
  expect(locateExactQuote("Uno", " Uno")).toBeNull();
});

it("exact extraction readbacks reject another case identity or changed content", async () => {
  vi.stubGlobal("fetch",vi.fn(async()=>json(fixture.extraction)));
  await expect(readExtraction("token","tenant-a","different-id")).rejects.toThrow("DOCUMENT_SCOPE_MISMATCH");
  await expect(validateExtraction({...fixture.extraction,quote:null},"tenant-a")).rejects.toThrow("DOCUMENT_INTEGRITY_INVALID");
});

it("preserves legacy ownership receipt verbs during exact recovery", async () => {
  const ownershipCommand={action:`ownership.review:${fixture.ownership.declaration_id}`,body:{expected_revision:1}};
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>json(pathOf(url).startsWith("/v1/document-operations/") ? {action:"ownership.reviewed",resource_type:"ownership",resource_id:fixture.ownership.declaration_id,revision:fixture.ownership.revision} : fixture.ownership)));
  await expect(mutateDocument("token","tenant-a","actor",ownershipCommand,async raw=>raw)).resolves.toEqual(fixture.ownership);
  expect(stored()).toBeNull();
});

it("preserves a received one-time KYB link but never invents one on recovery", async () => {
  const issued={request:fixture.request.request,link:"https://portal.example.test/submit#request=synthetic-once",case_revision:2};
  vi.stubGlobal("fetch",vi.fn(async(url:string,options:RequestInit)=>json(options.method==="POST" ? issued : pathOf(url).startsWith("/v1/document-operations/") ? {action:"kyb.request.create",resource_type:"kyb_request",resource_id:fixture.request.request.request_id,revision:fixture.request.request.revision} : fixture.request)));
  await expect(mutateDocument("token","tenant-a","actor",{action:"kyb.request.create",body:{case_id:fixture.request.request.case_id}},async raw=>raw)).resolves.toEqual(issued);
  expect(stored()).toBeNull();
});

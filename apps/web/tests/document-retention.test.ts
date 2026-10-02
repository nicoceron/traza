import { readFileSync } from "node:fs";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { pendingDocumentEvidence, pendingDocumentOperation, validateDocument } from "../src/documents";
import { previewDocumentRetention, recoverDocumentRetention, retireSubmittedDocument, retentionDocuments, type DocumentRetentionPlan } from "../src/document-retention";
import { canonicalHash } from "../src/opportunities";
import { privateCaseRequest } from "../src/private-cases";

const fixture = JSON.parse(readFileSync(new URL("./documents.fixture.json", import.meta.url), "utf8"));
const scope = { tenant: "tenant-a", actor: "actor", caseId: fixture.document.document.case_id };
const documentId = fixture.document.document.document_id;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {status,headers:{"content-type":"application/json"}});
const pathOf = (url: string) => new URL(url,"https://app.example.test").searchParams.get("path")!;
class Storage { values = new Map<string,string>(); getItem(key:string){return this.values.get(key)??null;} setItem(key:string,value:string){this.values.set(key,value);} removeItem(key:string){this.values.delete(key);} }
let preview: DocumentRetentionPlan;
let accepted: typeof fixture.document;
const receipt = { action:"document.retention",resource_type:"document",resource_id:documentId,revision:6 };
const marker = () => pendingDocumentOperation(scope.tenant,scope.actor);
const execute = (current=()=>true) => retireSubmittedDocument("token",scope,preview,documentId,"Private removal reason",current);
beforeEach(async()=>{
  vi.stubGlobal("window",{location:{origin:"https://app.example.test"}}); vi.stubGlobal("sessionStorage",new Storage());
  const plan = { schema_version:"submitted-document-retention/1" as const,tenant_id:scope.tenant,case_id:scope.caseId,document_id:documentId,document_revision:5,document_sha256:fixture.document.document.sha256,object_sha256:fixture.document.document.object.sha256,object_size_bytes:28,lifecycle_version:1,retain_until:"2026-08-27T12:00:00Z",submission_id:"submission_1",submission_sha256:"a".repeat(64),content_rows:7,content_bytes:100,extraction_revisions:2,document_revisions:5,active_holds:0,content_inventory_sha256:"b".repeat(64),linkage_sha256:"c".repeat(64),eligible:true,blockers:[] };
  preview={...plan,sha256:await canonicalHash(plan)};
  accepted=structuredClone(fixture.document); accepted.display_name=null; accepted.content_available=false;
  const doc=accepted.document; doc.revision=6; doc.previous_sha256=fixture.document.document.sha256; doc.quarantine="deletion_pending"; doc.request_id="request_1";
  doc.deletion={requested_by:"actor",requested_at:"2026-08-27T12:00:00Z",reason:"Private removal reason",object_sha256:doc.object.sha256,object_size_bytes:28,content_rows_removed:7,object_deleted:false,object_deleted_at:null,retention:{plan_sha256:preview.sha256,document_revision:5,document_sha256:preview.document_sha256,lifecycle_version:1,retain_until:preview.retain_until,submission_id:"submission_1",submission_sha256:preview.submission_sha256,content_inventory_sha256:preview.content_inventory_sha256,linkage_sha256:preview.linkage_sha256,content_bytes_removed:100,extraction_revisions_retained:2}};
  const {sha256,...payload}=doc; doc.sha256=await canonicalHash(payload);
});
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();});

it("preserves legacy document hashes and verifies exact scoped plans",async()=>{
  await expect(validateDocument(fixture.document,scope.tenant)).resolves.toEqual(fixture.document);
  vi.stubGlobal("fetch",vi.fn(async()=>json(preview)));
  await expect(previewDocumentRetention("token",scope,documentId,()=>true)).resolves.toEqual(preview);
  await expect(previewDocumentRetention("token",{...scope,caseId:"other-case"},documentId,()=>true)).rejects.toThrow("INTEGRITY");
  vi.stubGlobal("fetch",vi.fn(async()=>json({...preview,content_bytes:0})));
  await expect(previewDocumentRetention("token",scope,documentId,()=>true)).rejects.toThrow("INTEGRITY");
});

it("recovers lost retention reply through lifecycle-authorized exact receipt and clears only metadata",async()=>{
  const calls:string[]=[]; let drop=true;
  vi.stubGlobal("fetch",vi.fn(async(url:string,options:RequestInit)=>{const path=pathOf(url); calls.push(path); if(options.method==="POST"&&drop){drop=false;throw new Error("lost reply");}return json(path.includes("document-operations")?receipt:accepted);}));
  await expect(execute()).rejects.toThrow("lost reply"); expect(marker()).not.toBeNull(); expect(pendingDocumentEvidence(scope.tenant,scope.actor)).toBe(true); expect(JSON.stringify(marker())).not.toContain("Private");
  await expect(recoverDocumentRetention("token",scope,()=>true)).resolves.toEqual(accepted);
  expect(marker()).toBeNull(); expect(calls.filter(path=>path.endsWith("/retire"))).toHaveLength(1); expect(calls.some(path=>path.startsWith("/v1/lifecycle/document-operations/"))).toBe(true);
});

it("requires current case authority before recovering an operation",async()=>{
  vi.stubGlobal("fetch",vi.fn(async()=>{throw new Error("lost");})); await expect(execute()).rejects.toThrow();
  vi.stubGlobal("fetch",vi.fn(async()=>json(accepted)));
  await expect(recoverDocumentRetention("token",{...scope,caseId:"other-case"},()=>true)).rejects.toThrow("SCOPE"); expect(marker()).not.toBeNull(); expect(fetch).toHaveBeenCalledTimes(1);
});

it.each([401,403,429,500,503])("retains original uncertainty after permission/transport error %s",async status=>{
  vi.stubGlobal("fetch",vi.fn(async()=>json({error:{code:"PERMISSION_DENIED"}},status)));
  await expect(execute()).rejects.toThrow("PERMISSION_DENIED"); expect(marker()).not.toBeNull();
});

it("clears stale plan only after lifecycle-authorized original operation404",async()=>{
  const paths:string[]=[]; vi.stubGlobal("fetch",vi.fn(async(url:string)=>{const path=pathOf(url);paths.push(path);return json({error:{code:path.endsWith("/retire")?"DOCUMENT_RETENTION_PLAN_CHANGED":"DOCUMENT_OPERATION_NOT_FOUND"}},path.endsWith("/retire")?409:404);}));
  await expect(execute()).rejects.toThrow("PLAN_CHANGED"); expect(marker()).toBeNull(); expect(paths[1]).toContain("/v1/lifecycle/document-operations/");
});

it("does not clear on stale session or replaced marker after exact readback",async()=>{
  let active=true; vi.stubGlobal("fetch",vi.fn(async()=>{active=false;return json(accepted);}));
  await expect(execute(()=>active)).rejects.toThrow("SCOPE_CHANGED"); expect(marker()).not.toBeNull();
  active=true; const replacement={...marker()!,key:crypto.randomUUID()};
  vi.stubGlobal("fetch",vi.fn(async(url:string,options:RequestInit)=>{if(options.method==="GET"&&pathOf(url).includes("/documents/"))sessionStorage.setItem(`cpdi-document-operation:${scope.tenant}:${scope.actor}`,JSON.stringify(replacement));return json(pathOf(url).includes("document-operations")?receipt:accepted);}));
  await expect(execute()).rejects.toThrow("PENDING_CHANGED"); expect(marker()).toEqual(replacement);
});

it("does not display private names or arbitrary route/query content in lifecycle lists",async()=>{
  vi.stubGlobal("fetch",vi.fn(async()=>json({items:[accepted],next_cursor:null})));
  await expect(retentionDocuments("token",scope,undefined,()=>true)).resolves.toMatchObject({items:[accepted]});
  vi.stubGlobal("fetch",vi.fn(async()=>json({items:[fixture.document],next_cursor:null})));
  await expect(retentionDocuments("token",scope,undefined,()=>true)).rejects.toThrow("SCOPE");
  await expect(privateCaseRequest("token",`/v1/lifecycle/documents/${documentId}/retention-plan?tenant_id=other`)).rejects.toThrow("QUERY");
});

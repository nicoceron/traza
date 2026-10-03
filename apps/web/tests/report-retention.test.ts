import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { privateCaseRequest } from "../src/private-cases";
import { pendingReportRemoval, previewReportRetention, recoverReportRemoval, resumeReportRemoval, retireReportFamily, retryReportRemoval, verifyReportRemovalStatus, type ReportRetentionPlan } from "../src/report-retention";
const scope = {tenant:"tenant-a",actor:"actor-a",caseId:"case-a"}, reportId="report-a", hash="a".repeat(64), reason="Private exact removal reason";
const now="2026-10-02T12:00:00Z", current=()=>true;
class Storage { values=new Map<string,string>(); getItem(k:string){return this.values.get(k)??null;} setItem(k:string,v:string){this.values.set(k,v);} removeItem(k:string){this.values.delete(k);} }
const json=(v:unknown,status=200)=>new Response(JSON.stringify(v),{status,headers:{"content-type":"application/json"}});
const pathOf=(url:string)=>new URL(url,"https://app.example.test").searchParams.get("path")!;
const signed=async<T extends object>(body:T)=>({...body,sha256:await canonicalHash(body)});
let plan:ReportRetentionPlan;
async function admission() { const marker=pendingReportRemoval(scope)!;return signed({schema_version:"report-removal-admission/1",plan,created_by:scope.actor,created_at:now,key_sha256:await canonicalHash(marker.key),request_sha256:marker.digest,reason}); }
async function status() { return signed({admission:await admission(),completed:false,outcomes:[]}); }
const execute=(check=current)=>retireReportFamily("token",scope,plan,reportId,reason,check);
beforeEach(async()=>{
 vi.stubGlobal("window",{location:{origin:"https://app.example.test"}});vi.stubGlobal("sessionStorage",new Storage());
 const artifacts=(["input_json","evidence_json","html","pdf"] as const).map(kind=>({kind,artifact_hash:{algorithm:"sha256" as const,hex_digest:hash},object:{bucket:"isolated",key:`reports/${reportId}/${kind}/${hash}`,sha256:{algorithm:"sha256" as const,hex_digest:hash},size_bytes:1,content_type:null,etag:null}}));
 plan=await signed({schema_version:"report-retention-plan/1" as const,tenant_id:scope.tenant,principal_id:scope.actor,case_id:scope.caseId,selected_report_id:reportId,lifecycle_version:1,retain_until:now,family:[{report_id:reportId,report_version:2,report_state_sha256:hash,request_sha256:hash,case_revision:2,work_sha256:hash,derivative_sha256:null,parent_report_id:null,artifacts}],shares_sha256:hash,holds_sha256:hash,artifact_count:4,artifact_bytes:4,parent_preserved:false,blockers:[]});
});
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();});
it("verifies exact finite artifact keys, counts, plan hash, tenant and actor",async()=>{
 vi.stubGlobal("fetch",vi.fn(async()=>json(plan)));
 await expect(previewReportRetention("token",scope,reportId,current)).resolves.toEqual(plan);
 await expect(previewReportRetention("token",{...scope,actor:"other"},reportId,current)).rejects.toThrow("SCOPE");
 const modified=structuredClone(plan);modified.family[0]!.artifacts[0]!.object.key="reports/other/pdf/"+hash;
 const {sha256,...body}=modified;vi.stubGlobal("fetch",vi.fn(async()=>json(await signed(body))));
 await expect(previewReportRetention("token",scope,reportId,current)).rejects.toThrow("INTEGRITY");
});
it("lost reply recovers original admission and fresh status without repeating POST or storing reason",async()=>{
 let drop=true; const methods:string[]=[];
 vi.stubGlobal("fetch",vi.fn(async(url:string,opts:RequestInit)=>{methods.push(opts.method!);if(opts.method==="POST"&&drop){drop=false;throw new Error("lost reply");}return json(pathOf(url).includes("report-operations")?await admission():await status());}));
 await expect(execute()).rejects.toThrow("lost reply");expect(pendingReportRemoval(scope)).not.toBeNull();expect(JSON.stringify(pendingReportRemoval(scope))).not.toContain("Private");
 const receipt=await recoverReportRemoval("new-same-actor-token",scope,current);expect(receipt.completed).toBe(false);expect(pendingReportRemoval(scope)).toBeNull();expect(methods.filter(m=>m==="POST")).toHaveLength(1);
});
it("POST success still requires operation and fresh readback before clearing",async()=>{
 let paths:string[]=[];vi.stubGlobal("fetch",vi.fn(async(url:string)=>{const path=pathOf(url);paths.push(path);if(path.includes("report-removals"))throw new Error("readback lost");return json(await admission());}));
 await expect(execute()).rejects.toThrow("readback lost");expect(pendingReportRemoval(scope)).not.toBeNull();expect(paths).toHaveLength(3);
});
it.each([401,403,429,500,503])("keeps uncertain marker on authority or transport %s",async code=>{
 vi.stubGlobal("fetch",vi.fn(async()=>json({error:{code:"PERMISSION_DENIED"}},code)));await expect(execute()).rejects.toThrow("PERMISSION_DENIED");expect(pendingReportRemoval(scope)).not.toBeNull();
});
it("clears only explicit pre-admission stale refusal plus actual authorized operation404",async()=>{
 vi.stubGlobal("fetch",vi.fn(async(url:string)=>json({error:{code:pathOf(url).endsWith("retire")?"REPORT_RETENTION_PLAN_CHANGED":"REPORT_REMOVAL_OPERATION_NOT_FOUND"}},pathOf(url).endsWith("retire")?409:404)));
 await expect(execute()).rejects.toThrow("PLAN_CHANGED");expect(pendingReportRemoval(scope)).toBeNull();
});
it.each([401,403,500])("refusal with unverified absence %s preserves original marker",async code=>{
 vi.stubGlobal("fetch",vi.fn(async(url:string)=>json({error:{code:pathOf(url).endsWith("retire")?"REPORT_RETENTION_PLAN_CHANGED":"REPORT_REMOVAL_OPERATION_NOT_FOUND"}},pathOf(url).endsWith("retire")?409:code)));
 await expect(execute()).rejects.toThrow();expect(pendingReportRemoval(scope)).not.toBeNull();
});
it("concurrent admissions cannot overwrite the first marker",async()=>{
 let release!:()=>void;const wait=new Promise<void>(done=>{release=done;});
 vi.stubGlobal("fetch",vi.fn(async()=>{await wait;throw new Error("lost");}));
 const first=execute().catch(e=>e);const second=execute().catch(e=>e);await new Promise(done=>setTimeout(done,10));expect(fetch).toHaveBeenCalledTimes(1);release();const results=await Promise.all([first,second]);expect(results.some(e=>e.message==="REPORT_RETENTION_PENDING_REQUIRED")).toBe(true);expect(pendingReportRemoval(scope)).not.toBeNull();
});
it("same command retry keeps key and refuses changed private reason",async()=>{
 const sent:string[]=[];vi.stubGlobal("fetch",vi.fn(async(_url:string,opts:RequestInit)=>{sent.push((opts.headers as Record<string,string>)["Idempotency-Key"]!);throw new Error("lost");}));
 await expect(execute()).rejects.toThrow();const first=pendingReportRemoval(scope)!;
 await expect(retryReportRemoval("token",scope,reportId,"A changed different reason",current)).rejects.toThrow("ORIGINAL");expect(fetch).toHaveBeenCalledTimes(1);
 await expect(retryReportRemoval("token",scope,reportId,reason,current)).rejects.toThrow("lost");expect(sent).toEqual([first.key,first.key]);expect(pendingReportRemoval(scope)).toEqual(first);
});
it("changed session after reply keeps marker and prevents readback",async()=>{
 let active=true;vi.stubGlobal("fetch",vi.fn(async()=>{const receipt=await admission();active=false;return json(receipt);}));
 await expect(execute(()=>active)).rejects.toThrow("SCOPE_CHANGED");expect(fetch).toHaveBeenCalledTimes(1);expect(pendingReportRemoval(scope)).not.toBeNull();
});
it.each(["unmount", "session replacement"])("does not resume removal when %s occurs after the deferred read's final check",async()=>{
 vi.stubGlobal("fetch",vi.fn(async()=>{throw new Error("lost reply");}));await expect(execute()).rejects.toThrow();
 const retained=await status(), marker=pendingReportRemoval(scope);let release!:(value:Response)=>void;
 const deferred=new Promise<Response>(resolve=>{release=resolve;});
 vi.stubGlobal("fetch",vi.fn(()=>deferred));let epoch=0,checks=0;
 const check=()=>{if(++checks===3)queueMicrotask(()=>{epoch+=1;});return epoch===0;};
 const pending=resumeReportRemoval("token",scope,retained.admission.sha256,check);
 const refused=expect(pending).rejects.toThrow("REPORT_RETENTION_SCOPE_CHANGED");
 expect(fetch).toHaveBeenCalledTimes(1);release(json(retained));await refused;
 expect(fetch).toHaveBeenCalledTimes(1);expect(pendingReportRemoval(scope)).toEqual(marker);
});
it("late response cannot clear another pending command",async()=>{
 vi.stubGlobal("fetch",vi.fn(async()=>{throw new Error("lost");}));await expect(execute()).rejects.toThrow();const original=pendingReportRemoval(scope)!;let replacement=original;
 const receipt=await admission(), retained=await status();
 vi.stubGlobal("fetch",vi.fn(async(url:string)=>{if(pathOf(url).includes("report-removals")){replacement={...original,key:crypto.randomUUID()};sessionStorage.setItem(`cpdi.report-retention.v1:${JSON.stringify([scope.tenant,scope.actor,scope.caseId])}`,JSON.stringify(replacement));return json(retained);}return json(receipt);}));
 await recoverReportRemoval("token",scope,current);expect(pendingReportRemoval(scope)).toEqual(replacement);
});
it("does not accept completion without every exact artifact outcome",async()=>{
 vi.stubGlobal("fetch",vi.fn(async()=>{throw new Error("lost");}));await expect(execute()).rejects.toThrow();const a=await admission();const invalid=await signed({admission:a,completed:true,outcomes:[]});
 await expect(verifyReportRemovalStatus(invalid,scope,a.sha256)).rejects.toThrow("INTEGRITY");
});
it("closes methods and query parameters at the shared private boundary",async()=>{
 vi.stubGlobal("fetch",vi.fn());await expect(privateCaseRequest("token",`/v1/lifecycle/reports/${reportId}/retire`)).rejects.toThrow("QUERY");
 await expect(privateCaseRequest("token",`/v1/lifecycle/reports/${reportId}/retention-plan?tenant_id=other`)).rejects.toThrow("QUERY");
 expect(fetch).not.toHaveBeenCalled();
});

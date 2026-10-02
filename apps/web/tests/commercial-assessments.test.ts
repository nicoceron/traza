// Retained synthetic responses only; never inserted into a live workspace.
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { AssessmentRecord } from "../src/components/CommercialAssessmentPanel";
import { assessmentViewSchema, type CommercialAssessment } from "../src/commercial-assessment-schema";
import { assessmentLabels } from "../src/commercial-assessments";
import { canonicalHash } from "../src/opportunities";
import { readCommercialAssessments, recordCommercialAssessment } from "../src/commercial-assessments";
import { privateCaseRequest } from "../src/private-cases";
import { initialContent, mutateWork, workPending, type Work } from "../src/workflows";
class Storage { values = new Map<string,string>(); getItem(key:string){return this.values.get(key)??null;} setItem(key:string,value:string){this.values.set(key,value);} removeItem(key:string){this.values.delete(key);} }
const scope={tenant:"tenant-test",actor:"actor-test"};
const token="isolated-commercial-token";
beforeEach(()=>{vi.stubGlobal("window",{location:{origin:"http://127.0.0.1:18080"}});vi.stubGlobal("sessionStorage",new Storage());});
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks();});
async function fixture(){
 const citation={selection:{kind:"source_text" as const,evidence_id:"source",evidence_sha256:"a".repeat(64),observation_id:"row",field:"description" as const,start:0,end:4,quote_sha256:await canonicalHash("text")},provenance:"official_publication" as const,processing:"original_observation" as const,source_identity:"source",source_revision:"one",artifact_sha256:"a".repeat(64),locator:null,extraction_review:null,quote_sha256:await canonicalHash("text")};
 const record={schema_version:"commercial-assessment/1" as const,assessment_id:"fit",kind:"specification_fit" as const,candidate_evidence_id:null,scope_sha256:"a".repeat(64),requirement:"Synthetic requirement",conclusion:"supported" as const,rationale:"Human isolated assessment",citations:[citation],certificate:null,assessed_by:scope.actor,assessed_at:"2026-10-02T12:00:00Z"};
 const raw={case_id:"case-test",tenant_id:scope.tenant,kind:"opportunity" as const,revision:2,title:"Isolated",content:{...initialContent(scope.actor),commercial_assessments:[{...record,sha256:await canonicalHash(record)}]},evidence:[],updated_by:scope.actor,updated_at:"2026-10-02T12:00:00Z",decision_by:null,decision_at:null,previous_sha256:"b".repeat(64),reopened_reason:null};
 const work:Work={...raw,sha256:await canonicalHash(raw)};
 return {work,view:{tenant_id:scope.tenant,case_id:work.case_id,revision:2,work_sha256:work.sha256,checked_at:"2026-10-02T12:00:00Z",items:[{assessment_id:"fit",assessment_sha256:work.content.commercial_assessments![0]!.sha256,status:"current_human_assessment",quotes:["text"]}]}};
}
it("verifies current exact revision, assessment and authorized quote hashes",async()=>{const {work,view}=await fixture();const fetcher=vi.fn(async()=>Response.json(view));vi.stubGlobal("fetch",fetcher);expect(await readCommercialAssessments(token,work)).toEqual(view);expect(String(fetcher.mock.calls[0])).toBeDefined();});
it.each(["tenant","case","revision","work","assessment","quote","duplicate","withheld"])("rejects %s binding violations",async fault=>{const {work,view}=await fixture();if(fault==="tenant")view.tenant_id="other";if(fault==="case")view.case_id="other";if(fault==="revision")view.revision=1;if(fault==="work")view.work_sha256="c".repeat(64);if(fault==="assessment")view.items[0]!.assessment_sha256="c".repeat(64);if(fault==="quote")view.items[0]!.quotes=["altered"];if(fault==="duplicate")view.items.push(view.items[0]!);if(fault==="withheld")view.items[0]!.status="evidence_unavailable";vi.stubGlobal("fetch",vi.fn(async()=>Response.json(view)));await expect(readCommercialAssessments(token,work)).rejects.toThrow();});
it("withholds removed document text while retaining immutable references",async()=>{const {work,view}=await fixture();view.items[0]!.status="evidence_unavailable";view.items[0]!.quotes=[];vi.stubGlobal("fetch",vi.fn(async()=>Response.json(view)));expect((await readCommercialAssessments(token,work)).items[0]!.quotes).toEqual([]);});
it("does not accept another case's valid POST receipt or clear its marker",async()=>{const {work}=await fixture();vi.stubGlobal("fetch",vi.fn(async()=>Response.json(work)));await expect(mutateWork(token,scope,"commercial-assessment:another","/v1/workflows/another/commercial-assessments",{})).rejects.toThrow("WORK_SCOPE_MISMATCH");expect(workPending(scope)).not.toBeNull();});
it("uses the shared durable marker, exact readback and original command on lost reply",async()=>{const {work}=await fixture();const record=work.content.commercial_assessments![0]!;const body={expected_revision:2,assessment_id:"new-fit",kind:"specification_fit",candidate_evidence_id:null,requirement:record.requirement,conclusion:"supported",rationale:record.rationale,citations:record.citations.map(c=>c.selection),certificate:null};let lost=true;const keys:string[]=[];vi.stubGlobal("fetch",vi.fn(async(_url:string,init:RequestInit)=>{if(init.method==="POST"){keys.push((init.headers as Record<string,string>)["Idempotency-Key"]!);if(lost){lost=false;throw Error("lost");}}return Response.json(work);}));await expect(recordCommercialAssessment(token,scope,work,body,()=>true)).rejects.toThrow("lost");const marker=workPending(scope);expect(marker).not.toBeNull();expect(JSON.stringify([...((sessionStorage as unknown as Storage).values).values()])).not.toContain(record.requirement);expect(await recordCommercialAssessment(token,scope,work,body,()=>true)).toEqual(work);expect(keys[0]).toBe(keys[1]);expect(workPending(scope)).toBeNull();});
it("clears only a refused citation command plus an authorized exact absence",async()=>{const {work}=await fixture();vi.stubGlobal("fetch",vi.fn(async(_url:string,init:RequestInit)=>Response.json({error:{code:init.method==="POST"?"CERTIFICATE_TEXT_SUPPORT_REQUIRED":"WORK_OPERATION_NOT_FOUND"}},{status:init.method==="POST"?400:404})));await expect(mutateWork(token,scope,"commercial-assessment:case-test","/v1/workflows/case-test/commercial-assessments",{})).rejects.toThrow("CERTIFICATE");expect(workPending(scope)).toBeNull();});
it.each(["", "?revision=0", "?revision=1&revision=2", "?revision=1&tenant_id=other"])("refuses ambiguous read query %s locally",async query=>{const fetcher=vi.fn();vi.stubGlobal("fetch",fetcher);await expect(privateCaseRequest(token,"/v1/workflows/case-test/commercial-assessments"+query)).rejects.toThrow("QUERY");expect(fetcher).not.toHaveBeenCalled();});

it.each(["unknown", "expired", "issuer_only", "evidence_unavailable"] as const)("renders %s separately from historical human conclusions without exposing withheld quotes",async status=>{
 const {work,view}=await fixture();
 const dimension={target:"Case scope",observed:"Literal historical declaration",coverage:"within_scope" as const,citation_indexes:[0]};
 const record:CommercialAssessment={...work.content.commercial_assessments![0]!,kind:"certificate_scope",certificate:{document_kind:"issuer_accreditation",issuer:"Synthetic issuer",valid_from:"2025-01-01",valid_until:"2025-12-31",holder:dimension,activity:dimension,site:dimension,product:dimension}};
 const item={...view.items[0]!,status,quotes:status==="evidence_unavailable"?[]:["<script>inert</script>"]};
 const html=renderToStaticMarkup(createElement(AssessmentRecord,{record,item}));
 expect(html).toContain(assessmentLabels[status]);
 expect(html).toContain("Sustentado según el analista");
 expect(html).toContain("no certifica al proveedor");
 expect(html).toContain("afirmaciones históricas del analista");
 expect(html).toContain("Objetivo: Case scope");
 expect(html).not.toContain("<script>");
 if(status==="evidence_unavailable"){expect(html).not.toContain("inert");expect(html).toContain("Texto no disponible para interpretación actual");}
 else expect(html).toContain("&lt;script&gt;inert&lt;/script&gt;");
});

it("preserves exact Unicode quote boundaries using the server code-point limit",async()=>{
 const {view}=await fixture();const quote="  "+"😀".repeat(1996)+"  ";
 view.items[0]!.quotes=[quote];expect(assessmentViewSchema.parse(view).items[0]!.quotes).toEqual([quote]);
 view.items[0]!.quotes=[quote+"x"];expect(()=>assessmentViewSchema.parse(view)).toThrow();
});

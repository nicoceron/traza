import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { acknowledgeQueueItem, defaultQueueFilters, priorityOf, reviewQueue, type QueueItem } from "../src/review-queue";
const item = {tenant_id:"tenant-test",case_id:"case-test",revision:3,work_sha256:"a".repeat(64),kind:"relationship",title:"Isolated retained case",owner:"actor",review_state:"pending",updated_at:"2026-09-01T00:00:00Z",priority:"mandatory_evidence",priority_rule:"mandatory_gaps_then_candidate_findings_then_routine/1",priority_tier:0,missing_required:1,stale_required:0,candidate_findings:0,identity_reviews_pending:1,overdue_tasks:0,decision_expired:false,tasks:[],assigned_to_me:false,acknowledged:false,attention_sha256:""} satisfies QueueItem;
const page=(value:QueueItem,...more:QueueItem[])=>({items:[value,...more],next_cursor:"opaque-cursor",as_of:"2026-09-01T00:00:00Z",projection_watermark:9,ordering:"case_policy_priority_tier_then_newest_revision_then_case_id/1",default_priority_rule:"mandatory_gaps_then_candidate_findings_then_routine/1"});
const json=(value:unknown)=>new Response(JSON.stringify(value),{headers:{"Content-Type":"application/json"}});
beforeEach(async()=>{vi.stubGlobal("window",{location:{origin:"https://workspace.test",protocol:"https:"}});item.attention_sha256=await canonicalHash({work_sha256:item.work_sha256,missing_required:1,stale_required:0,overdue_tasks:0,decision_expired:false});});
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks();});
it("sends applied filter and opaque cursor while keeping customer cookie mode",async()=>{
  const fetch=vi.fn().mockResolvedValue(json(page(item)));vi.stubGlobal("fetch",fetch);
  const value=await reviewQueue("","tenant-test",{...defaultQueueFilters,query:"retained",assignment:"all",overdue:true},"opaque-before");
  expect(value.items[0].case_id).toBe("case-test");
  const url=new URL(fetch.mock.calls[0]![0],"https://workspace.test");
  expect(url.searchParams.get("path")).toBe("/v1/review-queue");
  const path=url;
  expect(path.searchParams.get("cursor")).toBe("opaque-before");expect(path.searchParams.get("overdue")).toBe("true");expect(path.searchParams.get("assignment")).toBe("all");
  expect(fetch.mock.calls[0]![1].headers).not.toHaveProperty("Authorization");
});
it("rejects foreign scope, forged priority and changed attention counts",async()=>{
  const fetch=vi.fn().mockResolvedValueOnce(json(page({...item,tenant_id:"other"}))).mockResolvedValueOnce(json(page({...item,priority:"routine"}))).mockResolvedValueOnce(json(page({...item,stale_required:1})));vi.stubGlobal("fetch",fetch);
  await expect(reviewQueue("","tenant-test",defaultQueueFilters)).rejects.toThrow("REVIEW_QUEUE_SCOPE_MISMATCH");
  await expect(reviewQueue("","tenant-test",defaultQueueFilters)).rejects.toThrow("REVIEW_QUEUE_INTEGRITY");
  await expect(reviewQueue("","tenant-test",defaultQueueFilters)).rejects.toThrow("REVIEW_QUEUE_INTEGRITY");
});
it("accepts an acknowledgement only for the exact actor revision and attention",async()=>{
  const ack={tenant_id:item.tenant_id,case_id:item.case_id,revision:item.revision,work_sha256:item.work_sha256,attention_sha256:item.attention_sha256,principal_id:"actor",acknowledged_at:"2026-09-01T00:00:01Z",reason:"Seen, without changing disposition"};
  const fetch=vi.fn().mockResolvedValueOnce(json({...ack,principal_id:"other"})).mockResolvedValueOnce(json({...ack,revision:4})).mockResolvedValueOnce(json(ack));vi.stubGlobal("fetch",fetch);
  await expect(acknowledgeQueueItem("","tenant-test","actor",item,"stable-key")).rejects.toThrow("REVIEW_QUEUE_ACK_MISMATCH");
  await expect(acknowledgeQueueItem("","tenant-test","actor",item,"stable-key")).rejects.toThrow("REVIEW_QUEUE_ACK_MISMATCH");
  expect((await acknowledgeQueueItem("","tenant-test","actor",item,"stable-key")).revision).toBe(3);
  for(const call of fetch.mock.calls)expect(call[1].headers["Idempotency-Key"]).toBe("stable-key");
  expect(JSON.parse(fetch.mock.calls[2]![1].body)).not.toHaveProperty("decision");
});
it("rejects unknown response fields and unavailable projections",async()=>{
  const fetch=vi.fn().mockResolvedValueOnce(json({...page(item),private_raw_data:"unexpected"})).mockResolvedValueOnce(new Response(JSON.stringify({error:{code:"REVIEW_QUEUE_INDEX_PENDING"}}),{status:503,headers:{"Content-Type":"application/json"}}));vi.stubGlobal("fetch",fetch);
  await expect(reviewQueue("","tenant-test",defaultQueueFilters)).rejects.toThrow();
  await expect(reviewQueue("","tenant-test",defaultQueueFilters)).rejects.toThrow("REVIEW_QUEUE_INDEX_PENDING");
});
it("verifies each item's tier under its own pinned rule and the declared order",async()=>{
  const findingsFirst="candidate_findings_then_mandatory_gaps_then_routine/1" as const;
  const both={missing_required:1,stale_required:0,candidate_findings:2};
  expect(priorityOf(findingsFirst,both)).toEqual({tier:0,category:"candidate_findings"});
  expect(priorityOf("mandatory_gaps_then_candidate_findings_then_routine/1",both)).toEqual({tier:0,category:"mandatory_evidence"});
  expect(priorityOf(findingsFirst,{missing_required:1,stale_required:0,candidate_findings:0})).toEqual({tier:1,category:"mandatory_evidence"});
  const finding={...item,case_id:"case-finding",priority_rule:findingsFirst,priority:"candidate_findings",priority_tier:0,candidate_findings:2} satisfies QueueItem;
  const routine={...item,case_id:"case-routine",missing_required:0,priority:"routine",priority_tier:2,updated_at:"2026-09-02T00:00:00Z"} satisfies QueueItem;
  routine.attention_sha256=await canonicalHash({work_sha256:routine.work_sha256,missing_required:0,stale_required:0,overdue_tasks:0,decision_expired:false});
  const fetch=vi.fn().mockResolvedValueOnce(json(page(finding,routine))).mockResolvedValueOnce(json(page(routine,finding))).mockResolvedValueOnce(json(page({...finding,priority_rule:"mandatory_gaps_then_candidate_findings_then_routine/1"}))).mockResolvedValueOnce(json(page({...finding,priority_rule:"risk_score/1" as never})));vi.stubGlobal("fetch",fetch);
  expect((await reviewQueue("","tenant-test",defaultQueueFilters)).items.map(value=>value.case_id)).toEqual(["case-finding","case-routine"]);
  await expect(reviewQueue("","tenant-test",defaultQueueFilters)).rejects.toThrow("REVIEW_QUEUE_ORDER_INVALID");
  await expect(reviewQueue("","tenant-test",defaultQueueFilters)).rejects.toThrow("REVIEW_QUEUE_INTEGRITY");
  await expect(reviewQueue("","tenant-test",defaultQueueFilters)).rejects.toThrow();
});

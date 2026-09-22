import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { acknowledgeQueueItem, defaultQueueFilters, reviewQueue, type QueueItem } from "../src/review-queue";
const item = {tenant_id:"tenant-test",case_id:"case-test",revision:3,work_sha256:"a".repeat(64),kind:"relationship",title:"Isolated retained case",owner:"actor",review_state:"pending",updated_at:"2026-09-01T00:00:00Z",priority:"mandatory_evidence",missing_required:1,stale_required:0,candidate_findings:0,identity_reviews_pending:1,overdue_tasks:0,decision_expired:false,tasks:[],assigned_to_me:false,acknowledged:false,attention_sha256:""} satisfies QueueItem;
const page=(value:QueueItem)=>({items:[value],next_cursor:"opaque-cursor",as_of:"2026-09-01T00:00:00Z",projection_watermark:9,priority_rule:"mandatory_gaps_then_candidate_findings_then_routine/1"});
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

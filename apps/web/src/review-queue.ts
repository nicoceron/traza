import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";

const id=z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const digest=z.string().regex(/^[a-f0-9]{64}$/);
// The closed, versioned rules a published policy may select (P01 PRIORITY_TIERS).
export const priorityTiers={
  "mandatory_gaps_then_candidate_findings_then_routine/1":["mandatory_evidence","candidate_findings","routine"],
  "candidate_findings_then_mandatory_gaps_then_routine/1":["candidate_findings","mandatory_evidence","routine"],
} as const;
export type PriorityRule=keyof typeof priorityTiers;
export const priorityRuleLabels:Record<PriorityRule,{name:string;explanation:string}>={
  "mandatory_gaps_then_candidate_findings_then_routine/1":{name:"Evidencia obligatoria primero",explanation:"Primero, información obligatoria faltante o vencida; después, hallazgos candidatos pendientes de revisión; en otro caso, revisión ordinaria."},
  "candidate_findings_then_mandatory_gaps_then_routine/1":{name:"Hallazgos candidatos primero",explanation:"Primero, hallazgos candidatos pendientes de revisión; después, información obligatoria faltante o vencida; en otro caso, revisión ordinaria."},
};
const ruleSchema=z.enum(Object.keys(priorityTiers) as [PriorityRule,...PriorityRule[]]);
/** Tier of a case's attention under its own pinned rule; the browser recomputes it. */
export function priorityOf(rule:PriorityRule,counts:{missing_required:number;stale_required:number;candidate_findings:number}){
  const present={mandatory_evidence:counts.missing_required+counts.stale_required>0,candidate_findings:counts.candidate_findings>0,routine:true};
  const tier=priorityTiers[rule].findIndex(category=>present[category]);
  return {tier,category:priorityTiers[rule][tier]!};
}
export const queueFiltersSchema=z.strictObject({query:z.string().max(120),kind:z.enum(["","opportunity","shortlist","relationship","market"]),assignment:z.enum(["all","mine","owned","assigned"]),owner:z.string().max(160),review_state:z.enum(["","pending","needs_information","conditionally_approved","approved","declined","expired"]),overdue:z.boolean(),freshness:z.enum(["all","missing","stale","current"]),acknowledged:z.enum(["all","hide","only"])});
export type QueueFilters=z.infer<typeof queueFiltersSchema>;
export const defaultQueueFilters:QueueFilters={query:"",kind:"",assignment:"mine",owner:"",review_state:"",overdue:false,freshness:"all",acknowledged:"hide"};
export const queueItemSchema=z.strictObject({tenant_id:id,case_id:id,revision:z.number().int().positive(),work_sha256:digest,kind:z.enum(["opportunity","shortlist","relationship","market"]),title:z.string(),owner:id,review_state:z.enum(["pending","needs_information","conditionally_approved","approved","declined","expired"]),updated_at:z.string().datetime({offset:true}),priority:z.enum(["mandatory_evidence","candidate_findings","routine"]),priority_rule:ruleSchema,priority_tier:z.number().int().min(0).max(2),missing_required:z.number().int().nonnegative(),stale_required:z.number().int().nonnegative(),candidate_findings:z.number().int().nonnegative(),identity_reviews_pending:z.number().int().nonnegative(),overdue_tasks:z.number().int().nonnegative(),decision_expired:z.boolean(),tasks:z.array(z.strictObject({task_id:id,title:z.string(),owner:id,due_date:z.string().nullable()})).max(100),assigned_to_me:z.boolean(),acknowledged:z.boolean(),attention_sha256:digest});
const pageSchema=z.strictObject({items:z.array(queueItemSchema).max(50),next_cursor:z.string().nullable(),as_of:z.string().datetime({offset:true}),projection_watermark:z.number().int().nonnegative(),ordering:z.literal("case_policy_priority_tier_then_newest_revision_then_case_id/1"),default_priority_rule:ruleSchema});
const acknowledgementSchema=z.strictObject({tenant_id:id,case_id:id,revision:z.number().int().positive(),work_sha256:digest,attention_sha256:digest,principal_id:id,acknowledged_at:z.string().datetime({offset:true}),reason:z.string()});
export type QueueItem=z.infer<typeof queueItemSchema>;
export type QueuePage=z.infer<typeof pageSchema>;
export async function reviewQueue(token:string,tenant:string,filters:QueueFilters,cursor:string|null=null) {
  const valid=queueFiltersSchema.parse(filters); const query=new URLSearchParams({...Object.fromEntries(Object.entries(valid).map(([key,value])=>[key,String(value)])),limit:"20",...(cursor?{cursor}:{})});
  const page=pageSchema.parse(await privateCaseRequest(token,`/v1/review-queue?${query}`));
  for(const item of page.items){
    if(item.tenant_id!==tenant)throw new Error("REVIEW_QUEUE_SCOPE_MISMATCH");
    const priority=priorityOf(item.priority_rule,item);
    const attention=await canonicalHash({work_sha256:item.work_sha256,missing_required:item.missing_required,stale_required:item.stale_required,overdue_tasks:item.overdue_tasks,decision_expired:item.decision_expired});
    if(priority.category!==item.priority||priority.tier!==item.priority_tier||attention!==item.attention_sha256)throw new Error("REVIEW_QUEUE_INTEGRITY");
  }
  // The server orders by tier, newest revision, then case ID; a page out of that order is not shown.
  for(const [index,item] of page.items.entries()){
    const next=page.items[index+1];
    if(next&&(item.priority_tier>next.priority_tier||item.priority_tier===next.priority_tier&&(Date.parse(item.updated_at)<Date.parse(next.updated_at)||item.updated_at===next.updated_at&&item.case_id>next.case_id)))throw new Error("REVIEW_QUEUE_ORDER_INVALID");
  }
  return page;
}
export async function acknowledgeQueueItem(token:string,tenant:string,actor:string,item:QueueItem,key:string) {
  if(item.tenant_id!==tenant)throw new Error("REVIEW_QUEUE_SCOPE_MISMATCH");
  const reason="Revisé los pendientes de esta versión; la decisión permanece sin cambios.";
  const value=acknowledgementSchema.parse(await privateCaseRequest(token,`/v1/review-queue/${id.parse(item.case_id)}/acknowledge`,{expected_revision:item.revision,work_sha256:item.work_sha256,attention_sha256:item.attention_sha256,reason},key));
  if(value.tenant_id!==tenant||value.case_id!==item.case_id||value.principal_id!==actor||value.revision!==item.revision||value.work_sha256!==item.work_sha256||value.attention_sha256!==item.attention_sha256)throw new Error("REVIEW_QUEUE_ACK_MISMATCH");
  return value;
}

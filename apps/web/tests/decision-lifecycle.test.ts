// Isolated client fixtures for decision accountability; no customer data or live requests.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { DecisionAlternatives } from "../src/components/WorkflowEditor";
import { HistoryDetail } from "../src/components/WorkHistory";
import { canonicalHash } from "../src/opportunities";
import { policyContentSchema } from "../src/policies";
import { decisionSchema, historyPageSchema, initialContent, validateWork, type WorkContent, type WorkHistoryItem } from "../src/workflows";

const alternative = { option: "Isolated alternate supplier", rationale: "Comparable delivery terms", rejected_reason: "No customer quotation" };
const decision = { disposition: "declined", rationale: "Isolated", conditions: "", expires_on: null };

it("accepts bounded structured alternatives and retained legacy text only", () => {
  expect(decisionSchema.parse({ ...decision, alternatives: [alternative] }).alternatives).toEqual([alternative]);
  expect(decisionSchema.parse({ ...decision, alternatives: "Retained earlier free text" }).alternatives).toBe("Retained earlier free text");
  expect(initialContent("actor").decision.alternatives).toEqual([]);
  for (const alternatives of [Array.from({ length: 11 }, (_, index) => ({ ...alternative, option: `Option ${index}` })), [{ ...alternative, rejected_reason: "" }], [{ ...alternative, score: 1 }]]) {
    expect(decisionSchema.safeParse({ ...decision, alternatives }).success).toBe(false);
  }
});

it("verifies a retained revision whose hash covers legacy free text", async () => {
  const content = initialContent("actor");
  content.decision = { disposition: "needs_information", rationale: "Isolated", alternatives: "Retained earlier free text", conditions: "", expires_on: null };
  const record = { case_id: "case-test", tenant_id: "tenant-test", kind: "market", revision: 2, title: "Isolated", content, evidence: [], updated_by: "actor", updated_at: "2026-09-01T00:00:00Z", decision_by: "actor", decision_at: "2026-09-01T00:00:00Z", previous_sha256: "a".repeat(64), reopened_reason: null };
  const work = await validateWork({ ...record, sha256: await canonicalHash(record) }, "tenant-test");
  expect(work.content.decision.alternatives).toBe("Retained earlier free text");
});

it("renders legacy text read-only and each structured option with its reasons", () => {
  const edit = () => {};
  const legacy = renderToStaticMarkup(createElement(DecisionAlternatives, { alternatives: "Retained earlier free text", edit }));
  expect(legacy).toContain("Retained earlier free text");
  expect(legacy).toContain("el texto queda en las revisiones anteriores");
  expect(legacy).not.toContain("<textarea");
  const structured = renderToStaticMarkup(createElement(DecisionAlternatives, { alternatives: [alternative] as WorkContent["decision"]["alternatives"], edit }));
  expect(structured).toContain("1 de 10");
  expect(structured).toContain("Por qué se descartó");
  expect(structured).toContain("No customer quotation");
});

const history = (item: Partial<WorkHistoryItem>) => ({ case_id: "case-test", kind: "relationship", title: "Isolated", revision: 3, owner: "next-owner", status: "pending", updated_at: "2026-09-01T00:00:00Z", updated_by: "actor", reopened_reason: null, owner_changes: [], ...item });

it("parses routing diffs strictly and shows who changed which owner", () => {
  const changes = [{ scope: "case", task_id: null, before: "first-owner", after: "next-owner" }, { scope: "task", task_id: "collect", before: "first-owner", after: "reviewer" }];
  const page = historyPageSchema.parse({ items: [history({ owner_changes: changes as WorkHistoryItem["owner_changes"] })], next_cursor: null });
  const html = renderToStaticMarkup(createElement(HistoryDetail, { item: page.items[0]! }));
  expect(html).toContain("Responsable del caso: first-owner → next-owner · cambio registrado por actor");
  expect(html).toContain("Responsable de la tarea collect: first-owner → reviewer");
  for (const invalid of [{ scope: "case", task_id: "collect", before: "a", after: "b" }, { scope: "task", task_id: "collect", before: "a", after: "a" }]) {
    expect(historyPageSchema.safeParse({ items: [history({ owner_changes: [invalid] as WorkHistoryItem["owner_changes"] })], next_cursor: null }).success).toBe(false);
  }
  expect(historyPageSchema.safeParse({ items: [{ ...history({}), owner_changes: undefined }], next_cursor: null }).success).toBe(false);
});

it("explains a system expiry in history without inventing routing changes", () => {
  const html = renderToStaticMarkup(createElement(HistoryDetail, { item: historyPageSchema.parse({ items: [history({ reopened_reason: "DECISION_EXPIRED", updated_by: "dagster-callback", status: "expired" })], next_cursor: null }).items[0]! }));
  expect(html).toContain("la vigencia de la decisión terminó y el sistema la registró como vencida");
  expect(html).not.toContain("Responsable");
  expect(renderToStaticMarkup(createElement(HistoryDetail, { item: history({}) as WorkHistoryItem }))).toBe("");
});

it("lets a policy select only a closed versioned priority rule", () => {
  const body = { name: "Isolated test policy", purpose: "Test only", jurisdiction: "Colombia", subject_type: "legal_entity", change_reason: "Isolated", independent_reviewer: true, review_role: "reviewer", checks: [{ check_id: "source-OFAC_SDN", source_id: "OFAC_SDN", label: "Test source", requirement: "required", collection: "existing_reader", freshness_hours: 24, rationale: "Test only" }] };
  expect(policyContentSchema.parse({ ...body, priority_rule: "candidate_findings_then_mandatory_gaps_then_routine/1" }).priority_rule).toBe("candidate_findings_then_mandatory_gaps_then_routine/1");
  expect(policyContentSchema.safeParse({ ...body, priority_rule: "risk_score_descending/1" }).success).toBe(false);
});

/** Investigations as another program orders them. Every answer is what the published contract says. */
import { createHash } from "node:crypto";
import { expect, test } from "@playwright/test";
import { fresh, integration, type Call } from "./integration.js";
import { CLEANING, idOf, openCase, person, unique } from "./research.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

type Step = { step_id: string; state: string; observation_count: number; attempts: number; generation: number; error_code: string | null };
type Run = { run_id: string; state: string; control_version: number; plan_version: number; steps: Step[]; observation_count: number };
type Plan = { version: number; sha256: string; plan: { steps: { step_id: string }[] } };
type Investigation = { investigation_id: string; latest_plan_version: number; plan: Plan; runs: { run_id: string }[] };
type Preview = { preview_sha256: string; executable: boolean; steps: { step_id: string }[]; unsupported: { item_id: string; disposition: string }[] };
type Found = { observation_id: string; step_id: string; kind: string; label: string; sha256: string };
type Listed<T> = { items: T[]; next_cursor: string | null };

const sorted = (_: string, value: unknown) =>
  value && typeof value === "object" && !Array.isArray(value) ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => (a < b ? -1 : 1))) : value;
/** The digest of an order, with which a program asks later whether it was done. */
const digest = (value: unknown) => createHash("sha256").update(JSON.stringify(value, sorted)).digest("hex");

const wanted = { question: CLEANING, year: 2025, department: "05", procurement_term: "aseo", procurement_stages: ["processes", "contracts"], excluded_steps: ["decision-procurement-methods-05", "decision-procurement-sectors-05"] };

/** An approved plan that nobody started. */
async function approved(call: Call, input: object = wanted): Promise<Investigation> {
  const { preview_sha256 } = await call<Preview>("investigations.preview", {}, { body: input });
  return call<Investigation>("investigations.create", {}, { body: { input, preview_sha256 } });
}

const start = (call: Call, made: Investigation, key = fresh()) =>
  call<Run>("investigations.start", { investigation_id: made.investigation_id }, { body: { plan_version: made.plan.version, plan_sha256: made.plan.sha256 }, key });

/** Does the steps one by one, as a program that takes turns, while Traza may do some of them. */
async function finish(call: Call, run: Run): Promise<Run> {
  let now = run;
  await expect(async () => {
    now = await call<Run>("investigations.execute", { run_id: run.run_id });
    expect(["queued", "running"]).not.toContain(now.state);
  }).toPass({ timeout: 60_000 });
  return now;
}

test("a program asks a question, approves the plan and reads what it answered", async ({ page }) => {
  const call = integration(page.request);
  expect(JSON.stringify(await call("investigations.capabilities"))).toContain("organization_screening");
  const seen = await call<Preview>("investigations.preview", {}, { body: wanted });
  expect(seen.steps.map((step) => step.step_id)).toEqual(["procurement-processes", "procurement-contracts"]);
  expect(seen.unsupported.map((item) => item.disposition)).toEqual(["excluded_by_user", "excluded_by_user"]);
  expect(await call<Preview>("investigations.preview", {}, { body: wanted })).toEqual(seen);

  const body = { input: wanted, preview_sha256: seen.preview_sha256 };
  await call("investigations.create", {}, { body: { ...body, preview_sha256: "0".repeat(64) }, status: 409 });
  const key = fresh();
  const made = await call<Investigation>("investigations.create", {}, { body, key });
  expect(await call<Investigation>("investigations.create", {}, { body, key })).toEqual(made);
  await call("investigations.create", {}, { body: { ...body, input: { ...wanted, year: 2024 } }, key, status: 409 });
  const id = { investigation_id: made.investigation_id };
  expect((await call<Listed<Investigation>>("investigations.list", { limit: 50 })).items.map((item) => item.investigation_id)).toContain(made.investigation_id);

  const order = { plan_version: 1, plan_sha256: made.plan.sha256 };
  const once = fresh();
  const started = await start(call, made, once);
  expect(await start(call, made, once)).toEqual(started);
  const receipt = { key: once, request_sha256: digest({ action: `start:${made.investigation_id}`, body: order }) };
  expect(await call<{ run: Run }>("investigations.operation", receipt)).toMatchObject({ action: "start", run: { run_id: started.run_id } });
  await call("investigations.operation", { ...receipt, request_sha256: "0".repeat(64) }, { status: 409 });
  // Two runs of the same question would ask the sources twice.
  await call("investigations.start", id, { body: order, status: 409 });

  const done = await finish(call, started);
  expect(done).toMatchObject({ state: "succeeded", steps: [{ state: "succeeded" }, { state: "succeeded" }] });
  const about = { run_id: done.run_id };
  expect(await call<Run>("investigations.run", about)).toEqual(done);
  const all: Found[] = [];
  let cursor = "";
  do {
    const part = await call<Listed<Found>>("investigations.observations", { ...about, limit: 3, ...(cursor ? { cursor } : {}) });
    all.push(...part.items);
    cursor = part.next_cursor ?? "";
  } while (cursor);
  expect(all).toHaveLength(done.observation_count);
  expect(new Set(all.map((item) => item.observation_id)).size).toBe(all.length);
  const contracts = await call<Listed<Found>>("investigations.observations", { ...about, step_id: "procurement-contracts" });
  expect(contracts.items.filter((item) => item.kind === "procurement_record")).toHaveLength(4);

  // Every sentence of the summary cites records that exist.
  const summary = await call<{ claims: { text: string; observation_ids: string[] }[] }>("investigations.summary", about);
  expect(summary.claims.length).toBeGreaterThan(1);
  const known = new Set(all.map((item) => item.observation_id));
  for (const claim of summary.claims) for (const cited of claim.observation_ids) expect(known.has(cited), claim.text).toBe(true);
});

test("a program changes a plan without losing the one before", async ({ page }) => {
  const call = integration(page.request);
  const made = await approved(call);
  const id = { investigation_id: made.investigation_id };
  const input = { ...wanted, year: 2024 };
  const { preview_sha256 } = await call<Preview>("investigations.preview", {}, { body: input });
  const order = { input, preview_sha256, expected_version: 1 };
  const changed = await call<Investigation>("investigations.revise", id, { body: order });
  expect(changed).toMatchObject({ latest_plan_version: 2, plan: { version: 2, previous_sha256: made.plan.sha256 } });
  await call("investigations.revise", id, { body: order, status: 409 });
  expect((await call<Investigation>("investigations.get", { ...id, version: 1 })).plan).toEqual(made.plan);
  expect((await call<Investigation>("investigations.get", id)).plan).toEqual(changed.plan);
  // Only the last plan that somebody approved can be started.
  await call("investigations.start", id, { body: { plan_version: 1, plan_sha256: made.plan.sha256 }, status: 409 });
  await call("investigations.get", { ...id, version: 9 }, { status: 404 });
  await call("investigations.get", { investigation_id: "investigation_que-no-existe" }, { status: 404 });
});

test("a program stops a run and asks again only for what was missing", async ({ page }) => {
  const call = integration(page.request);
  const made = await approved(call);
  const started = await start(call, made);
  const about = { run_id: started.run_id };
  await call("investigations.cancel", about, { body: { expected_control_version: started.control_version + 5 }, status: 409 });
  const stopped = await call<Run>("investigations.cancel", about, { body: { expected_control_version: started.control_version } });
  // Traza may have finished a step by then, and that one is not asked again.
  const kept = stopped.steps.filter((step) => step.state === "succeeded").map((step) => step.step_id);
  test.skip(kept.length === stopped.steps.length, "the invented data answered before the order arrived");
  expect(stopped.state).toBe("cancelled");
  expect(stopped.steps.filter((step) => step.state === "cancelled").length + kept.length).toBe(stopped.steps.length);
  expect((await call<Run>("investigations.execute", about)).state).toBe("cancelled");
  const again = await call<Run>("investigations.resume", about, { body: { expected_control_version: stopped.control_version } });
  expect(["queued", "running"]).toContain(again.state);
  const done = await finish(call, again);
  expect(done.state).toBe("succeeded");
  for (const step of done.steps) expect(step.generation, step.step_id).toBe(kept.includes(step.step_id) ? 1 : 2);
  await call("investigations.resume", about, { body: { expected_control_version: done.control_version }, status: 400 });
});

test("a program takes records to a case and learns which case has them", async ({ page, browser }) => {
  const call = integration(page.request);
  const done = await finish(call, await start(call, await approved(call)));
  const about = { run_id: done.run_id };
  const { items } = await call<Listed<Found>>("investigations.observations", { ...about, step_id: "procurement-contracts" });
  const records = items.filter((item) => item.kind === "procurement_record").map((item) => item.observation_id);
  const case_id = idOf(await openCase(page.request, { title: unique("Aseo") }));
  const body = { case_id, expected_case_revision: 1, observation_ids: records.slice(0, 2) };
  await call("investigations.attach", about, { body: { ...body, observation_ids: [records[0], records[0]] }, status: 422 });
  await call("investigations.attach", about, { body: { ...body, observation_ids: [`obs-${"0".repeat(40)}`] }, status: 404 });
  const key = fresh();
  const receipt = await call<{ case_revision: number; attached: { observation_id: string }[] }>("investigations.attach", about, { body, key });
  expect(receipt.attached.map((item) => item.observation_id)).toEqual(body.observation_ids);
  expect(await call("investigations.attach", about, { body, key })).toEqual(receipt);
  await call("investigations.attach", about, { body, status: 409 });
  await call("investigations.attach", about, { body: { ...body, expected_case_revision: receipt.case_revision }, status: 400 });
  const kept = await call<{ items: { case_id: string; observation_id: string }[] }>("investigations.attachments", about);
  expect(kept.items.map((item) => [item.case_id, item.observation_id]).sort()).toEqual(records.slice(0, 2).map((id) => [case_id, id]).sort());

  // Somebody of another company does not know that any of this exists.
  const stranger = await person(browser, "usr_lucia");
  if (stranger) {
    const other = integration(stranger.request);
    await other("investigations.run", about, { status: 404 });
    await other("investigations.observations", about, { status: 404 });
    await other("investigations.attachments", about, { status: 404 });
  }
});

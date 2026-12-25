/** The work that repeats, as an integration orders it. Every answer is what the published contract says. */
import { createHash } from "node:crypto";
import { expect, test } from "@playwright/test";
import { listen } from "../support/server.js";
import { finished, idOf, line, listed, openCase, press, title, unique } from "./work.js";
import { fresh, integration } from "./integration.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

type Portfolio = { portfolio_id: string; version: number; title: string; members: { case_id: string }[] };
type Batch = { batch_id: string; state: string; version: number; items: { row_id: string; state: string; result_revision: number | null; error_code: string | null }[] };
type Watch = { watch_id: string; version: number; activity: string; last_success: string | null; title: string };
type Change = { change_id: string; version: number; state: string; owner: string };
type Listed<T> = { items: T[]; next_cursor: string | null };

const NONE = "sin-politica";
/** The digest of an order, with which a program asks later whether it was done. */
const digest = (value: unknown) => createHash("sha256").update(JSON.stringify(value, sorted)).digest("hex");
const sorted = (_: string, value: unknown) =>
  value && typeof value === "object" && !Array.isArray(value) ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => (a < b ? -1 : 1))) : value;

test("a program keeps a portfolio and cannot save over what somebody else changed", async ({ page }) => {
  const call = integration(page.request);
  const one = idOf(await openCase(page.request, { title: unique("Papelería") }));
  const member = { case_id: one, owner: "usr_local", relationship: "Proveedor", tags: ["críticos"], next_review: "2027-03-01T15:00:00Z" };
  const content = { title: unique("Portafolio de un programa"), owner: "usr_local", members: [member] };
  const key = fresh();
  const made = await call<Portfolio>("portfolios.create", {}, { body: content, key });
  expect(await call<Portfolio>("portfolios.create", {}, { body: content, key })).toEqual(made);
  await call("portfolios.create", {}, { body: { ...content, title: "Otro" }, key, status: 409 });
  expect(await call<Portfolio>("repeated_work.operation", { operation_key: key, request_sha256: digest({ action: "portfolio.create", body: content }) })).toEqual(made);
  await call("repeated_work.operation", { operation_key: key, request_sha256: "0".repeat(64) }, { status: 409 });

  expect(await call<Portfolio>("portfolios.get", { portfolio_id: made.portfolio_id })).toEqual(made);
  const all = await call<Portfolio[] | Listed<Portfolio>>("portfolios.list");
  expect(JSON.stringify(all)).toContain(made.portfolio_id);
  const covered = await call("portfolios.watches", { portfolio_id: made.portfolio_id });
  expect(JSON.stringify(covered)).toContain(one);
  const order = { expected_version: made.version, content: { ...content, members: [] } };
  const changed = await call<Portfolio>("portfolios.update", { portfolio_id: made.portfolio_id }, { body: order });
  expect(changed).toMatchObject({ version: made.version + 1, members: [] });
  await call("portfolios.update", { portfolio_id: made.portfolio_id }, { body: order, status: 409 });
  await call("portfolios.get", { portfolio_id: "portfolio_que_no_existe" }, { status: 404 });
});

test("a program reviews a file of cases in turns and takes the results", async ({ page }) => {
  const call = integration(page.request);
  const cases = [];
  for (const name of ["Papeles del Llano", "Tostadores de Ejemplo"]) cases.push(idOf(await openCase(page.request, { title: unique("Revisión de"), name })));
  const file = { csv_text: `caso;nota\n${cases[0]};una\n${cases[1]};dos\n${cases[0]};otra vez\n`, delimiter: ";", has_header: true };
  const read = await call<{ mapping_confirmed: boolean; rows: { duplicate_of: string | null }[] }>("batches.import_preview", {}, { body: { ...file, case_id_column: 0 } });
  expect(read.rows.map((row) => Boolean(row.duplicate_of))).toEqual([false, false, true]);

  const input = { title: unique("Lote de un programa"), policy_version: NONE, rows: cases.map((case_id, at) => ({ row_id: `fila-${at + 1}`, case_id })) };
  const seen = await call<{ preview_sha256: string; executable_items: number }>("batches.preview", {}, { body: input });
  expect(seen.executable_items).toBe(2);
  await call("batches.create", {}, { body: { input, preview_sha256: "0".repeat(64) }, status: 409 });
  const made = await call<Batch>("batches.create", {}, { body: { input, preview_sha256: seen.preview_sha256 } });
  expect(made.state).toBe("queued");
  const id = { batch_id: made.batch_id };

  // One row at a time, as a program that takes turns does.
  const first = await call<Batch>("batches.execute", id, { body: { expected_version: made.version, max_items: 1 } });
  expect(first.items.map((item) => item.state)).toEqual(["succeeded", "pending"]);
  const stopped = await call<Batch>("batches.cancel", id, { body: { expected_version: first.version } });
  expect(stopped.state).toBe("cancelled");
  const again = await call<Batch>("batches.resume", id, { body: { expected_version: stopped.version } });
  expect(again.items[1]!.state).toBe("pending");
  const over = await call<Batch>("batches.execute", id, { body: { max_items: 10 } });
  expect(over).toMatchObject({ state: "completed" });
  expect(await call<Batch>("batches.get", id)).toEqual(over);
  expect(JSON.stringify(await call("batches.list", { limit: 50 }))).toContain(made.batch_id);
  const table = await call<string>("batches.export", { ...id, version: over.version, format: "csv" });
  expect(table).toContain(cases[1]);
  expect(JSON.stringify(await call("batches.export", { ...id, version: over.version, format: "json" }))).toContain(cases[0]);
  await call("batches.export", { ...id, version: over.version + 5, format: "json" }, { status: 409 });
});

test("a review that a program left waiting can be finished by a person", async ({ page }) => {
  const call = integration(page.request);
  const rows = [{ row_id: "1", case_id: idOf(await openCase(page.request, { title: unique("Café de la sede"), name: "Tostadores de Ejemplo" })) }];
  const input = { title: unique("Lote en espera"), policy_version: NONE, rows };
  const seen = await call<{ preview_sha256: string }>("batches.preview", {}, { body: input });
  const made = await call<Batch>("batches.create", {}, { body: { input, preview_sha256: seen.preview_sha256 } });
  const waiting = await call<{ items: { resource_id: string }[] }>("workspace.unfinished", { kind: "batch", limit: 50 });
  expect(waiting.items.map((item) => item.resource_id)).toContain(made.batch_id);
  await page.goto(`/work/lotes/${made.batch_id}`);
  await expect(title(page)).toHaveText(input.title);
  await press(page, "Seguir con las que faltan");
  await finished(page);
  await expect(line(page, "Tostadores de Ejemplo SAS")).toContainText(/Sin coincidencias en \d+ listas/);
});

test("a program watches a company, learns what changed and tells what was decided", async ({ page }) => {
  const call = integration(page.request);
  const { path, enter } = await listed(page);
  const work = await call<{ content: { scope: { policy_version: string } } }>("workflows.get", { case_id: idOf(path) });
  const content = { title: "Papeles del Llano SAS", case_id: idOf(path), owner: "usr_local", policy_version: work.content.scope.policy_version, interval_hours: 24, freshness_hours: 48, enabled: true };
  await call("watches.create", {}, { body: { ...content, policy_version: "otra-politica" }, status: 400 });
  const made = await call<Watch>("watches.create", {}, { body: content });
  const id = { watch_id: made.watch_id };
  await call<Watch>("watches.execute", id);
  await expect.poll(async () => (await call<Watch>("watches.get", id)).last_success, { timeout: 40_000 }).toBeTruthy();
  const read = await call<Watch>("watches.get", id);
  expect(read.activity).toBe("current");
  expect(JSON.stringify(await call("watches.list", { limit: 50 }))).toContain(made.watch_id);
  expect(JSON.stringify(await call("watches.list", { due_only: true }))).not.toContain(made.watch_id);
  await call("repeat.watch_occurrence", { ...id, dispatch_id: "dispatch_que_no_existe" }, { status: 404 });

  await enter();
  await page.goto(`/work/seguimientos/${made.watch_id}`);
  await press(page, "Leer ahora");
  const found = async () => (await call<Listed<Change>>("changes.list", { case_id: content.case_id, state: "open" })).items;
  await expect.poll(async () => (await found()).length, { timeout: 40_000 }).toBe(1);
  const change = (await found())[0]!;
  const about = { change_id: change.change_id };
  expect(await call<Change>("changes.get", about)).toEqual(change);
  const closed = await call<Change>("changes.update", about, { body: { expected_version: change.version, state: "acknowledged", owner: "usr_local", receipt: "Lo miramos desde el programa de compras." } });
  expect(closed.state).toBe("acknowledged");
  await call("changes.update", about, { body: { expected_version: change.version, state: "open", owner: "usr_local", receipt: "Tarde." }, status: 409 });
  const history = await call<Listed<{ version: number }>>("changes.history", about);
  expect(history.items).toHaveLength(2);
  await call("changes.revision", { ...about, version: change.version });

  const latest = await call<Watch>("watches.get", id);
  const paused = await call<Watch>("watches.update", id, { body: { expected_version: latest.version, content: { ...content, enabled: false } } });
  expect(paused.activity).toBe("paused");
});

test("a program subscribes to a case and follows each message to its end", async ({ page }) => {
  const call = integration(page.request);
  const got: string[] = [];
  let answers = 400;
  const program = await listen((asked, response) => {
    got.push(asked.body);
    response.writeHead(answers).end();
  });
  // An address of the workspace is added by a person.
  await page.goto("/integrations/avisos/nuevo");
  await page.getByLabel("Para qué programa es").fill(unique("Programa"));
  await page.getByLabel("Dirección", { exact: true }).fill(`${program.origin}/api`);
  await press(page, "Crear el aviso");
  await expect(title(page)).toHaveText(/^Aviso para/);
  const { endpoints } = await call<{ endpoints: { key: string; host: string }[] }>("webhooks.configuration");
  const endpoint = endpoints.find((item) => item.host === new URL(program.origin).host)!;

  const path = await openCase(page.request, { title: unique("Caso suscrito") });
  const body = { title: "Compras", case_id: idOf(path), endpoint_key: endpoint.key, acknowledged: true, event_type: "case.revision.changed" };
  await call("webhooks.create", {}, { body: { ...body, acknowledged: false }, status: 422 });
  const key = fresh();
  const made = await call<{ signing_secret: string; subscription: { subscription_id: string } }>("webhooks.create", {}, { body, key });
  expect(made.signing_secret).toMatch(/^whsec_/);
  const identity = made.subscription.subscription_id;
  expect(JSON.stringify(await call("webhooks.operation", { key }))).toContain(identity);
  expect(JSON.stringify(await call("webhooks.list", { limit: 50 }))).toContain(identity);
  expect(JSON.stringify(await call("webhooks.get", { identity }))).not.toContain(made.signing_secret);

  type Delivery = { delivery_id: string; subscription_id: string; state: string; redrives: number };
  const mine = async () => (await call<Delivery[]>("webhooks.deliveries", { limit: 100 })).find((item) => item.subscription_id === identity);
  await page.goto(`${path}/decision`);
  await page.getByRole("radio", { name: "Falta información", exact: true }).check();
  await page.getByRole("textbox", { name: "Por qué (opcional)" }).fill("Falta el certificado.");
  await press(page, "Guardar decisión");
  await expect.poll(async () => (await mine())?.state, { timeout: 45_000 }).toBe("dead");
  const message = { identity: (await mine())!.delivery_id };
  expect(await call<unknown[]>("webhooks.attempts", message)).toHaveLength(1);
  answers = 204;
  await call("webhooks.redrive", message, { body: { reason: "Corto" }, status: 422 });
  expect((await call<Delivery>("webhooks.redrive", message, { body: { reason: "El programa ya acepta los avisos." } })).redrives).toBe(1);
  await expect.poll(async () => (await call<Delivery>("webhooks.delivery", message)).state, { timeout: 45_000 }).toBe("delivered");
  await call("webhooks.change_deliveries", { identity: "change_que_no_existe" }, { status: 404 });
  const ended = await call<{ revoked_at: string | null }>("webhooks.revoke", { identity }, { body: { reason: "Cambiamos de programa." } });
  expect(ended.revoked_at).toBeTruthy();
  expect(got.length).toBeGreaterThan(1);
  await program.close();
});

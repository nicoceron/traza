/** The report of a case: its four files, what stays the same when the case moves on, and copies with parts covered. */
import { createHash } from "node:crypto";
import { writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
import { expect, test, type Page } from "@playwright/test";
import { Pdf } from "../support/pdf.js";
import { ask, day, decide, files, idOf, issue, openCase, pathOf, person, press, reported, said, section, send, title, unique, word, type State } from "./reports.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

const main = (page: Page) => page.locator("main");
const sha256 = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");
const listed = (page: Page, name: string) => section(page, "Informes emitidos").getByRole("listitem").filter({ hasText: name });

test("a report is four files that say what the case says, and they open without Traza", async ({ page, browser }, info) => {
  const written = {
    title: unique("Papelería para 2027"),
    question: "¿Podemos comprarle a esta empresa la papelería de la sede principal?",
    relationship: "Proveedor de papelería",
    activity: "Suministro mensual de resmas y tóner",
    note: "La gerente mantiene los precios hasta marzo.",
    task: "Pedir dos referencias de clientes",
  };
  const reason = "Faltan el certificado de la cámara de comercio y dos referencias.";
  const path = await openCase(page.request, written);
  const reports = `/v1/workflows/${idOf(path)}/reports`;

  // Without a decision there is nothing to report yet.
  await page.goto(`${path}/informes`);
  await expect(page.getByRole("button", { name: "Emitir informe" })).toHaveCount(0);
  await send(page.request, reports, { expected_revision: 1 }, 400);
  await section(page, "Falta la decisión").getByRole("link", { name: "Registrar la decisión" }).click();
  await expect(page).toHaveURL(/\/decision$/);
  await decide(page, path, "Falta información", reason);
  await page.goto(`${path}/informes`);
  await expect(page.getByText("Es una vista previa de la versión 2 del caso. Todavía no es un informe.")).toBeVisible();
  const report = await issue(page, path);
  await expect(title(page)).toHaveText(written.title);

  const all = await files(page, report);
  expect(all.pdf.name).toMatch(/^informe-papeleria-para-2027-.*-v2\.pdf$/);
  const { state } = await ask<{ state: State }>(page.request, `${reports}/${idOf(report)}`);
  expect(state.status).toBe("ready_for_review");
  expect(state.result!.artifacts.map(({ kind }) => kind).sort()).toEqual(["evidence_json", "html", "input_json", "pdf"]);
  for (const { kind, object } of state.result!.artifacts) {
    expect(sha256(all[kind].bytes), kind).toBe(object.sha256.hex_digest);
    expect(all[kind].bytes.length, kind).toBe(object.size_bytes);
  }

  const texts = [...Object.values(written), reason, "Papeles del Llano", "Falta información"];
  const pdf = new Pdf(all.pdf.bytes);
  for (const text of texts) expect(pdf.shows(text), `the PDF says ${text}`).toBe(true);
  expect(pdf.text, "no letter is missing").not.toContain("\ufffd");
  expect(JSON.stringify(JSON.parse(all.input_json.bytes.toString()))).toContain(reason);
  expect(JSON.stringify(JSON.parse(all.evidence_json.bytes.toString()))).toContain(state.report_id);

  // The web page is one file. Whoever receives it needs no account and no connection.
  const place = info.outputPath(all.html.name);
  await writeFile(place, all.html.bytes);
  const alone = await (await browser.newContext({ offline: true, javaScriptEnabled: false })).newPage();
  const asked: string[] = [];
  alone.on("request", (request) => asked.push(request.url()));
  await alone.goto(pathToFileURL(place).href);
  await expect(title(alone)).toHaveText(written.title);
  for (const text of texts) await expect(alone.getByText(text).first()).toBeVisible();
  expect(asked.filter((address) => !address.startsWith("data:"))).toHaveLength(1);
});

test("an issued report stays as it was while the case moves on, and says what changed", async ({ page }) => {
  const [first, second] = ["Falta el certificado de la cámara de comercio.", "El certificado llegó vencido y no lo renovaron."];
  const { path, report } = await reported(page, { title: unique("Caso que cambia") }, first);
  await page.goto(`${path}/informes`);
  await expect(page.getByRole("heading", { name: "El informe está al día" })).toBeVisible();
  await expect(listed(page, "Informe, versión 2")).toContainText("De la versión actual");
  const before = await files(page, report);

  await decide(page, path, "Rechazada", second);
  await page.goto(report);
  await expect(main(page)).toContainText("El caso cambió después de este informe");
  await expect(main(page)).toContainText("Este habla de la versión 2 y no cambia. El caso va en la versión 3.");
  await expect(main(page)).toContainText("Hay cambios en decisión.");
  await expect(page.locator("article")).toContainText(first);
  await expect(page.locator("article")).not.toContainText(second);
  await page.getByRole("link", { name: "Ver qué cambió" }).click();
  await expect(title(page)).toHaveText("Qué cambió");
  await expect(main(page)).toContainText("Del informe de la versión 2 al caso como está hoy, en la versión 3.");
  const row = section(page, "Decisión").getByRole("row").filter({ hasText: first });
  await expect(row.getByRole("cell").last()).toHaveText(second);

  await page.goto(`${path}/informes`);
  await expect(listed(page, "Informe, versión 2")).toContainText("El caso cambió después");
  const next = await issue(page, path);
  expect(next).not.toBe(report);
  await expect(page.locator("article")).toContainText(second);
  await page.goto(`${path}/informes`);
  await expect(listed(page, "Informe, versión")).toHaveCount(2);
  await page.getByRole("link", { name: "Comparar informes" }).click();
  // It opens on the last report that says something else. Any other pair can be chosen.
  const today = "Del informe de la versión 2 al caso como está hoy, en la versión 3.";
  await expect(main(page)).toContainText(today);
  await page.getByLabel("Después").selectOption(idOf(next));
  await press(page, "Comparar");
  await expect(main(page)).toContainText("Del informe de la versión 2 al de la versión 3.");
  await expect(row.getByRole("cell").last()).toHaveText(second);
  await page.getByLabel("Después").selectOption({ label: "El caso como está hoy" });
  await press(page, "Comparar");
  await expect(main(page)).toContainText(today);
  await page.getByLabel("Antes").selectOption(idOf(next));
  await press(page, "Comparar");
  await expect(page.getByRole("heading", { name: "Dicen lo mismo" })).toBeVisible();

  const after = await files(page, report);
  for (const kind of ["input_json", "evidence_json", "html", "pdf"] as const) {
    expect(after[kind].bytes.equals(before[kind].bytes), `${kind} is the one that was issued`).toBe(true);
  }
});

test("what a copy covers is in none of its files, and the original keeps it", async ({ page }) => {
  const hidden = { relationship: word("Relacion"), activity: word("Actividad"), note: word("Nota"), task: word("Tarea") };
  const open = { title: unique("Informe para alguien de afuera"), question: "¿Le compramos la papelería a esta empresa?" };
  const reason = "Faltan dos referencias de clientes.";
  const { path, report } = await reported(page, { ...open, ...hidden }, reason);
  const original = await files(page, report);
  const words = [...Object.values(hidden), open.title];

  await page.getByRole("link", { name: "Cubrir partes" }).click();
  // What the team wrote for itself starts covered.
  for (const name of [/^Notas del caso/, /^Tareas/, /^Responsable del caso/]) await expect(page.getByRole("checkbox", { name })).not.toBeChecked();
  await page.getByRole("checkbox", { name: /^Relación con la empresa/ }).uncheck();
  await page.getByRole("checkbox", { name: /^Actividad/ }).uncheck();
  await press(page, "Ver cómo queda");
  await expect(main(page)).toContainText("Así queda la copia. Léela completa antes de crearla.");
  const covered = page.locator(".note", { hasText: "Esto no sale en la copia" });
  await expect(covered.getByRole("listitem")).toHaveText(["Notas del caso", "Responsable del caso", "Actividad", "Relación con la empresa", "Tareas"]);
  for (const text of words) await expect(page.locator("article")).not.toContainText(text);
  expect(page.url(), "the address says which parts, never what they say").not.toContain(hidden.note);
  await page.getByRole("button", { name: "Crear copia" }).first().click();
  await said(page, "Copia creada");
  const copy = pathOf(page);
  await expect(main(page)).toContainText("Copia para alguien de afuera");
  await expect(page.locator("article")).toContainText("A esta copia se le cubrieron 5 partes del informe original.");
  await expect(page.getByRole("link", { name: "Cubrir partes" })).toHaveCount(0);

  const made = await files(page, copy);
  expect(made.pdf.name).toMatch(/^extracto-de-informe-v2/);
  const pdfs = { original: new Pdf(original.pdf.bytes), copy: new Pdf(made.pdf.bytes) };
  for (const text of words) {
    expect(pdfs.original.holds(text), `the original has ${text}`).toBe(true);
    expect(pdfs.copy.holds(text), `the copy has ${text}`).toBe(false);
    for (const kind of ["html", "input_json", "evidence_json"] as const) expect(made[kind].bytes.toString(), kind).not.toContain(text);
  }
  for (const text of [open.question, reason]) expect(pdfs.copy.shows(text), text).toBe(true);

  // Nobody makes a copy of a copy, which would count its covered parts wrong.
  const { state } = await ask<{ state: State }>(page.request, `/v1/workflows/${idOf(path)}/reports/${idOf(copy)}`);
  const input = state.result!.artifacts.find(({ kind }) => kind === "input_json")!;
  const again = { parent_version: state.version, parent_input_sha256: input.object.sha256.hex_digest, field_ids: ["decision"] };
  await send(page.request, `/v1/workflows/${idOf(path)}/reports/${idOf(copy)}/redaction-preview`, again, 400);
  await page.goto(report);
  await expect(page.getByText("Ver la copia con partes cubiertas")).toBeVisible();
  const same = await files(page, report);
  expect(same.pdf.bytes.equals(original.pdf.bytes)).toBe(true);
});

test("a request that nobody finishes ends by itself, with its files or with a reason", async ({ page }) => {
  test.setTimeout(360_000);
  const path = await openCase(page.request, { title: unique("Informe pedido por un programa") });
  await decide(page, path, "Falta información", "Faltan dos referencias.");
  const asked = await send<State>(page.request, `/v1/workflows/${idOf(path)}/reports`, { expected_revision: 2 }, 202);
  const unknown = await send<State>(page.request, "/v1/reports", { template_code: "resumen_trimestral", template_version: 1 }, 202);
  // Being accepted is not being ready.
  expect([asked.status, asked.result, unknown.status, unknown.result]).toEqual(["pending", null, "pending", null]);
  const early = await page.request.get(`/v1/reports/${asked.report_id}/artifacts/pdf`);
  expect(early.status()).toBe(409);
  await page.goto(`${path}/informes/${asked.report_id}`);
  await expect(main(page)).toContainText("Se está preparando.");
  await expect(page.getByRole("link", { name: "Descargar PDF" })).toHaveCount(0);

  const until = { timeout: 300_000, intervals: [5_000] };
  await expect(page.getByRole("link", { name: "Descargar PDF" }), "the page shows it without being reloaded").toBeVisible(until);
  await expect.poll(async () => (await ask<State>(page.request, `/v1/reports/${unknown.report_id}`)).status, until).toBe("failed");
  const failed = await ask<State>(page.request, `/v1/reports/${unknown.report_id}`);
  expect([failed.safe_error_code, failed.result]).toEqual(["REPORT_TEMPLATE_NOT_FOUND", null]);
});

test("a market has its report without being about any company", async ({ page }) => {
  const written = { title: unique("Papelería en los municipios"), question: "¿Vale la pena vender papelería a los municipios?" };
  const { case_id } = await send<{ case_id: string }>(
    page.request,
    "/v1/workflows",
    { kind: "market", title: written.title, content: { owner: "usr_local", scope: { question: written.question, activity: "Papelería", geography: "Colombia", as_of: day(0) } } },
    201,
  );
  const path = `/cases/${case_id}`;
  const reason = "Los municipios compran poco y pagan tarde.";
  await decide(page, path, "Rechazada", reason);
  const { pdf } = await files(page, await issue(page, path));
  const text = new Pdf(pdf.bytes);
  for (const said of [...Object.values(written), reason]) expect(text.shows(said), said).toBe(true);
});

test("reading a report, issuing it and sharing it are for different people", async ({ page, browser }) => {
  const { path, report } = await reported(page, { title: unique("Informe con permisos") });
  await decide(page, path, "Rechazada", "No enviaron las referencias.");
  const reader = await person(browser, "usr_vera");
  test.skip(!reader, "this server has nobody with another role");
  await reader!.goto(`${path}/informes`);
  await expect(main(reader!)).toContainText("Tu rol no puede emitir informes");
  await expect(reader!.getByRole("button", { name: "Emitir informe" })).toHaveCount(0);
  await reader!.goto(report);
  await expect(reader!.getByRole("link", { name: "Descargar PDF" })).toBeVisible();
  for (const name of ["Cubrir partes", "Compartir"]) await expect(reader!.getByRole("link", { name })).toHaveCount(0);
  for (const part of ["cubrir", "compartir"]) expect((await reader!.request.get(`${report}/${part}`)).status(), part).toBe(403);
  await send(reader!.request, `/v1/workflows/${idOf(path)}/reports`, { expected_revision: 3 }, 403);

  const analyst = (await person(browser, "usr_ana"))!;
  await issue(analyst, path);
  await expect(analyst.getByRole("link", { name: "Cubrir partes" })).toBeVisible();
  await expect(analyst.getByRole("link", { name: "Compartir" })).toHaveCount(0);
  const reviewer = (await person(browser, "usr_ramiro"))!;
  await reviewer.goto(report);
  await expect(reviewer.getByRole("link", { name: "Compartir" })).toBeVisible();
  await expect(reviewer.getByRole("link", { name: "Cubrir partes" })).toHaveCount(0);
});

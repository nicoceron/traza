/** What the specs of private lists and reports share: people, cases, files and the steps a person repeats. */
import { readFile } from "node:fs/promises";
import { expect, type APIRequestContext, type Browser, type Locator, type Page } from "@playwright/test";
import type { Cell } from "../support/xlsx.js";

/** People who share the computer. Only the first two exist in every installation. */
export const PEOPLE = {
  usr_marta: "Marta Ríos",
  usr_ana: "Ana Cárdenas",
  usr_ramiro: "Ramiro Soto",
  usr_vera: "Vera Quintana",
} as const;

/** Opens Traza as someone, in their own browser. `null` when that person is not in this server. */
export async function person(browser: Browser, id: keyof typeof PEOPLE): Promise<Page | null> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto("/cases");
  await context.addCookies([{ name: "traza-persona", value: id, url: page.url() }]);
  await page.goto("/cases");
  const name = await page.locator("header details.menu strong").first().textContent();
  return name === PEOPLE[id] ? page : null;
}

/** The second person, who is always there. */
export async function marta(browser: Browser): Promise<Page> {
  const page = await person(browser, "usr_marta");
  if (!page) throw new Error("Marta Ríos is part of every local installation");
  return page;
}

let used = 0;
/** A name nobody else writes, so a spec finds its own records among everyone's. */
export function unique(title: string): string {
  used += 1;
  return `${title} ${Date.now().toString(36)}${process.pid.toString(36)}${used}`;
}

/** A calendar day in Bogotá, some days from now, as a date field takes it. */
export function day(fromNow: number): string {
  return new Date(Date.now() + fromNow * 86_400_000).toLocaleDateString("en-CA", { timeZone: "America/Bogota" });
}

export async function press(root: Page | Locator, name: string) {
  await root.getByRole("button", { name, exact: true }).click();
}

/** Reads the message that confirms what was just done and closes it, so it is not taken for the next one. */
export async function said(page: Page, text: string) {
  const message = page.getByRole("status").filter({ hasText: text }).first();
  await expect(message).toBeVisible();
  await message.getByRole("button", { name: "Cerrar" }).click();
}

/** Opens a folded part of the page and returns it. */
export async function unfold(root: Page | Locator, title: string | RegExp): Promise<Locator> {
  const page = "page" in root ? root.page() : root;
  const part = root.locator("details.more", { has: page.locator("> summary", { hasText: title }) }).last();
  await part.waitFor();
  if (!(await part.evaluate((element) => (element as HTMLDetailsElement).open))) await part.locator("> summary").click();
  return part;
}

/** The part of the page under a heading. */
export function section(page: Page, heading: string): Locator {
  return page.locator("section", { has: page.getByRole("heading", { name: heading, exact: true }) }).last();
}

export const title = (page: Page) => page.getByRole("heading", { level: 1 });
export const pathOf = (page: Page) => new URL(page.url()).pathname;
/** The last part of an address, which says what the page is about. */
export const idOf = (path: string) => path.split("/").at(-1)!;

/** Presses something that downloads a file and returns it. */
export async function download(page: Page, button: Locator): Promise<{ name: string; bytes: Buffer }> {
  const [file] = await Promise.all([page.waitForEvent("download"), button.click()]);
  return { name: file.suggestedFilename(), bytes: await readFile(await file.path()) };
}

/** Sends a command as an integration does, and returns the answer. */
export async function send<T>(request: APIRequestContext, address: string, data: object, status = 200): Promise<T> {
  const reply = await request.post(address, { headers: { "Idempotency-Key": unique("spec").replace(" ", "-") }, data });
  expect(reply.status(), `${address}: ${await reply.text()}`).toBe(status);
  return (await reply.json()) as T;
}

export async function ask<T>(request: APIRequestContext, address: string): Promise<T> {
  const reply = await request.get(address);
  expect(reply.status(), `${address}: ${await reply.text()}`).toBe(200);
  return (await reply.json()) as T;
}

type Written = { title: string; name?: string; question?: string; relationship?: string; activity?: string; note?: string; task?: string };

/** Opens a case about one company, with what the spec needs to read later. Returns its address. */
export async function openCase(request: APIRequestContext, written: Written): Promise<string> {
  const query = encodeURIComponent(written.name ?? "Papeles del Llano");
  const { candidates } = await ask<{ candidates: { candidate_id: string }[] }>(request, `/v1/organizations/discover?query=${query}&limit=5`);
  const { case_id } = await send<{ case_id: string }>(
    request,
    "/v1/workflows",
    {
      kind: "relationship",
      title: written.title,
      candidate_ids: [candidates[0]!.candidate_id],
      content: {
        owner: "usr_local",
        scope: {
          question: written.question ?? "¿Podemos comprarle papelería a esta empresa?",
          relationship: written.relationship ?? "Proveedor",
          activity: written.activity ?? "Suministro de papelería",
          geography: "Colombia",
          as_of: day(0),
        },
        note: written.note ?? "",
        tasks: written.task ? [{ task_id: "tarea-1", title: written.task, owner: "usr_local", due_date: day(20) }] : [],
      },
    },
    201,
  );
  return `/cases/${case_id}`;
}

/** Records a decision that one person can take alone. */
export async function decide(page: Page, path: string, decision: "Falta información" | "Rechazada", reason: string) {
  await page.goto(`${path}/decision`);
  const again = page.locator("details.more", { has: page.locator("> summary", { hasText: "Cambiar la decisión" }) });
  if (await again.count()) await unfold(page, "Cambiar la decisión");
  await page.getByRole("radio", { name: decision, exact: true }).check();
  await page.getByRole("textbox", { name: "Por qué (opcional)" }).fill(reason);
  await press(page, "Guardar decisión");
  await said(page, "Decisión guardada");
}

/** Issues the report of what the case says now and returns its address. */
export async function issue(page: Page, path: string): Promise<string> {
  await page.goto(`${path}/informes`);
  await press(page, "Emitir informe");
  await said(page, "Informe emitido");
  return pathOf(page);
}

/** A decided case with its report, for specs that begin where this ends. */
export async function reported(page: Page, written: Written, reason = "Falta el certificado de la cámara de comercio."): Promise<{ path: string; report: string }> {
  const path = await openCase(page.request, written);
  await decide(page, path, "Falta información", reason);
  return { path, report: await issue(page, path) };
}

export type Purpose = "Revisión de contrapartes" | "Exclusión de proveedores" | "Conflictos de interés declarados";

/** Creates a private list as a person does and returns its address. */
export async function createList(page: Page, name: string, purpose: Purpose = "Exclusión de proveedores"): Promise<string> {
  await page.goto("/lists/nueva");
  await page.getByLabel("Nombre").fill(name);
  await page.getByRole("radio", { name: purpose }).check();
  await page.getByLabel("Por qué puedes tener estos datos").fill("Contratos firmados con cada empresa.");
  await page.getByLabel("Hasta cuándo se conserva").fill(day(400));
  await press(page, "Crear la lista");
  await said(page, "Lista creada");
  return pathOf(page);
}

/** Chooses a file for a list and opens its review. */
export async function choose(page: Page, list: string, name: string, bytes: Buffer, sheet = "") {
  await page.goto(`${list}/importar`);
  await page.getByLabel("Archivo de Excel o CSV").setInputFiles({ name, mimeType: "application/octet-stream", buffer: bytes });
  await page.getByLabel("Hoja").fill(sheet);
  await press(page, "Revisar el archivo");
  await expect(title(page)).toHaveText("Revisa antes de importar");
}

/** Brings rows into a list without looking at them, for specs about something else. */
export async function bring(page: Page, list: string, rows: Cell[][]) {
  const text = rows.map((row) => row.map((cell) => `"${String(cell ?? "").replaceAll('"', '""')}"`).join(";")).join("\r\n");
  await choose(page, list, "lista.csv", Buffer.from(text));
  await page.getByRole("button", { name: /^Importar / }).click();
  await said(page, "Archivo importado");
}

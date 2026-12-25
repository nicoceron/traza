/** What the specs of private lists and reports share: people, cases, files and the steps a person repeats. */
import { readFile } from "node:fs/promises";
import { expect, type APIRequestContext, type Browser, type BrowserContextOptions, type Locator, type Page } from "@playwright/test";
import type { Cell } from "../support/xlsx.js";

/** People who share the computer. Only Marta exists in every installation, and Lucía works in another company. */
export const PEOPLE = {
  usr_marta: "Marta Ríos",
  usr_ana: "Ana Cárdenas",
  usr_ramiro: "Ramiro Soto",
  usr_vera: "Vera Quintana",
  usr_lucia: "Lucía Prado",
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

/** One word that nobody else writes, so finding it anywhere means something. */
export const word = (start: string) => unique(start).replace(" ", "");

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

export type Kind = "input_json" | "evidence_json" | "html" | "pdf";

/** The four files of a report, taken one by one from its page. */
export async function files(page: Page, report: string): Promise<Record<Kind, { name: string; bytes: Buffer }>> {
  await page.goto(report);
  const pdf = await download(page, page.getByRole("link", { name: "Descargar PDF" }));
  const other = async (name: string) => {
    const link = page.getByRole("link", { name, exact: true });
    if (!(await link.isVisible())) await page.getByText("Otros archivos", { exact: true }).click();
    return download(page, link);
  };
  const html = await other("Página web");
  return { pdf, html, input_json: await other("Datos en JSON"), evidence_json: await other("Soportes en JSON") };
}

/** How a report stands, as the contract tells it. */
export type State = {
  report_id: string;
  status: string;
  version: number;
  safe_error_code: string | null;
  result: { artifacts: { kind: Kind; object: { sha256: { hex_digest: string }; size_bytes: number } }[] } | null;
};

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

/** Makes a copy without some parts, besides the ones the team wrote for itself, and returns its address. */
export async function cover(page: Page, report: string, parts: RegExp[] = []): Promise<string> {
  await page.goto(`${report}/cubrir`);
  for (const name of parts) await page.getByRole("checkbox", { name }).uncheck();
  await press(page, "Ver cómo queda");
  await page.getByRole("button", { name: "Crear copia" }).first().click();
  await said(page, "Copia creada");
  return pathOf(page);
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

/** Publishes a policy that asks to compare with one private list and with nothing else. */
export async function publishPolicy(page: Page, name: string, list: string) {
  await page.goto("/policies/nueva");
  await page.getByLabel("Nombre").fill(name);
  await page.getByLabel("Para qué sirve").fill("Saber si ya tuvimos problemas con la empresa.");
  // It begins with the official lists, which other specs prove.
  const leave = page.getByRole("button", { name: "Quitar verificación" });
  while (await leave.count()) await leave.first().click();
  await press(page, "Agregar verificación");
  await page.getByLabel("Qué se verifica").fill("Empresas que ya incumplieron");
  await page.getByLabel("Fuente", { exact: true }).selectOption(idOf(list));
  await page.getByLabel("Por qué se pide").fill("Nadie contrata otra vez a quien no cumplió.");
  await page.getByLabel("Qué cambia en esta versión").fill("Primera versión");
  await press(page, "Guardar borrador");
  await said(page, "Borrador guardado");
  await press(page, "Publicar");
  await press(page.getByRole("dialog"), "Publicar");
  await said(page, "Política publicada");
}

export async function applyPolicy(page: Page, path: string, name: string) {
  await page.goto(`${path}/verificaciones`);
  const form = await unfold(page, "Aplicar una política");
  const policies = form.getByLabel("Política");
  const option = policies.locator("option", { hasText: name }).first();
  await policies.selectOption({ label: (await option.innerText()).trim() });
  await press(form, "Aplicar");
  await said(page, "Política aplicada");
}

/** Shares a report as a person does and returns the link, which is shown only once. */
export async function share(page: Page, report: string, audience = "Comité de compras"): Promise<string> {
  await page.goto(`${report}/compartir`);
  await page.getByLabel("Para quién es").fill(audience);
  await page.getByLabel("Por qué lo compartes").fill("Lo pidieron para su reunión del lunes.");
  await page.getByLabel("Lo leí completo y lo puedo compartir así").check();
  await press(page, "Crear enlace");
  await expect(title(page)).toHaveText("Enlace creado");
  return (await page.locator("main code").textContent())!;
}

/** The part of a link that opens the report. */
export const secretOf = (link: string) => link.split("#share=")[1]!;

/** Opens a link in the browser of someone who has nothing else. */
export async function outside(browser: Browser, link: string, options: BrowserContextOptions = {}): Promise<Page> {
  const page = await (await browser.newContext(options)).newPage();
  await page.goto(`/shared#share=${secretOf(link)}`);
  return page;
}

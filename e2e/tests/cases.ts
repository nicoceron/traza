/** What the specs of cases share: people, companies and the steps a person repeats. */
import { expect, type APIRequestContext, type Browser, type Locator, type Page } from "@playwright/test";

/** People who share the computer. Only the first two exist in every installation. */
export const PEOPLE = {
  usr_marta: "Marta Ríos",
  usr_ana: "Ana Cárdenas",
  usr_ramiro: "Ramiro Soto",
  usr_vera: "Vera Quintana",
} as const;

/** Opens Traza as someone, in their own browser. `null` when that person is not in this server. */
export async function person(browser: Browser, id?: keyof typeof PEOPLE, viewport?: { width: number; height: number }) {
  const context = await browser.newContext(viewport ? { viewport } : {});
  const page = await context.newPage();
  if (!id) return page;
  await page.goto("/cases");
  await context.addCookies([{ name: "traza-persona", value: id, url: page.url() }]);
  await page.goto("/cases");
  return (await whoami(page)) === PEOPLE[id] ? page : null;
}

/** The second person, who is always there. */
export async function marta(browser: Browser): Promise<Page> {
  const page = await person(browser, "usr_marta");
  if (!page) throw new Error("Marta Ríos is part of every local installation");
  return page;
}

async function whoami(page: Page): Promise<string> {
  return (await page.locator("header details.menu strong").first().textContent()) ?? "";
}

let used = 0;
/** A title nobody else writes, so a spec finds its own records among everyone's. */
export function unique(title: string): string {
  used += 1;
  return `${title} ${Date.now().toString(36)}${process.pid.toString(36)}${used}`;
}

/** A calendar day in Bogotá, some days from now, as a date field takes it. */
export function day(fromNow: number): string {
  return new Date(Date.now() + fromNow * 86_400_000).toLocaleDateString("en-CA", { timeZone: "America/Bogota" });
}

/** The key that makes a repeated request count once. A title ends with what makes it unique. */
const keyOf = (title: string) => `spec-${title.replace(/[^A-Za-z0-9]/g, "").slice(-100)}`;

export type Company = { candidate_id: string; name: string };

/** A sample company by its name, from the search that every installation has. */
export async function company(request: APIRequestContext, name: string): Promise<Company> {
  const reply = await request.get("/v1/organizations/discover", { params: { query: name, limit: 5 } });
  expect(reply.status(), await reply.text()).toBe(200);
  const { candidates } = (await reply.json()) as { candidates: Company[] };
  const found = candidates[0];
  if (!found) throw new Error(`the sample directory has no ${name}`);
  return found;
}

export async function press(root: Page | Locator, name: string) {
  await root.getByRole("button", { name, exact: true }).click();
}

/** Chooses the option that contains a text. */
export async function choose(field: Locator, text: string) {
  const option = field.locator("option", { hasText: text }).first();
  await field.selectOption({ label: (await option.innerText()).trim() });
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

/** Opens a case about one company and returns its address. */
export async function openCounterparty(page: Page, title: string, name = "Papeles del Llano"): Promise<string> {
  const { candidate_id } = await company(page.request, name);
  await page.goto(`/cases/nuevo?tipo=relationship&empresa=${candidate_id}`);
  await page.getByLabel("Título").fill(title);
  await page.getByLabel("Qué quieres decidir").fill("¿Podemos contratar a esta empresa?");
  await page.getByLabel("Qué relación tendrán").fill("Proveedor");
  await page.getByLabel("Para qué actividad").fill("Suministro de papelería");
  await press(page, "Abrir el caso");
  await said(page, "Caso abierto");
  return new URL(page.url()).pathname;
}

/** Opens a comparison of two companies and returns its address. */
export async function openShortlist(page: Page, title: string): Promise<string> {
  const ids = await Promise.all(["Papeles del Llano", "Oficina Clara"].map((name) => company(page.request, name)));
  await page.goto(`/cases/nuevo?tipo=shortlist&${ids.map((one) => `empresa=${one.candidate_id}`).join("&")}`);
  await page.getByLabel("Título").fill(title);
  await page.getByLabel("Qué quieres decidir").fill("¿Quién nos vende resmas de papel?");
  await page.getByLabel("Qué necesitas comprar").fill("Cien resmas de papel carta de 75 gramos.");
  await press(page, "Abrir el caso");
  await said(page, "Caso abierto");
  return new URL(page.url()).pathname;
}

type Row = { observation_id: string; buyer_name: string; description: string; end_date: string | null };

/** Saves purchases as a person does from the search, and returns the case and what they chose. */
export async function savePurchases(request: APIRequestContext, title: string): Promise<{ path: string; rows: Row[] }> {
  const year = new Date().getFullYear();
  for (const wanted of [year, year - 1, year - 2]) {
    const reply = await request.get("/v1/buyer-discovery", { params: { stage: "contracts", term: "papel", year: wanted, limit: 20 } });
    expect(reply.status(), await reply.text()).toBe(200);
    const { snapshot } = (await reply.json()) as { snapshot: { snapshot_id: string; rows: Row[] } };
    if (snapshot.rows.length === 0) continue;
    const rows = snapshot.rows.slice(0, 3);
    const saved = await request.post("/v1/cases/from-opportunity", {
      headers: { "Idempotency-Key": keyOf(title) },
      data: { snapshot_id: snapshot.snapshot_id, observation_ids: rows.map((row) => row.observation_id), title, offering_kind: "goods" },
    });
    expect(saved.status(), await saved.text()).toBe(201);
    const { case_id } = (await saved.json()) as { case_id: string };
    return { path: `/cases/${case_id}`, rows };
  }
  throw new Error("the sample contracts have nothing about paper");
}

/** Writes and publishes a policy that asks for the two official lists. */
export async function publishPolicy(page: Page, name: string): Promise<string> {
  await page.goto("/policies/nueva");
  await page.getByLabel("Nombre").fill(name);
  await page.getByLabel("Para qué sirve").fill("Confirmar listas oficiales antes de contratar.");
  const reasons = page.getByLabel("Por qué se pide");
  for (let index = 0; index < (await reasons.count()); index += 1) await reasons.nth(index).fill("La exige el contrato con el banco.");
  await page.getByLabel("Qué cambia en esta versión").fill("Primera versión");
  await press(page, "Guardar borrador");
  await said(page, "Borrador guardado");
  const address = new URL(page.url()).pathname;
  await press(page, "Publicar");
  await press(page.getByRole("dialog"), "Publicar");
  await said(page, "Política publicada");
  return address;
}

export async function applyPolicy(page: Page, path: string, name: string) {
  await page.goto(`${path}/verificaciones`);
  const form = await unfold(page, "Aplicar una política");
  await choose(form.getByLabel("Política publicada"), name);
  await press(form, "Aplicar");
  await said(page, "Política aplicada");
}

/** Records what a person concluded about one official list. */
export async function reviewList(page: Page, list: string, conclusion: string) {
  const check = await unfold(page, list);
  const form = await unfold(check, "Revisar");
  await form.getByLabel("Es la misma empresa").selectOption({ label: "Confirmada" });
  await form.getByRole("radio", { name: conclusion, exact: true }).check();
  await form.getByLabel("Razón").fill("El NIT no corresponde a nadie de la lista.");
  await form.getByLabel("Qué lo demuestra").fill("Consulta guardada como evidencia del caso.");
  await form.getByLabel("Vigente hasta").fill(day(120));
  await press(form, "Guardar revisión");
  await expect(check.locator("> summary")).toContainText(conclusion);
}

/** Writes the rules of a purchase or a comparison, on the page of its checks. */
export async function writeRules(page: Page, policy: string) {
  const form = await unfold(page, "Escribir las reglas");
  await form.getByLabel("Política que se aplica").fill(policy);
  await form.getByLabel("Versión").fill("Marzo de 2026");
  await form.getByLabel("Qué relación tendrán").fill("Proveedor");
  await form.getByLabel("Para qué actividad").fill("Suministro de papelería");
  await press(form, "Guardar reglas");
  await said(page, "Reglas guardadas");
}

/** Adds something that a person verifies and records what they found, on the page of the checks. */
export async function verify(page: Page, label: string, reason: string) {
  const extra = await unfold(page, /^Agregar (una|otra) verificación$/);
  await extra.getByLabel("Qué hay que verificar").fill(label);
  await press(extra, "Agregar");
  await said(page, "Verificación agregada");
  const form = await unfold(await unfold(page, label), "Revisar");
  await form.getByLabel("Qué encontraste").selectOption({ label: "Hay un resultado" });
  await form.getByLabel("Es la misma empresa").selectOption({ label: "Confirmada" });
  await form.getByRole("radio", { name: "Aceptada", exact: true }).check();
  await form.getByLabel("Razón").fill(reason);
  await form.getByLabel("Qué lo demuestra").fill("Certificado 1234 de la cámara de comercio.");
  await form.getByLabel("Vigente hasta").fill(day(60));
  await press(form, "Guardar revisión");
  await said(page, "Revisión guardada");
}

/** Records a decision. The caller checks what Traza answers. */
export async function decide(page: Page, path: string, decision: string, reason: string, until?: string) {
  await page.goto(`${path}/decision`);
  if (await page.getByText("Cambiar la decisión", { exact: true }).isVisible()) await unfold(page, "Cambiar la decisión");
  await page.getByRole("radio", { name: decision, exact: true }).check();
  await page.getByRole("textbox", { name: "Por qué (opcional)" }).fill(reason);
  if (until) await page.getByLabel("Vence el").fill(until);
  await press(page, "Guardar decisión");
}

type Task = { title: string; owner: string; due: string | null };
export type Work = { case_id: string; revision: number; sha256: string; content: Record<string, unknown> };

/** Opens a case through the API, as an integration does. Specs that need many cases use it. */
export async function openWork(
  request: APIRequestContext,
  title: string,
  { names = ["Papeles del Llano"], owner = "usr_local", tasks = [] }: { names?: string[]; owner?: string; tasks?: Task[] } = {},
): Promise<Work> {
  const chosen = await Promise.all(names.map((name) => company(request, name)));
  const reply = await request.post("/v1/workflows", {
    headers: { "Idempotency-Key": keyOf(title) },
    data: {
      kind: names.length > 1 ? "shortlist" : "relationship",
      title,
      candidate_ids: chosen.map((one) => one.candidate_id),
      content: {
        owner,
        scope: { question: "¿Podemos trabajar con esta empresa?", relationship: "Proveedor", activity: "Papelería", geography: "Colombia", as_of: day(0) },
        tasks: tasks.map((task, index) => ({ task_id: `tarea-${index}`, title: task.title, owner: task.owner, due_date: task.due })),
      },
    },
  });
  expect(reply.status(), await reply.text()).toBe(201);
  return (await reply.json()) as Work;
}

/** Opens a folder that only keeps notes. */
export async function openFolder(request: APIRequestContext, title: string, description = ""): Promise<string> {
  const reply = await request.post("/v1/cases", {
    headers: { "Idempotency-Key": keyOf(title) },
    data: { title, description, purpose_code: "supplier_due_diligence" },
  });
  expect(reply.status(), await reply.text()).toBe(201);
  return ((await reply.json()) as { case_id: string }).case_id;
}

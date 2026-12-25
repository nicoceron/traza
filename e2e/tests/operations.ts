/** What the specs of sources, usage and help share: people and the steps that a person repeats. */
import AxeBuilder from "@axe-core/playwright";
import { expect, type APIRequestContext, type APIResponse, type Browser, type Locator, type Page } from "@playwright/test";
import { day } from "../support/clock.js";

/** What a role is called on the team page, and who has it in the servers with sample people. */
const ROLES = {
  Análisis: ["usr_ana", "Ana Cárdenas"],
  Lectura: ["usr_vera", "Vera Quintana"],
  Revisión: ["usr_ramiro", "Ramiro Soto"],
} as const;

let used = 0;
/** Words nobody else writes, so a spec finds its own records among everyone's. */
export function unique(text: string): string {
  used += 1;
  return `${text} ${Date.now().toString(36)}${process.pid.toString(36)}${used}`;
}

export const key = (): string => unique("spec").replace(/\s/g, "-");

/** Who the page belongs to, as the menu of the account says it. Nobody without that menu. */
export async function account(page: Page): Promise<string> {
  const name = page.locator("header details.menu strong");
  return (await name.count()) ? ((await name.first().textContent()) ?? "") : "";
}

/** Opens Traza as someone, in their own browser. `null` when this server does not know them. */
async function as(browser: Browser, id: string, name: string): Promise<Page | null> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto("/cases");
  await context.addCookies([{ name: "traza-persona", value: id, url: page.url() }]);
  await page.goto("/cases");
  if ((await account(page)) === name) return page;
  await context.close();
  return null;
}

/**
 * Someone else who runs the installation. On a computer only its owner does, so there it is the
 * same person in another window.
 */
export async function colleague(browser: Browser): Promise<Page> {
  const known = await as(browser, "usr_marta", "Marta Ríos");
  return known ?? (await browser.newContext()).newPage();
}

/** Someone who has not signed in. `null` when this server lets everybody in. */
export async function visitor(browser: Browser): Promise<Page | null> {
  return as(browser, "nadie", "");
}

/** Someone with a role: a sample person, or one added from the team page. `null` without either. */
export async function someone(browser: Browser, role: keyof typeof ROLES): Promise<Page | null> {
  const [id, sample] = ROLES[role];
  const known = await as(browser, id, sample);
  if (known) return known;
  const context = await browser.newContext();
  const page = await context.newPage();
  if ((await page.goto("/team/agregar"))?.status() !== 200) {
    await context.close();
    return null;
  }
  const name = unique(role);
  await page.getByLabel("Nombre").fill(name);
  await page.getByRole("radio", { name: new RegExp(`^${role}`) }).check();
  await press(page, "Agregar");
  await expect(page.getByText(`Agregaste a ${name}`)).toBeVisible();
  await press(page, `Usar como ${name}`);
  await expect(page.getByText(`Ahora usas Traza como ${name}`)).toBeVisible();
  return page;
}

export async function press(root: Page | Locator, name: string) {
  await root.getByRole("button", { name, exact: true }).click();
}

/** Reads the message that confirms what was just done and closes it, so nobody takes it for the next one. */
export async function said(page: Page, text: string) {
  const message = page.getByRole("status").filter({ hasText: text }).first();
  await expect(message).toBeVisible();
  await message.getByRole("button", { name: "Cerrar" }).click();
}

/** Why an integration was refused, with the number and the name that its contract promises. */
export async function refusal(reply: APIResponse): Promise<[number, string]> {
  return [reply.status(), ((await reply.json()) as { error: { code: string } }).error.code];
}

/** The part of the page under a heading. */
export function section(page: Page, heading: string | RegExp): Locator {
  return page.locator("section", { has: page.getByRole("heading", { name: heading }) }).last();
}

/** Opens a folded part of the page and returns it. */
export async function unfold(page: Page, title: string): Promise<Locator> {
  const part = page.locator("details.more", { has: page.locator("> summary", { hasText: title }) });
  const open = await part.evaluate((element) => (element as HTMLDetailsElement).open);
  if (!open) await part.locator("> summary").click();
  return part;
}

/** Opens a case about a sample company, as an integration does, and returns its identifier. */
export async function newCase(request: APIRequestContext, title: string): Promise<string> {
  const found = await request.get("/v1/organizations/discover", { params: { query: "Papeles del Llano", limit: 5 } });
  const { candidates = [] } = found.ok() ? ((await found.json()) as { candidates?: { candidate_id: string }[] }) : {};
  const reply = await request.post("/v1/workflows", {
    headers: { "Idempotency-Key": key() },
    data: {
      kind: "shortlist",
      title,
      content: {
        owner: "usr_local",
        scope: { question: "¿Quién puede entregar papel?", geography: "Bogotá", as_of: day() },
      },
      // Servers without a directory of companies take any well-formed one.
      candidate_ids: [candidates[0]?.candidate_id ?? `company-candidate-${"a1".repeat(32)}`],
    },
  });
  expect(reply.status(), await reply.text()).toBe(201);
  return ((await reply.json()) as { case_id: string }).case_id;
}

export type Source = {
  binding: { capability_id: string; label: string };
  serving: { state: string; customer_message: string | null; decision_revision: number | null };
  runtime: { configured: boolean } | null;
};

/** One source with what made Traza close it, which its list does not bring. */
export type Detail = Source & { schema_incidents: unknown[]; schema_incident_snapshot_sha256: string };

export const capability = (id: string) => `/v1/source-operations/capabilities/${encodeURIComponent(id)}`;

/** The first of some city layers that this server has, so nobody pauses what other specs read. */
export async function layer(request: APIRequestContext, ids: string[]): Promise<Source | undefined> {
  const reply = await request.get("/v1/source-operations/capabilities");
  expect(reply.status(), await reply.text()).toBe(200);
  const { items } = (await reply.json()) as { items: Source[] };
  return ids.map((id) => items.find((one) => one.binding.capability_id === id)).find((one) => one?.runtime?.configured);
}

export const alert = (page: Page) => page.getByRole("alert").first();
export const href = (source: Source) => `/source-operations/${source.binding.capability_id}`;

/** A city layer that no other spec reads. The sample server of this slice has only the second. */
export const quiet = (request: APIRequestContext) => layer(request, ["geo:bogota-stratification", "geo:bogota-hazard-torrential"]);

/** What a consultation of a layer answers right now, through whatever reads layers in this server. */
export async function read(request: APIRequestContext, source: Source) {
  const id = source.binding.capability_id;
  let reply = await request.get(`/v1/geo/layers/${id.replace("geo:", "")}/selection`);
  if (reply.status() === 404) reply = await request.get(`/muestra/leer/${id}`);
  return { status: reply.status(), text: await reply.text() };
}

/** Leaves a source open again, whatever happened in the middle of a test. */
export async function reopen(request: APIRequestContext, id: string) {
  const { serving, ...found } = (await (await request.get(capability(id))).json()) as Detail;
  if (serving.state === "active" || serving.state === "blocked_by_meaning_review") return;
  const reply = await request.post(`${capability(id)}/decisions`, {
    headers: { "Idempotency-Key": key() },
    data: {
      action: "restore",
      expected_revision: serving.decision_revision,
      incident_snapshot_sha256: found.schema_incidents.length ? found.schema_incident_snapshot_sha256 : null,
      reason: "Termina la prueba que la cerró.",
      customer_message: "Está en servicio de nuevo.",
    },
  });
  expect(reply.status(), await reply.text()).toBe(200);
}

/** The page can be understood without seeing it and fits every screen. */
export async function look(page: Page) {
  // The bar on top belongs to every page and has its own specs.
  const { violations } = await new AxeBuilder({ page }).exclude("header.bar").analyze();
  expect(violations.map(({ id, nodes }) => `${id} ${nodes[0].html}`), page.url()).toEqual([]);
  const before = page.viewportSize() ?? { width: 1280, height: 720 };
  for (const width of [1440, 1024, 768, 375]) {
    await page.setViewportSize({ width, height: 900 });
    const extra = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(extra, `${page.url()} at ${width}`).toBeLessThanOrEqual(0);
  }
  await page.setViewportSize(before);
}

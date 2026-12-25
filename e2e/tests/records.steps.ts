// What people do again and again with papers from other companies: open a case, upload a file,
// prepare a form and send it.
import AxeBuilder from "@axe-core/playwright";
import { type Locator, type Page, test as base, expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { type Sample, pdf } from "./records.files.js";

/** Tells what this run makes from what anybody else left on the same server. */
export const RUN = randomUUID().slice(0, 8);
/** Papeles del Llano SAS, one of the invented companies, as the sample server of this slice knows it. */
const COMPANY = "company-candidate-c6be612c60d38d61f49f328468b886eda76837447dc8f8dab550ccaea469006f";
export const PHONE = { viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true };

export const certificate = pdf(
  `Certificado ${RUN}.pdf`,
  ["Certificado de existencia y representación", "Razón social: Papeles del Llano SAS", "NIT: 999000101-0"],
  ["Representante legal: Lucía Prada", "Este certificado vence el 3 de marzo de 2027."],
);

interface People {
  /** Another member of the team, who checks what the first one does. */
  marta: Page;
  /** Somebody of the other company, on a phone and without an account. */
  lucia: Page;
}

export const test = base.extend<People>({
  marta: async ({ browser, baseURL }, use) => {
    const context = await browser.newContext();
    await context.addCookies([{ name: "traza-persona", value: "usr_marta", url: baseURL ?? "" }]);
    await use(await context.newPage());
    await context.close();
  },
  lucia: async ({ browser }, use) => {
    const context = await browser.newContext(PHONE);
    await use(await context.newPage());
    await context.close();
  },
});

export const press = (where: Page | Locator, name: string) =>
  where.getByRole("button", { name, exact: true }).click();
export const follow = (where: Page | Locator, name: string) =>
  where.getByRole("link", { name, exact: true }).click();
export const told = (page: Page, text: string) =>
  expect(page.getByRole("status").filter({ hasText: text })).toBeVisible();
export const titled = (page: Page, text: string | RegExp) =>
  expect(page.getByRole("heading", { level: 1, name: text })).toBeVisible();

/** Nothing sticks out of the screen, and whoever reads with a program or a keyboard can use it. */
export async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  const { violations } = await new AxeBuilder({ page }).analyze();
  const found = violations.map(({ id, nodes }) => `${id}: ${nodes.map((node) => node.target.join(" ")).join(", ")}`);
  expect(found).toEqual([]);
}

/** The company as the directory of this server knows it. */
async function company(page: Page): Promise<string> {
  const found = await page.request.get("/v1/organizations/discover", { params: { query: "Papeles del Llano", limit: 5 } });
  if (!found.ok()) return COMPANY;
  return ((await found.json()) as { candidates: { candidate_id: string }[] }).candidates[0]!.candidate_id;
}

/** Opens a case about the shared company and returns its address. */
export async function openCase(page: Page, question: string): Promise<string> {
  await page.goto(`/cases/nuevo?tipo=relationship&empresa=${await company(page)}`);
  await page.getByLabel("Qué quieres decidir").fill(`${question} ${RUN}`);
  await page.getByLabel("Qué relación tendrán").fill("Proveedor");
  await page.getByLabel("Para qué actividad").fill("Papelería");
  await press(page, "Abrir el caso");
  await told(page, "Caso abierto");
  return new URL(page.url()).pathname;
}

export const row = (page: Page, name: string) =>
  page.getByRole("listitem").filter({ has: page.getByRole("link", { name, exact: true }) });

/** Uploads a file to a case and waits until it can be used. */
export async function upload(page: Page, work: string, file: Sample) {
  await page.goto(`${work}/documentos`);
  await page.getByLabel("Archivo", { exact: true }).setInputFiles(file);
  await press(page, "Subir");
  await expect(row(page, file.name)).toContainText("Listo", { timeout: 30_000 });
}

/** Drags the mouse over a phrase of the page being read, as anybody would. */
export async function select(page: Page, phrase: string) {
  const text = page.getByRole("region", { name: "Texto de la página" });
  await expect(text).toContainText(phrase);
  const [from, to] = await text.evaluate((region, phrase) => {
    // Part of the phrase can be marked already, so it may be spread over several elements.
    const start = region.textContent.indexOf(phrase);
    const range = document.createRange();
    const walker = document.createTreeWalker(region, NodeFilter.SHOW_TEXT);
    let read = 0;
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const [first, last] = [start - read, start + phrase.length - read];
      read += node.nodeValue?.length ?? 0;
      if (first >= 0 && start < read) range.setStart(node, first);
      if (last > 0 && start + phrase.length <= read) {
        range.setEnd(node, last);
        break;
      }
    }
    range.startContainer.parentElement?.scrollIntoView({ block: "center", behavior: "instant" });
    const boxes = [...range.getClientRects()];
    const [open, close] = [boxes[0], boxes[boxes.length - 1]];
    return [
      { x: open.left + 1, y: (open.top + open.bottom) / 2 },
      { x: close.right - 1, y: (close.top + close.bottom) / 2 },
    ];
  }, phrase);
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(to.x, to.y, { steps: 5 });
  await page.mouse.up();
}

/** Selects a phrase and keeps what it says as a value of the case. */
export async function note(page: Page, phrase: string, label: string, kind = "Texto") {
  await select(page, phrase);
  await press(page, "Anotar este dato");
  const dialog = page.getByRole("dialog", { name: "Anotar un dato" });
  await expect(dialog.getByLabel("La frase")).toHaveValue(phrase);
  await dialog.getByLabel("Qué dato es").fill(label);
  await dialog.getByLabel("Qué dice").fill(phrase);
  await dialog.getByLabel("Tipo de dato").selectOption({ label: kind });
  await press(dialog, "Guardar dato");
  await told(page, "Dato guardado. Falta que otra persona lo revise.");
}

/** The list beside the page. The words of the page itself lead to the same places. */
export const noted = (page: Page) => page.getByRole("complementary");

/** Prepares and publishes a form that asks for a NIT, a certificate and the owners. */
export async function publishForm(page: Page, name: string) {
  await page.goto("/kyb-templates/nuevo");
  await page.getByLabel("Nombre del formulario").fill(name);
  for (const label of ["Razón social", "Dirección y ciudad", "Representante legal", "RUT"]) {
    await page.getByRole("checkbox", { name: label }).first().uncheck();
  }
  await page.getByRole("checkbox", { name: "Pedir también quiénes son los dueños" }).check();
  await press(page, "Crear borrador");
  await told(page, "Borrador creado");
  await press(page, "Publicar este formulario");
  await told(page, "Formulario publicado");
}

/** Asks the other company for a form. Returns what its link opens and where the team follows it. */
export async function ask(page: Page, work: string, form: string): Promise<{ door: string; request: string }> {
  await page.goto(`${work}/documentos/solicitudes/nueva`);
  // The only published form comes chosen already.
  const choice = page.getByRole("link", { name: form, exact: true });
  await expect(choice.or(page.getByRole("heading", { name: form, exact: true })).first()).toBeVisible();
  if (await choice.isVisible()) await choice.click();
  await page.getByLabel("Persona que recibirá el enlace").fill("Lucía Prada");
  await page
    .getByLabel("Quién pide y para qué")
    .fill("Escribimos de Oficina Clara. Queremos comprarles la papelería de 2027.");
  await press(page, "Crear enlace");
  await expect(page.getByRole("heading", { name: "Copia el enlace ahora" })).toBeVisible();
  const link = new URL(await page.getByRole("main").locator("code").first().innerText());
  await follow(page, "Ver la solicitud");
  await titled(page, form);
  return { door: `${link.pathname}${link.hash}`, request: new URL(page.url()).pathname };
}

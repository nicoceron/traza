// What people do again and again with papers from other companies: open a case, upload a file,
// prepare a form and send it.
import AxeBuilder from "@axe-core/playwright";
import { type Locator, type Page, test as base, expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { type Sample, pdf } from "./records.files.js";

/** Tells what this run makes from what anybody else left on the same server. */
export const RUN = randomUUID().slice(0, 8);
/** Papeles del Llano SAS, one of the invented companies that every slice shares. */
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

/** Opens a case about the shared company and returns its address. */
export async function openCase(page: Page, question: string): Promise<string> {
  await page.goto(`/cases/nuevo?tipo=relationship&empresa=${COMPANY}`);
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
  await follow(page, form);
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

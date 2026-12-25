/** Taking a whole workspace along: one file that opens without Traza, with everything the team kept. */
import { expect, type Page } from "@playwright/test";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { folder, open as start } from "../support/program.js";
import { sheet } from "../support/xlsx.js";
import { unzip } from "../support/zip.js";
import { hosting, lapse, mate, openSpace, secrets, test, traza } from "./access.hosting.js";
import { createKey, heading, look, unique } from "./access.steps.js";
import { faults, fill, open, saying } from "./leaving.js";
import { download } from "./reports.js";

hosting({ samples: true });

const PAGE = "/ajustes/espacio";
const ALL = "Descargar todo";

async function take(page: Page) {
  await page.goto(PAGE);
  const { name, bytes } = await download(page, page.getByRole("link", { name: ALL }));
  return { name, copy: unzip(bytes) };
}

test("todo el trabajo cabe en un archivo que se abre sin Traza y sin internet", async ({ visitor, browser }) => {
  const [ana, luis] = [await visitor(), await visitor()];
  const { workspace } = await openSpace(ana);
  await mate(ana, luis, "Luis Páez", "Análisis");
  const mark = unique();
  const { title } = await fill(ana, mark);
  secrets.add(await createKey(ana, "Contabilidad", ["Leer los casos"]));

  await ana.goto("/ajustes");
  await ana.getByRole("link", { name: "Descargar o borrar el espacio" }).click();
  await look(ana);
  const { name, copy } = await take(ana);
  expect(name).toMatch(/^traza-papeles-\w+-\d{4}-\d\d-\d\d\.zip$/);
  expect(faults(copy)).toEqual([]);
  expect(saying(copy, secrets)).toEqual([]);

  const place = await folder();
  const context = await browser.newContext({ offline: true, viewport: { width: 1280, height: 800 } });
  try {
    await open(copy, place.path);
    const page = await context.newPage();
    const asked: string[] = [];
    page.on("request", (request) => request.url().startsWith("file:") || asked.push(request.url()));
    await page.goto(pathToFileURL(join(place.path, "Abrir aquí.html")).href);
    await expect(heading(page, `Copia de ${workspace}`)).toBeVisible();
    await expect(page.getByText("Tiene 1 caso")).toBeVisible();
    await look(page);

    await page.getByRole("link", { name: "Casos", exact: true }).click();
    await page.getByRole("link", { name: title }).click();
    await expect(page.locator("h1")).toHaveText(title);
    await look(page);
    const part = (name: RegExp) => page.getByRole("navigation", { name: "Partes del caso" }).getByRole("link", { name });
    await part(/^Decisión/).click();
    await expect(page.getByText(`Falta el registro de ${mark}`).first()).toBeVisible();
    await look(page);
    await part(/^Documentos/).click();
    await page.getByRole("link", { name: `Certificado ${mark}.pdf` }).first().click();
    await expect(page.getByText(`Certificado que solo tiene ${mark}`)).toBeVisible();
    await look(page);
    await page.goBack();
    await page.getByRole("link", { name: `Bodega ${mark}.png` }).first().click();
    const image = page.locator("main img").first();
    await expect(image).toBeVisible();
    expect(await image.evaluate((one) => (one as HTMLImageElement).naturalWidth)).toBe(48);

    await page.getByRole("navigation", { name: "Ruta" }).getByRole("link", { name: "Contenido" }).click();
    await page.getByRole("link", { name: "Equipo", exact: true }).click();
    await expect(page.getByText("Luis Páez")).toBeVisible();
    expect(asked).toEqual([]);
  } finally {
    await context.close();
    await place.remove();
  }

  // The same for a spreadsheet and for another program, with the files that people uploaded.
  const cases = sheet(copy.get("Listas.xlsx")!);
  expect(cases[1]?.[0]).toBe(title);
  const places = [...copy.keys()];
  for (const file of [`Certificado ${mark}.pdf`, `Bodega ${mark}.png`]) {
    expect(places.some((one) => one.startsWith("contenido/") && one.endsWith(file)), file).toBe(true);
  }
  expect(places.some((one) => /Informe, versión \d+\.pdf$/.test(one))).toBe(true);
  expect(places.filter((one) => one.startsWith("datos/")).length).toBeGreaterThan(10);

  // Only whoever administers it takes everybody's work, and never without looking at the page.
  await luis.goto(PAGE);
  await expect(luis.getByText("Solo quien administra el espacio puede descargarlo completo.")).toBeVisible();
  await expect(luis.getByRole("link", { name: ALL })).toHaveCount(0);
  await look(luis);
  expect((await luis.request.get(`${PAGE}/todo`)).status()).toBe(403);
  expect((await (await visitor()).request.get(`${PAGE}/todo`, { maxRedirects: 0 })).status()).toBe(303);
});

test("un espacio sin plan se descarga igual, y el de otro equipo no aparece en él", async ({ visitor }) => {
  const [ana, eva] = [await visitor(), await visitor()];
  const [mine, hers] = [unique(), unique()];
  await openSpace(ana);
  await fill(ana, mine);
  const { workspace } = await openSpace(eva, "Eva Ruiz");
  await fill(eva, hers);
  await lapse(ana);
  await expect(ana.getByRole("link", { name: "descargar o borrar todo" })).toBeVisible();
  const { copy } = await take(ana);
  expect(faults(copy)).toEqual([]);
  expect(saying(copy, [mine]).length).toBeGreaterThan(10);
  expect(saying(copy, [hers, workspace, "Eva Ruiz"])).toEqual([]);
  expect(traza.log()).not.toContain('"level":"ERROR"');
});

test("en el computador de una persona se descarga igual, y todo está en una carpeta suya", async ({ browser }) => {
  const place = await folder();
  const alone = await start(place.path, ["--puerto", "0"]);
  const context = await browser.newContext({ baseURL: alone.origin });
  try {
    const page = await context.newPage();
    await page.goto(PAGE);
    await expect(page.getByLabel("Carpeta de Traza")).toHaveValue(place.path);
    await expect(page.getByRole("button", { name: "Borrar el espacio" })).toHaveCount(0);
    await look(page);
    const { name, copy } = await take(page);
    expect(name).toMatch(/^traza-este-computador-\d{4}-\d\d-\d\d\.zip$/);
    expect(faults(copy)).toEqual([]);
    expect(copy.has("Abrir aquí.html")).toBe(true);
  } finally {
    await context.close();
    await alone.stop();
    await place.remove();
  }
});

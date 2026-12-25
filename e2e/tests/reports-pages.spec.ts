/**
 * Every page of lists and reports from a phone to a wide screen, with its folds and dialogs open:
 * it fits, anyone can read it, no text breaks it and nothing fails in the browser.
 */
import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { now } from "../support/clock.js";
import { bring, choose, createList, decide, idOf, issue, openCase, pathOf, press, reported, said, send, title, unique } from "./reports.js";

test.describe.configure({ mode: "parallel", timeout: 240_000 });
// Without fades between pages, colours are measured as they stay.
test.use({ contextOptions: { reducedMotion: "reduce" } });

const WIDTHS = [1440, 1024, 768, 375];
const RULES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];
/** What people paste: words without spaces, and marks that a page could take as its own. */
const WORD = "Otorrinolaringología/".repeat(4);
const MARKS = `<b>"negrita"</b> & <img src=x onerror=alert(1)> {{caso}} #set *a* _b_`;
const HARD = `${MARKS} ${WORD}`;

/** What is wrong with one part of the page as it is now. The rules for everybody take their time. */
async function faults(page: Page, part: string, rules = true): Promise<string[]> {
  const where = `${pathOf(page)} at ${page.viewportSize()?.width}, ${part}`;
  const wide = await page.evaluate((part) => {
    const box = part === "main" ? document.documentElement : document.querySelector(part)!;
    const { left, right } = box.getBoundingClientRect();
    return Math.max(box.scrollWidth - box.clientWidth, right - innerWidth, -left);
  }, part);
  const found = wide > 0 ? [`${where}: ${wide} px wider than its place`] : [];
  if (!rules) return found;
  const { violations } = await new AxeBuilder({ page }).withTags(RULES).include(part).analyze();
  return found.concat(violations.flatMap(({ id, nodes }) => nodes.map(({ target }) => `${where}: ${id} in ${target.join(" ")}`)));
}

/** Looks at everything on the page that is open, from a wide screen to a phone. */
async function inspect(page: Page): Promise<string[]> {
  const wrong: string[] = [];
  for (const fold of await page.locator("main details:not(.menu)").all()) await fold.evaluate((one) => ((one as HTMLDetailsElement).open = true));
  // A list has the same dialog for each of its rows.
  const dialogs = (await page.locator("main dialog[id]").evaluateAll((all) => all.map((one) => one.id))).slice(0, 3);
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    const ends = width === 1440 || width === 375;
    wrong.push(...(await faults(page, "main", ends)));
    if (!ends) continue;
    for (const menu of await page.locator("main details.menu > summary").all()) {
      await menu.click();
      wrong.push(...(await faults(page, "main details.menu[open] > div")));
      await menu.click();
    }
    for (const id of dialogs) {
      const dialog = page.locator(`dialog[id="${id}"]`);
      await dialog.evaluate((one) => (one as HTMLDialogElement).showModal());
      wrong.push(...(await faults(page, "dialog[open]")));
      await dialog.evaluate((one) => (one as HTMLDialogElement).close());
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  return wrong;
}

/** Problems that only show in the console of the browser. */
function complaints(page: Page): string[] {
  const found: string[] = [];
  page.on("console", (message) => message.type() === "error" && found.push(`${page.url()}: ${message.text()}`));
  page.on("pageerror", (error) => found.push(`${page.url()}: ${error.message}`));
  return found;
}

async function look(page: Page, addresses: string[]): Promise<string[]> {
  const wrong: string[] = [];
  for (const address of addresses) {
    expect((await page.goto(address))?.status(), address).toBe(200);
    wrong.push(...(await inspect(page)));
  }
  return wrong;
}

test("a private list from its first day to its versions", async ({ page }) => {
  const broken = complaints(page);
  const list = await createList(page, unique(`Lista ${HARD}`).slice(-120));
  const wrong = await look(page, ["/lists", "/lists/nueva", list, `${list}/importar`, `${list}/versiones`, `${list}/casos`, `${list}/datos`]);

  await choose(page, list, "proveedores del año.csv", Buffer.from(`Nombre;NIT;Categoría;Nota;Vence\n${HARD};999000101;${WORD.slice(0, 80)};${HARD};2027-31-02\nPapelería Uno;999000102;Otra;;\nPapelería Uno;999000102;Distinta;;\nBien Escrita;;Una;;31/12/2027\n`));
  wrong.push(...(await inspect(page)));
  await bring(page, list, [
    ["Nombre", "NIT", "Otros nombres", "Categoría", "Nota", "Vigente hasta"],
    [HARD, 999000101, `${WORD}|Sigla`, WORD.slice(0, 80), HARD, "31/12/2027"],
    ["Papelería sin NIT", null, "", "Conflicto", "", ""],
  ]);
  await page.getByRole("link", { name: "Papelería sin NIT" }).click();
  const entry = pathOf(page);
  wrong.push(...(await look(page, [entry, list, `${list}/versiones`, `${list}/versiones/1`, `${list}/entradas/nueva`, `${entry}/borrar`, `${list}/borrar`])));
  await page.goto(list);
  await page.getByLabel("Buscar en la lista").fill("nadie se llama así");
  await press(page, "Buscar");
  await expect(page.getByText("Nadie coincide con esa búsqueda")).toBeVisible();
  wrong.push(...(await inspect(page)));
  expect(wrong.concat(broken)).toEqual([]);
});

test("the report of a case, from nothing to a comparison", async ({ page }) => {
  const broken = complaints(page);
  const path = await openCase(page.request, { title: unique(`Caso ${HARD}`).slice(-150), question: HARD, relationship: HARD.slice(0, 280), note: HARD, task: HARD.slice(0, 180) });
  const wrong = await look(page, [`${path}/informes`]);
  await decide(page, path, "Falta información", HARD);
  wrong.push(...(await look(page, [`${path}/informes`])));
  const report = await issue(page, path);
  wrong.push(...(await look(page, [`${path}/informes`, report, `${report}/cubrir`, `${report}/compartir`])));
  await page.goto(`${report}/cubrir`);
  await press(page, "Ver cómo queda");
  wrong.push(...(await inspect(page)));
  await page.getByRole("button", { name: "Crear copia" }).first().click();
  await said(page, "Copia creada");
  const copy = pathOf(page);
  await decide(page, path, "Rechazada", `Ya no. ${HARD}`);
  wrong.push(...(await look(page, [`${path}/informes`, report, copy, `${copy}/compartir`, `${path}/informes/comparar?antes=${idOf(report)}`])));
  await issue(page, path);
  wrong.push(...(await look(page, [`${path}/informes`, `${path}/informes/comparar?antes=${idOf(report)}&despues=${idOf(report)}`])));
  expect(wrong.concat(broken)).toEqual([]);
});

test("a link and what someone outside sees with it", async ({ page, browser }) => {
  const broken = complaints(page);
  const { report } = await reported(page, { title: unique("Informe para mirar"), question: HARD });
  await page.goto(`${report}/compartir`);
  await page.getByLabel("Para quién es").fill(HARD);
  await page.getByLabel("Por qué lo compartes").fill(HARD);
  await page.getByLabel("Lo leí completo y lo puedo compartir así").check();
  await press(page, "Crear enlace");
  await expect(title(page)).toHaveText("Enlace creado");
  const link = (await page.locator("main code").textContent())!;
  const wrong = await inspect(page);
  wrong.push(...(await look(page, [`${report}/compartir`, report])));

  const outside = await (await browser.newContext({ reducedMotion: "reduce" })).newPage();
  broken.push(...complaints(outside));
  wrong.push(...(await look(outside, ["/shared"])));
  await outside.goto(link);
  await expect(outside.getByRole("link", { name: "Descargar PDF" })).toBeVisible();
  wrong.push(...(await inspect(outside)));
  expect(wrong.concat(broken)).toEqual([]);
  // The browser itself complains about an answer that is not a success.
  await outside.goto(`${link.slice(0, -6)}xxxxxx`);
  await outside.getByText("Tengo otro enlace").or(outside.getByLabel("Enlace que recibiste")).first().waitFor();
  expect(await inspect(outside)).toEqual([]);
});

test("what is kept, what may go and its receipt", async ({ page }) => {
  const broken = complaints(page);
  const { path, report } = await reported(page, { title: unique(`Vencido ${HARD}`).slice(-150) });
  const id = idOf(path);
  const words = encodeURIComponent(id);
  const wrong = await look(page, ["/lifecycle/informes", `/lifecycle/informes?q=${words}`, `/lifecycle/informes/${id}`]);
  await send(page.request, `/v1/lifecycle/cases/${id}`, {
    expected_version: 0,
    access: "restricted",
    retain_until: new Date(now().getTime() - 1000).toISOString(),
    reason: HARD,
  });
  wrong.push(...(await look(page, ["/lifecycle/informes?estado=listos", `/lifecycle/informes/${id}`])));
  await page.goto(`/lifecycle/informes/${id}`);
  await page.getByLabel("Por qué se borran").fill(HARD);
  await page.getByLabel(/^Entiendo qué se borra/).check();
  await press(page, "Borrar los archivos");
  await said(page, "Se borraron 4 archivos");
  wrong.push(...(await look(page, [`/lifecycle/informes/${id}`, `/lifecycle/informes/${id}/comprobante`])));
  expect(wrong.concat(broken)).toEqual([]);
  expect((await page.goto(report))?.status()).toBe(404);
  expect(await inspect(page)).toEqual([]);
});

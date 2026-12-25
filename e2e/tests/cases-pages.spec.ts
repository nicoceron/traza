/**
 * Every page of cases from a phone to a wide screen, with its folds and dialogs open: it fits,
 * anyone can read it, no text breaks it and nothing fails in the browser.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import {
  applyPolicy,
  day,
  decide,
  openCounterparty,
  openFolder,
  openShortlist,
  person,
  press,
  publishPolicy,
  reviewList,
  said,
  savePurchases,
  section,
  unfold,
  unique,
  verify,
  writeRules,
} from "./cases.js";

test.describe.configure({ mode: "parallel", timeout: 180_000 });
// Without fades between pages, colours are measured as they stay.
test.use({ contextOptions: { reducedMotion: "reduce" } });

const WIDTHS = [1440, 1024, 768, 375];
const RULES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];
/** What people paste: words without spaces, and marks that a page could take as its own. */
const WORD = "Otorrinolaringología/".repeat(6);
const MARKS = `<b>"negrita"</b> & <img src=x onerror=alert(1)> {{caso}}`;
const HARD = `${MARKS} ${WORD}`;

const idOf = (path: string) => path.split("/")[2] as string;

/** What is wrong with one part of the page as it is now. */
async function faults(page: Page, part: string): Promise<string[]> {
  const where = `${new URL(page.url()).pathname} at ${page.viewportSize()?.width}, ${part}`;
  const wide = await page.evaluate((part) => {
    const box = part === "main" ? document.documentElement : document.querySelector(part)!;
    const { left, right } = box.getBoundingClientRect();
    return Math.max(box.scrollWidth - box.clientWidth, right - innerWidth, -left);
  }, part);
  const { violations } = await new AxeBuilder({ page }).withTags(RULES).include(part).analyze();
  const rules = violations.flatMap(({ id, nodes }) => nodes.map(({ target }) => `${where}: ${id} in ${target.join(" ")}`));
  return wide > 0 ? [`${where}: ${wide} px wider than its place`, ...rules] : rules;
}

/** Opens each page and looks at everything on it, from a wide screen to a phone. */
async function look(page: Page, addresses: string[]) {
  const wrong: string[] = [];
  page.on("console", (message) => message.type() === "error" && wrong.push(`${page.url()}: ${message.text()}`));
  page.on("pageerror", (error) => wrong.push(`${page.url()}: ${error.message}`));
  for (const address of addresses) {
    expect((await page.goto(address))?.status(), address).toBe(200);
    for (const fold of await page.locator("main details:not(.menu)").all()) await fold.evaluate((one) => ((one as HTMLDetailsElement).open = true));
    // A list has the same dialog for each of its rows.
    const dialogs = (await page.locator("main dialog[id]").evaluateAll((all) => all.map((one) => one.id))).slice(0, 4);
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      wrong.push(...(await faults(page, "main")));
      if (width !== 1440 && width !== 375) continue;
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
  }
  expect(wrong).toEqual([]);
}

test("the lists, and the pages where something begins", async ({ page }) => {
  await openFolder(page.request, unique(HARD.slice(0, 150)), HARD);
  await look(page, [
    "/cases",
    "/cases?q=nada-de-nada",
    "/review-queue?de=all",
    "/review-queue?q=nada-de-nada",
    "/drafts",
    "/identity",
    "/identity?estado=disputed",
    "/lifecycle",
    "/lifecycle/cerrar",
    "/policies",
    "/policies/nueva",
    "/cases/nuevo",
    "/cases/nuevo?tipo=market",
    "/search",
    "/search?q=papel",
    "/search?q=nada-de-nada",
  ]);
});

test("a counterparty with a policy, a review, tasks, notes, a decision and its record", async ({ page }) => {
  const policy = unique(`Política ${HARD}`.slice(0, 150));
  const address = await publishPolicy(page, policy);
  const path = await openCounterparty(page, unique(`Contraparte ${HARD}`.slice(0, 150)));
  await applyPolicy(page, path, policy);
  await reviewList(page, "Lista OFAC SDN", "Coincidencia descartada");

  await page.goto(`${path}/tareas`);
  for (const task of [`Pedir ${HARD}`.slice(0, 180), "Revisar las referencias"]) {
    await page.getByLabel("Qué hay que hacer").fill(task);
    await page.getByLabel("Fecha límite").fill(day(3));
    await press(page, "Agregar tarea");
    await said(page, "Tarea agregada");
  }
  const close = await unfold(page, "Cerrar esta tarea");
  await close.getByLabel("Qué lo demuestra").fill(HARD);
  await press(close, "Cerrar tarea");
  await said(page, "Tarea cerrada");
  await page.goto(path);
  await page.getByLabel("Agregar una nota").fill(`${HARD}\nOtra línea`);
  await press(page, "Guardar nota");
  await said(page, "Nota guardada");
  await expect(section(page, "Notas")).toContainText(MARKS);
  await decide(page, path, "Falta información", HARD);
  await said(page, "Decisión guardada");

  await page.goto(`/lifecycle/${idOf(path)}`);
  await press(page, "Ordenar que se conserve");
  await page.getByRole("dialog").getByLabel("Por qué no se puede borrar").fill(HARD);
  await press(page.getByRole("dialog"), "Ordenar que se conserve");
  await expect(section(page, "Órdenes de conservar")).toContainText(MARKS);

  await look(page, [
    path,
    `${path}/verificaciones`,
    `${path}/relaciones`,
    `${path}/evidencia`,
    `${path}/tareas`,
    `${path}/decision`,
    `${path}/historial`,
    `${path}/historial/2`,
    `/lifecycle/${idOf(path)}`,
    `/identity?case_id=${idOf(path)}`,
    address,
    `${address}/editar`,
  ]);
});

test("a purchase with its analysis, a comparison of suppliers and a folder with notes", async ({ page }) => {
  const { path: bare } = await savePurchases(page.request, unique("Compras sin analizar"));
  const { path } = await savePurchases(page.request, unique("Compras para analizar"));
  await page.goto(path);
  await page.getByLabel("Qué quieres decidir").fill(HARD);
  await page.getByLabel("Qué ofreces").fill(HARD);
  await press(page, "Empezar el análisis");
  await said(page, "Análisis empezado");
  const form = await unfold(page, "Evaluar con una cita");
  await form.getByLabel("Compra", { exact: true }).selectOption({ index: 1 });
  await form.getByLabel("Qué piden").fill(HARD);
  await form.getByLabel("Copia el fragmento que lo dice").fill("Esto no lo dice nadie");
  await form.getByRole("radio", { name: "Sí, con soporte" }).check();
  await form.getByLabel("Por qué").fill(HARD);
  await press(form, "Guardar evaluación");
  await expect(page.getByRole("alert").first()).toContainText("Ese fragmento no está");

  const list = await openShortlist(page, unique(`Comparación ${HARD}`.slice(0, 150)));
  await page.goto(`${list}/verificaciones`);
  await writeRules(page, HARD.slice(0, 200));
  await verify(page, HARD, HARD);
  const folder = await openFolder(page.request, unique("Carpeta con notas"), HARD);
  await look(page, [
    bare,
    `${bare}/opportunity`,
    path,
    `${path}/opportunity`,
    `${path}/evidencia`,
    `${path}/verificaciones`,
    `${path}/decision`,
    list,
    `${list}/shortlist`,
    `${list}/evidencia`,
    `${list}/verificaciones`,
    `${list}/decision`,
    `${list}/historial`,
    `/cases/${folder}`,
  ]);
});

test("whoever saves something on a phone sees what they saved", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const policy = unique("Política desde el teléfono");
  await publishPolicy(page, policy);
  const path = await openCounterparty(page, unique("Caso desde el teléfono"));
  await applyPolicy(page, path, policy);
  await press(page, "Consultar listas oficiales");
  await said(page, "Listas consultadas");
  for (const [list, conclusion] of [["Lista OFAC SDN", "Aceptada"], ["Consejo de Seguridad", "Coincidencia descartada"]] as const) {
    await reviewList(page, list, conclusion);
    await said(page, "Revisión guardada");
    await expect((await unfold(page, list)).locator("> summary")).toBeInViewport({ ratio: 1 });
  }

  await page.goto(`${path}/tareas`);
  const task = page.getByRole("heading", { name: "Pedir el certificado" });
  await page.getByLabel("Qué hay que hacer").fill("Pedir el certificado");
  await press(page, "Agregar tarea");
  await said(page, "Tarea agregada");
  await expect(task).toBeInViewport();
  const close = await unfold(page, "Cerrar esta tarea");
  await close.getByLabel("Qué lo demuestra").fill("Radicado 1234");
  await press(close, "Cerrar tarea");
  await said(page, "Tarea cerrada");
  await expect(task).toBeInViewport();
  await expect(page.getByText("Radicado 1234")).toBeInViewport();

  await decide(page, path, "Rechazada", "No entregó el certificado.");
  await said(page, "Decisión guardada");
  await expect(page.getByRole("heading", { name: "Decisión actual" })).toBeInViewport();
  // Coming back from another page returns to where they were, not to what they saved.
  await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
  const left = await page.evaluate(() => Math.round(scrollY));
  await page.goto(`${path}/tareas`);
  await page.goBack();
  await expect.poll(() => page.evaluate(() => Math.round(scrollY))).toBe(left);
});

test("a form that was refused says why to everyone", async ({ page }) => {
  await page.goto("/policies/nueva");
  await press(page, "Guardar borrador");
  await expect(page.getByLabel("Nombre")).toBeFocused();
  await expect(page.getByRole("alert").first()).toHaveText("Completa este campo.");
  for (const width of [1440, 375]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await faults(page, "main")).toEqual([]);
  }
});

test("the search box with its results", async ({ page }) => {
  await openFolder(page.request, unique("Caso para el buscador"));
  await page.goto("/cases");
  for (const width of [1440, 768, 375]) {
    await page.setViewportSize({ width, height: 900 });
    await page.getByRole("combobox", { name: "Buscar en Traza" }).fill("caso");
    await expect(page.getByRole("listbox", { name: "Resultados" })).toBeVisible();
    await page.keyboard.press("ArrowDown");
    expect(await faults(page, ".omni")).toEqual([]);
    await page.keyboard.press("Escape");
  }
});

test("what someone who only reads sees", async ({ page, browser }) => {
  const reader = await person(browser, "usr_vera");
  test.skip(!reader, "this server has nobody who only reads");
  const path = await openCounterparty(page, unique("Caso para leer"));
  await decide(page, path, "Falta información", "Falta el certificado.");
  await said(page, "Decisión guardada");
  await look(reader!, [
    "/cases",
    "/review-queue?de=all",
    "/identity",
    "/policies",
    path,
    `${path}/verificaciones`,
    `${path}/relaciones`,
    `${path}/evidencia`,
    `${path}/tareas`,
    `${path}/decision`,
    `${path}/historial`,
  ]);
});

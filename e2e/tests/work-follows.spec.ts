/** What a team follows, in the demonstration, where it already began. */
import { expect, test, type Browser, type Page } from "@playwright/test";
import { button, heading, look, note } from "./access.steps.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

/** Opens Traza as somebody of the team of the demonstration, in their own browser. */
async function as(browser: Browser, id: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto("/");
  await page.context().addCookies([{ name: "traza-persona", value: id, url: page.url() }]);
  return page;
}

const list = (page: Page) => page.getByRole("region", { name: "Lo que se sigue" });
const row = (page: Page, name: string) => list(page).getByRole("row").filter({ hasText: name });
const TABS = ["Resumen", "Novedades", "Lo que sigues"];
const tabs = (page: Page) => page.getByRole("navigation", { name: "Seguimiento" }).getByRole("link");

test("las novedades están al abrir Traza y llevan a lo que cambió", async ({ page }) => {
  await page.goto("/");
  await expect(heading(page, "Novedades de lo que sigues")).toBeVisible();
  const contract = page.getByRole("listitem").filter({ hasText: "Contrato EJ-009-2026" });
  await expect(contract).toContainText("Cambió el valor, de $ 40.700.000 a $ 44.800.000");
  await look(page);
  await page.getByRole("link", { name: "Ver todas" }).first().click();
  await expect(heading(page, "Novedades")).toBeVisible();
  await expect(page.getByRole("main").locator("section h2")).toHaveText([
    "Alcaldía de Ejemplo",
    "Contrato EJ-009-2026",
    "Procesos abiertos de papelería",
    "Suministros Andinos de Muestra SAS",
    "Gasto de Medellín, Antioquia",
  ]);
  await look(page);
  await page.getByRole("link", { name: "Contrato EJ-009-2026" }).click();
  await expect(page.locator("dl > div").filter({ hasText: "Quién lo sigue" })).toContainText("Tú y Ana Cárdenas");
  await expect(page.getByRole("listitem").filter({ hasText: "Cambió el valor" })).toContainText("Antes $ 40.700.000");
  await look(page);
  await page.getByRole("link", { name: "Abrir el contrato" }).click();
  await expect(page).toHaveURL(/\/contratos\/CO1\.PCCNTR\.99010009$/);
  await page.getByRole("link", { name: "Siguiendo", exact: true }).click();
  await expect(heading(page, "Contrato EJ-009-2026")).toBeVisible();
});

test("cada página ofrece seguir lo suyo y lo recuerda", async ({ browser }) => {
  const page = await as(browser, "usr_vera");
  const things = [
    ["/customers/709000202", "Seguir", "Hospital San Ejemplo ESE"],
    ["/suppliers/999000105", "Seguir", "Café Monte Verde SAS"],
    ["/contratos/CO1.PCCNTR.99010034", "Seguir", "Contrato EJ-034-2026"],
    ["/customers?q=aseo&etapa=planes", "Seguir esta búsqueda", "Planes de compra de aseo"],
    ["/markets/11001", "Seguir su gasto", "Gasto de Bogotá"],
    ["/markets/05756/dinero", "Seguir su gasto", "Gasto de Sonsón, Antioquia"],
  ] as const;
  for (const [path, press] of things) {
    await page.goto(path);
    await button(page, press).click();
    await expect(note(page, "Ya lo sigues. Lo que cambie aparece en Seguimiento.")).toBeVisible();
    await expect(page).toHaveURL(path);
    await expect(page.getByRole("link", { name: press.replace("Seguir", "Siguiendo"), exact: true })).toBeVisible();
  }
  await page.goto("/work/siguiendo");
  // Each one is looked at right away, which also says how it is called.
  await expect(list(page).getByText("Mirando ahora")).toHaveCount(0, { timeout: 40_000 });
  for (const [, , name] of things) await expect(row(page, name), name).toContainText("Tú");
  await look(page);

  await page.getByLabel("Buscar", { exact: true }).fill("ASEO");
  await expect(list(page).getByRole("row")).toHaveCount(2);
  await expect(row(page, "Planes de compra de aseo")).toBeVisible();
  await page.getByLabel("Buscar", { exact: true }).fill("ferrocarril");
  await expect(page.getByText("Nada coincide con «ferrocarril».")).toBeVisible();

  // The same search written in another way is the same thing.
  await page.goto("/customers?etapa=planes&q=Aseo&orden=pronto");
  await page.getByRole("link", { name: "Siguiendo esta búsqueda" }).click();
  await expect(heading(page, "Planes de compra de aseo")).toBeVisible();
  await page.getByRole("link", { name: "Abrir la búsqueda" }).click();
  await expect(page).toHaveURL(/\/customers\?.*etapa=planes/);
});

test("dejar de seguir borra las novedades cuando nadie más lo sigue", async ({ browser }) => {
  const page = await as(browser, "usr_ramiro");
  await page.goto("/customers/709000206");
  await button(page, "Seguir").click();
  await page.getByRole("link", { name: "Siguiendo", exact: true }).click();
  await expect(page.getByText("Traza lo está mirando por primera vez")).toBeHidden({ timeout: 40_000 });
  const own = page.url();
  // With nothing to lose, one press is enough.
  await button(page, "Dejar de seguir").click();
  await expect(note(page, "Dejaste de seguir «Empresa de Acueducto de Ejemplo ESP».")).toBeVisible();
  expect((await page.goto(own))?.status()).toBe(404);
  await expect(note(page, "Eso ya no lo sigue nadie o no tienes acceso.")).toBeVisible();

  // What the team follows can be joined, and leaving it takes nothing from the others.
  await page.goto("/work/siguiendo?ver=equipo");
  await row(page, "Alcaldía de Ejemplo").getByRole("link").click();
  await button(page, "Seguir").click();
  await expect(page.locator("dl > div").filter({ hasText: "Quién lo sigue" })).toContainText("Tú y 2 más");
  await button(page, "Dejar de seguir").click();
  await expect(note(page, "Dejaste de seguir «Alcaldía de Ejemplo».")).toBeVisible();
  await page.goto("/work/siguiendo?ver=equipo");
  await expect(row(page, "Alcaldía de Ejemplo")).toBeVisible();
  await expect(row(page, "Alcaldía de Ejemplo")).not.toContainText("Tú");
});

test("quien está solo confirma antes de perder las novedades", async ({ page }) => {
  await page.goto("/work/siguiendo");
  await row(page, "Suministros Andinos").getByRole("link").click();
  await button(page, "Dejar de seguir").click();
  const dialog = page.getByRole("dialog", { name: "Dejar de seguir" });
  await expect(dialog).toContainText("Nadie más del equipo lo sigue, así que sus novedades se borran.");
  await look(page);
  await dialog.getByRole("button", { name: "Cerrar" }).click();
  await expect(dialog).toBeHidden();
  await button(page, "Dejar de seguir").click();
  await dialog.getByRole("button", { name: "Dejar de seguir y borrarlas" }).click();
  await expect(note(page, "Dejaste de seguir «Suministros Andinos de Muestra SAS».")).toBeVisible();
  await expect(row(page, "Suministros Andinos")).toHaveCount(0);
  // It can be followed again, and then nothing is new.
  await page.goto("/suppliers/999000103");
  await button(page, "Seguir").click();
  await page.getByRole("link", { name: "Siguiendo", exact: true }).click();
  await expect(page.getByText("Nada nuevo desde que se sigue.")).toBeVisible({ timeout: 40_000 });
});

test("cada persona ve las partes de Seguimiento que su rol abre", async ({ browser }) => {
  const ana = await as(browser, "usr_ana");
  await ana.goto("/work/siguiendo");
  await expect(row(ana, "Alcaldía de Ejemplo")).toBeVisible();
  await expect(row(ana, "Gasto de Medellín, Antioquia")).toHaveCount(0);
  await ana.getByRole("link", { name: "Lo de todo el equipo" }).click();
  await expect(row(ana, "Gasto de Medellín, Antioquia")).not.toContainText("Tú");
  await expect(tabs(ana)).toHaveText([...TABS, "Cambios", "Empresas vigiladas", "Revisiones", "Portafolios"]);

  // Whoever cannot open cases follows public data all the same.
  const julia = await as(browser, "usr_julia");
  await julia.goto("/work");
  await expect(tabs(julia)).toHaveText(TABS);
  await look(julia);
  await julia.goto("/work/novedades");
  await expect(heading(julia, "Todavía no hay novedades")).toBeVisible();
  await look(julia);
  await julia.goto("/work/siguiendo");
  await expect(julia.getByText("Todavía no sigues nada. Mira lo que sigue el equipo o empieza con algo tuyo.")).toBeVisible();
  await look(julia);
});

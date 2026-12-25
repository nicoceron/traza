/** What the specs of the work that repeats share. */
import { expect, type Locator, type Page } from "@playwright/test";
import { applyPolicy, bring, createList, openCase, pathOf, press, publishPolicy, title, unfold, unique } from "./reports.js";

export * from "./reports.js";

/** Writes companies as a person would and opens what Traza would do with each one. */
export async function write(page: Page, companies: string[], name = "") {
  await page.goto("/work/lotes/nuevo");
  await page.getByRole("textbox", { name: "Empresas" }).fill(companies.join("\n"));
  if (name) {
    await unfold(page, "Nombre de la revisión y datos de los casos nuevos");
    await page.getByLabel("Nombre de la revisión").fill(name);
  }
  await press(page, "Ver qué pasaría con cada una");
  await expect(title(page)).toHaveText("Revisa antes de empezar");
}

/** Reviews companies and waits until the lists answered for all of them. Returns its address. */
export async function review(page: Page, companies: string[], name = unique("Revisión")): Promise<string> {
  await write(page, companies, name);
  // When somebody else opens a case for one of them meanwhile, Traza shows what changed and waits for a second press.
  await expect(async () => {
    if ((await title(page).textContent()) !== name) await page.getByRole("button", { name: /^Revisar \d+ empresas?$/ }).click();
    await expect(title(page)).toHaveText(name, { timeout: 4_000 });
  }).toPass({ timeout: 40_000 });
  await finished(page);
  return pathOf(page);
}

/** A review that ended says its answer instead of how far it is. */
export const finished = (page: Page) => expect(page.locator("#lote .big").first()).not.toContainText(/Van|Faltan/, { timeout: 60_000 });

/** What the lists say of a company in a table of companies. */
export const line = (page: Page, company: string | RegExp): Locator => page.getByRole("row").filter({ hasText: company }).first();

/** A case about a company that Traza watches. Returns the address of the watch. */
export async function watched(page: Page, name: string, company?: string): Promise<{ path: string; watch: string }> {
  const path = await openCase(page.request, { title: name, ...(company ? { name: company } : {}) });
  return { path, watch: await follow(page, path) };
}

/** What the policy of `listed` calls its only list. */
export const LIST = "Empresas que ya incumplieron";

/** A case whose only rule is a private list where its company is not yet. `enter` puts it there. */
export async function listed(page: Page) {
  const rows = [
    ["NIT", "Nombre", "Otros nombres", "Categoría", "Nota", "Referencia"],
    [999000104, "Construcciones Río Claro SAS", "", "Obra sin terminar", "", ""],
  ];
  const list = await createList(page, unique("Incumplidos"));
  await bring(page, list, rows);
  const policy = unique("Política de incumplidos");
  await publishPolicy(page, policy, list);
  const name = unique("Papelería de la sede");
  const path = await openCase(page.request, { title: name });
  await applyPolicy(page, path, policy);
  const enter = () => bring(page, list, [...rows, [999000101, "Papeles del Llano SAS", "", "Entregas tarde", "", ""]]);
  return { path, name, enter };
}

/** Watches the company of a case from its checks. */
export async function follow(page: Page, path: string): Promise<string> {
  await page.goto(`${path}/verificaciones`);
  await press(page, "Vigilar esta empresa");
  await page.getByRole("link", { name: "Ver cómo se vigila" }).click();
  await read(page);
  return pathOf(page);
}

/** Waits until the last reading of a watch ended. */
export async function read(page: Page) {
  const state = page.locator("#vigilancia dl").first();
  await expect(page.getByText("Leyendo las listas.")).toHaveCount(0, { timeout: 45_000 });
  await expect(state).toContainText(/Al día|No pudo leer/, { timeout: 45_000 });
}

/** Reads the lists of a watch again without waiting for its hour. */
export async function readNow(page: Page, watch: string) {
  await page.goto(watch);
  const readings = page.locator("details.more", { hasText: /lectura/ }).locator("tbody tr");
  const before = await readings.count();
  await press(page, "Leer ahora");
  // The page looks for the result by itself while the lists are read.
  await expect.poll(() => readings.count(), { timeout: 45_000 }).toBeGreaterThan(before);
  await read(page);
}

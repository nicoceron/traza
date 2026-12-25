/** Steps that the specs about people and access share, in the words of the pages. */
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

export const unique = () => Math.random().toString(36).slice(2, 8);
export const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
export const heading = (page: Page, name: string) => page.getByRole("heading", { name, exact: true });
export const note = (page: Page, text: string) => page.getByText(text).first();
/** The name of a role is followed by what it allows, which can mention another role. */
export const role = (page: Page, name: string) => page.getByRole("radio", { name: new RegExp(`^${name}`) });
/** Someone in a list of the team page. */
export const person = (page: Page, name: string) =>
  page.getByRole("listitem").filter({ has: page.getByRole("heading", { name }) });

/** Opens the page of someone, who may have lost their access. */
export async function openPerson(page: Page, name: string) {
  await page.goto("/team");
  const gone = page.getByText("Personas sin acceso");
  if (await gone.isVisible()) await gone.click();
  await page.getByRole("link", { name }).click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

/** Takes someone's access away from their own page. */
export async function takeAway(page: Page, name: string) {
  await button(page, "Quitar el acceso").click();
  const dialog = page.getByRole("dialog", { name: `Quitar el acceso a ${name}` });
  await dialog.getByRole("button", { name: "Quitar el acceso" }).click();
}

/** Creates a key and returns it. It is on the page only this time. */
export async function createKey(page: Page, program: string, permissions: string[]): Promise<string> {
  await page.goto("/integrations/nueva");
  await page.getByLabel("Para qué programa es").fill(program);
  for (const name of permissions) await page.getByRole("checkbox", { name }).check();
  await page.getByLabel("Por qué la creas").fill("Conciliar los casos con contabilidad");
  await button(page, "Crear la clave").click();
  await expect(heading(page, `Clave de ${program}`)).toBeVisible();
  return page.getByLabel("Clave de acceso").inputValue();
}

/** The page can be understood without seeing it and fits every screen. */
export async function look(page: Page) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.map(({ id, nodes }) => `${id} ${nodes[0].html}`), page.url()).toEqual([]);
  const before = page.viewportSize() ?? { width: 1280, height: 720 };
  for (const width of [1440, 1024, 768, 375]) {
    await page.setViewportSize({ width, height: 900 });
    const extra = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(extra, `${page.url()} at ${width}`).toBeLessThanOrEqual(0);
  }
  await page.setViewportSize(before);
}

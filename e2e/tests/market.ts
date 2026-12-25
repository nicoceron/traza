/** What the specs of buyers, suppliers and official lists share. */
import { AxeBuilder } from "@axe-core/playwright";
import { expect, type Locator, type Page } from "@playwright/test";

let used = 0;
/** A name nobody else writes, because every spec works on the same data. */
export function unique(title: string): string {
  used += 1;
  return `${title} ${Date.now().toString(36)}${process.pid.toString(36)}${used}`;
}

export const title = (page: Page) => page.getByRole("heading", { level: 1 });

/** The paragraph that answers the page in a few words. */
export const answer = (page: Page) => page.locator("main .lead").first();

/** One of the big figures at the top of a page, by what it counts. */
export const figure = (page: Page, counts: string) => page.locator("dl.figures > div").filter({ hasText: counts }).locator("dd");

export async function press(root: Page | Locator, name: string) {
  await root.getByRole("button", { name, exact: true }).click();
}

/** Types in a search field and sends it with the keyboard. */
export async function search(page: Page, field: string, text: string) {
  await page.getByLabel(field, { exact: true }).fill(text);
  await page.getByLabel(field, { exact: true }).press("Enter");
}

/** Opens a folded part of the page and returns it. */
export async function unfold(root: Page | Locator, name: string | RegExp): Promise<Locator> {
  const page = "page" in root ? root.page() : root;
  const part = root.locator("details", { has: page.locator("> summary", { hasText: name }) }).last();
  await part.waitFor();
  if (!(await part.evaluate((element) => (element as HTMLDetailsElement).open))) await part.locator("> summary").click();
  return part;
}

/** Reads the message that confirms what was just done and closes it, so it is not taken for the next one. */
export async function said(page: Page, text: string) {
  const message = page.getByRole("status").filter({ hasText: text }).first();
  await expect(message).toBeVisible();
  await press(message, "Cerrar");
}

/** Pesos written in full, or `null` where the source gives no value. */
function pesos(text: string): number | null {
  const found = /\$\s([\d.]+)/.exec(text);
  return found ? Number(found[1]!.replaceAll(".", "")) : null;
}

/** The records that a table lists and the pesos of its last column. */
export async function listed(table: Locator) {
  const amounts = (await table.locator("tbody td:last-child").allInnerTexts()).map(pesos);
  const known = amounts.filter((amount) => amount !== null);
  return { count: amounts.length, unknown: amounts.length - known.length, total: known.reduce((sum, amount) => sum + amount, 0) };
}

/** An exact amount as the pages shorten it: `$ 72,4 millones`. */
export function short(amount: number): string {
  const millions = amount / 1_000_000;
  const digits = millions < 100 ? 1 : 0;
  return `$ ${new Intl.NumberFormat("es-CO", { maximumFractionDigits: digits }).format(millions)} millones`;
}

/** Fails when the page is wider than the window, which forces people to scroll sideways. */
export async function fits(page: Page) {
  const extra = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(extra, `${page.url()} is ${extra} pixels too wide`).toBeLessThanOrEqual(0);
}

/** Fails with what a person who uses a screen reader or a keyboard could not do. */
export async function accessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  const found = violations.map(({ id, nodes }) => `${id}: ${nodes.map((node) => node.target.join(" ")).join(", ")}`);
  expect(found, page.url()).toEqual([]);
}

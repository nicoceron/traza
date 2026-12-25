/**
 * What the specs of places, surveys and scenarios share: the published figures, read straight
 * from their files so that each one is checked a second time, and the steps a person repeats.
 */
import { readFileSync } from "node:fs";
import { gunzipSync, zstdDecompressSync } from "node:zlib";
import AxeBuilder from "@axe-core/playwright";
import { expect, test as base, type APIRequestContext, type Browser, type Locator, type Page } from "@playwright/test";

const crate = (file: string) => readFileSync(new URL(`../../crates/territory/${file}`, import.meta.url));

type Year = { period: string };
type Department = {
  name: string;
  population: (Year & { total_population: number })[];
  gdp: (Year & { current_price_cop_billions: number; current_price_per_capita_cop: number })[];
  /** The DANE does not measure it in nine departments. */
  poverty?: (Year & { monetary_poverty_percent: number })[];
};
/** What the DANE published about each department. */
export const DEPARTMENTS = (
  JSON.parse(gunzipSync(crate("data/dane-2026-09-04.json.gz")).toString("utf8")) as { departments: Record<string, Department> }
).departments;

/** The figure of a year. */
export const of = <T extends Year>(series: T[], year: number): T => {
  const found = series.find(({ period }) => period.startsWith(String(year)));
  if (!found) throw new Error(`the DANE published nothing for ${year}`);
  return found;
};

export type Figure = {
  indicator_id: string;
  geographic_scope: string | null;
  label: string;
  value: number;
  cohort: { label: string } | null;
  geography: { label: string } | null;
  confidence_interval: { lower: number; upper: number } | null;
};
/** Every survey figure the DANE published and Traza shows. */
export const figures = () =>
  zstdDecompressSync(crate("data/estimates.jsonl.zst")).toString("utf8").trim().split("\n").map((line) => JSON.parse(line) as Figure);

export type Crop = Record<
  "c_digo_dane_departamento" | "cultivo" | "estado_f_sico_del_cultivo" | "ciclo_del_cultivo" | "a_o" | "producci_n" | "rea_cosechada",
  string
>;
export type Provider = Record<"codigo_rnt" | "ano" | "cod_dpto" | "categoria" | "estado_rnt", string>;
/** Every made-up row of a table, as its file has it. */
export const crops = () => (JSON.parse(crate("sample/crops.json").toString("utf8")) as { rows: Crop[] }).rows;
export const providers = () => (JSON.parse(crate("sample/tourism.json").toString("utf8")) as { rows: Provider[] }).rows;

/** `6963990` as people write it in Colombia. */
export const written = (value: number, decimals = 0) =>
  value.toLocaleString("es-CO", { maximumFractionDigits: decimals, useGrouping: true });

let used = 0;
/** Words nobody else writes, because every spec works on the same data. */
export function unique(text: string): string {
  used += 1;
  return `${text} ${Date.now().toString(36)}${process.pid.toString(36)}${used}`;
}
export const key = () => unique("territorio").replaceAll(" ", "-");

/** A page that never leaves Traza and never breaks. */
export const test = base.extend({
  page: async ({ page, baseURL }, use) => {
    const wrong: string[] = [];
    page.on("request", (request) => {
      const { origin, protocol } = new URL(request.url());
      if (protocol.startsWith("http") && origin !== new URL(baseURL!).origin) wrong.push(`asked ${origin}`);
    });
    page.on("pageerror", (error) => wrong.push(error.message));
    await use(page);
    expect(wrong).toEqual([]);
  },
});

export const main = (page: Page) => page.getByRole("main");
export const title = (page: Page, name: string | RegExp) => page.getByRole("heading", { level: 1, name, exact: true });
export const button = (root: Page | Locator, name: string) => root.getByRole("button", { name, exact: true });
export const link = (root: Page | Locator, name: string | RegExp) => root.getByRole("link", { name, exact: true });

/** The part of the page under a heading. */
export const section = (page: Page, name: string | RegExp) =>
  main(page).locator("section").filter({ has: page.getByRole("heading", { name, exact: true }) }).last();

/** A row of a table, by what its first cell says. */
export const row = (root: Page | Locator, name: string | RegExp) =>
  root.getByRole("row").filter({ has: ("page" in root ? root.page() : root).locator("td:first-child").filter({ hasText: name }) });

/** Reads the message that confirms what was just done and closes it, so nobody takes it for the next one. */
export async function said(page: Page, text: string) {
  const message = page.getByRole("status").filter({ hasText: text }).first();
  await expect(message).toBeVisible();
  await button(message, "Cerrar").click();
}

/** Someone who can only read, or `null` where this server has nobody like that. */
export async function reader(browser: Browser): Promise<Page | null> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto("/cases");
  await context.addCookies([{ name: "traza-persona", value: "usr_vera", url: page.url() }]);
  await page.goto("/cases");
  if ((await page.locator("header details.menu strong").first().textContent()) === "Vera Quintana") return page;
  await context.close();
  return null;
}

/** Opens a market case, as an integration does, and returns its identifier and its version. */
export async function openCase(request: APIRequestContext, name: string) {
  const reply = await request.post("/v1/workflows", {
    headers: { "Idempotency-Key": key() },
    data: {
      kind: "market",
      title: name,
      content: {
        owner: "usr_local",
        scope: { question: "¿Dónde abrimos primero?", geography: "Colombia", as_of: "2026-12-01" },
      },
    },
  });
  expect(reply.status(), await reply.text()).toBe(201);
  return (await reply.json()) as { case_id: string; revision: number };
}

/** The page can be understood without seeing it and fits every screen. */
export async function look(page: Page) {
  // The bar on top belongs to every page and has its own specs.
  const { violations } = await new AxeBuilder({ page }).exclude("header.bar").analyze();
  expect(violations.map(({ id, nodes }) => `${id} ${nodes[0]?.html}`), page.url()).toEqual([]);
  const before = page.viewportSize() ?? { width: 1280, height: 720 };
  for (const width of [1440, 1024, 768, 375]) {
    await page.setViewportSize({ width, height: 900 });
    const extra = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(extra, `${page.url()} at ${width}`).toBeLessThanOrEqual(0);
  }
  await page.setViewportSize(before);
}

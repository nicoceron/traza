/** What the specs of investigations share. */
import { expect, type Locator, type Page } from "@playwright/test";
import { pathOf, press, title } from "./reports.js";

export * from "./reports.js";
export { look } from "./access.steps.js";

/** A question whose answer is the same wherever the invented data is. */
export const CLEANING = "¿Quién contrata servicios de aseo en Antioquia en 2025?";
/** The parts of its plan, as each one is named. */
export const PLANS = "Planes de compra de 2025 con «aseo»";
export const PROCESSES = "Procesos de compra de 2025 con «aseo» en Antioquia";
export const CONTRACTS = "Contratos de 2025 con «aseo» en Antioquia";
export const METHODS = "Cómo contratan las entidades de Antioquia";
export const SECTORS = "Qué sectores del Estado contratan en Antioquia";

export const main = (page: Page) => page.locator("main");
export const lines = (part: Locator) => part.getByRole("listitem");

/** Writes a question where a person would and opens what Traza would ask for it. */
export async function propose(page: Page, question: string) {
  await page.goto("/investigations");
  await page.getByRole("searchbox", { name: "¿Qué quieres saber?" }).fill(question);
  await press(page, "Preparar el plan");
  await expect(title(page)).toHaveText("Nueva investigación");
}

/** Approves the plan of the page and waits for every answer. Returns the address of the investigation. */
export async function approve(page: Page): Promise<string> {
  await press(page, "Aprobar y empezar");
  await page.waitForURL(/\/investigations\/investigation_[\w-]+$/);
  await ended(page);
  return pathOf(page);
}

export async function investigate(page: Page, question: string): Promise<string> {
  await propose(page, question);
  return approve(page);
}

/** How the run of the page goes, in the words of the page. */
export const standing = (page: Page) => page.locator("#investigacion .mark").first();

export async function ended(page: Page, how = /^(Terminada|Terminada con vacíos|Sin resultados|Cancelada)$/) {
  await expect(standing(page)).toHaveText(how, { timeout: 60_000 });
}

/** Opens one of the pages of an investigation from its tabs. */
export async function tab(page: Page, name: "Respuestas" | "Registros" | "Plan") {
  const tabs = page.getByRole("navigation", { name: "Partes de la investigación" });
  await tabs.getByRole("link", { name: new RegExp(`^${name}`) }).click();
  await expect(tabs.locator("[aria-current]")).toHaveText(new RegExp(`^${name}`));
}

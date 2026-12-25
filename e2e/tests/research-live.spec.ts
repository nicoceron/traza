/** Investigations when the sources take long or do not answer. This computer plays the portal. */
import { expect, test, type Page } from "@playwright/test";
import { Portal } from "../support/portal.js";
import { folder, open, type Program } from "../support/program.js";
import { CLEANING, ended, lines, look, main, press, propose, section, standing, tab } from "./research.js";

test.describe.configure({ timeout: 180_000 });

let place: Awaited<ReturnType<typeof folder>>;
let portal: Portal;
let traza: Program | undefined;
let page: Page;

test.beforeEach(async ({ browser }) => {
  place = await folder();
  portal = await new Portal().open();
  for (const table of await Portal.samples()) portal.publish(table);
  traza = await open(place.path, ["--puerto", "0"], { TRAZA_REROUTE: portal.reroute });
  page = await (await browser.newContext({ baseURL: traza.origin })).newPage();
  await page.goto("/datos");
  await page.getByRole("radio", { name: /^Datos en vivo/ }).check();
  await press(page, "Usar estos datos");
  await expect(page.getByRole("banner").getByText("Datos en vivo")).toBeVisible();
});
test.afterEach(async () => {
  await traza?.stop();
  traza = undefined;
  await portal.close();
  await place.remove();
});

const steps = (state: string) => main(page).locator("section .mark").filter({ hasText: new RegExp(`^${state}$`) });

test("a run can be stopped halfway, and going on asks only for what was missing", async () => {
  portal.slow(1200);
  await propose(page, CLEANING);
  await press(page, "Aprobar y empezar");
  await expect(standing(page)).toHaveText("En curso", { timeout: 20_000 });
  await expect(steps("Consultando").first()).toBeVisible();
  await expect(steps("En espera").first()).toBeVisible();
  await look(page);
  await press(page, "Cancelar");
  await ended(page, /^Cancelada$/);
  await expect(main(page)).toContainText("Alguien canceló la investigación antes de llegar a este paso.");
  const asked = portal.asked.length;

  // Nothing goes on by itself once somebody stopped it.
  await page.waitForTimeout(6_000);
  expect(portal.asked.length).toBe(asked);
  portal.slow(0);
  await press(page, "Repetir lo que faltó");
  await ended(page, /^Terminada$/);
  await expect(main(page)).toContainText("SECOP II tiene 4 contratos de 2025 con «aseo» en Antioquia.");
  await expect(main(page)).not.toContainText("son de ejemplo");
  await tab(page, "Plan");
  await main(page).getByText("Qué pasó en esta consulta").click();
  const history = main(page).locator(".history");
  await expect(history).toContainText("Se canceló");
  await expect(history).toContainText("Se retomó");
});

test("a run goes on where it was when Traza opens again", async ({ browser }) => {
  portal.slow(900);
  await propose(page, CLEANING);
  await press(page, "Aprobar y empezar");
  await expect(standing(page)).toHaveText("En curso", { timeout: 20_000 });
  const path = new URL(page.url()).pathname;
  await traza?.stop();
  portal.slow(0);
  traza = await open(place.path, ["--puerto", "0"], { TRAZA_REROUTE: portal.reroute });
  page = await (await browser.newContext({ baseURL: traza.origin })).newPage();
  await page.goto(path);
  await expect(standing(page)).toHaveText(/^(En curso|Por empezar|Terminada)$/);
  await expect(lines(section(page, "¿Qué contratos firmados en 2025 en Antioquia mencionan «aseo»?")).first()).toContainText("4 contratos", { timeout: 60_000 });
});

test("a source that does not answer leaves its part without an answer and the rest stands", async () => {
  await propose(page, CLEANING);
  portal.fail("jbjy-vk9h");
  await press(page, "Aprobar y empezar");
  await ended(page, /^Terminada con vacíos$/);
  await expect(main(page)).toContainText("SECOP II tiene 4 procesos de 2025 con «aseo» en Antioquia.");
  await expect(section(page, "¿Qué contratos firmados en 2025 en Antioquia mencionan «aseo»?")).toContainText("La fuente no respondió bien.");
  await look(page);
});

test("questions in SQL wait until there are complete tables", async () => {
  await page.goto("/investigations/consulta");
  await expect(main(page)).toContainText("Todavía no hay tablas completas");
  await expect(main(page).getByRole("textbox")).toHaveCount(0);
  await look(page);
  await main(page).getByRole("link", { name: "Ver los datos" }).click();
  await expect(page).toHaveURL(/\/datos$/);
});

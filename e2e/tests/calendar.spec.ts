/** A demonstration opened long after the day its made-up data was written for. */
import { expect, test } from "@playwright/test";
import { now } from "../support/clock.js";
import { folder, open } from "../support/program.js";

/** More than a year later, once every company has renewed its registration again. */
const LATER = 480;

test("a demonstration opened more than a year later still has purchases ahead", async ({ browser }) => {
  test.setTimeout(120_000);
  const place = await folder();
  const back = Number(process.env.TRAZA_DAYS_BACK) - LATER;
  const traza = await open(place.path, ["demo", "--puerto", "0"], { TRAZA_DAYS_BACK: String(back) });
  const context = await browser.newContext({ baseURL: traza.origin });
  const page = await context.newPage();
  const year = now(LATER).getFullYear();

  await page.goto("/customers?q=papel");
  const main = page.getByRole("main");
  await expect(main).toContainText(`desde enero de ${year - 2}`);
  await expect(main).toContainText("deberían volver a comprar en los próximos 6 meses");
  await page.getByRole("link", { name: "Procesos abiertos" }).first().click();
  const processes = page.getByRole("table", { name: "Primero los que cierran antes" });
  await expect(processes.locator("tbody tr").first()).toContainText(new RegExp(`${year}|${year + 1}`));
  await page.getByRole("link", { name: "Planes de compra" }).first().click();
  const plans = page.getByRole("table", { name: "Primero los que empiezan antes" });
  await expect(plans.locator("tbody tr").first()).toContainText(new RegExp(`${year}|${year + 1}`));

  await page.goto("/suppliers/999000101");
  await expect(main).toContainText(`Renovada en ${year}`);
  await expect(main).not.toContainText("No renueva su matrícula");
  await context.close();
  await traza.stop();
  await place.remove();
});

/** Every page of buyers, suppliers and lists, on any screen and for anybody. */
import { expect, test, type Page } from "@playwright/test";
import { accessible, fits, press, title } from "./market.js";

test.describe.configure({ mode: "parallel" });

const PAGES = [
  ["buyers", "/customers"],
  ["buyers of a product", "/customers?q=papel"],
  ["open processes", "/customers?q=papel&etapa=procesos"],
  ["purchase plans", "/customers?q=papel&etapa=planes"],
  ["what companies of an activity sell", "/customers?actividad=4761"],
  ["nobody buys it", "/customers?q=submarinos"],
  ["one buyer", "/customers/709000201?q=papel"],
  ["one buyer without a product", "/customers/709000202"],
  ["how long the entities take to pay", "/customers/pagos"],
  ["the payments of one entity", "/customers/709000201/pagos"],
  ["the payments of an entity with few invoices", "/customers/709000205/pagos"],
  ["contracts that received more money", "/customers/709000201?cambio=dinero"],
  ["one contract", "/contratos/CO1.PCCNTR.99010011"],
  ["a contract that is stopped", "/contratos/CO1.PCCNTR.99010034"],
  ["a contract with a person", "/contratos/CO1.PCCNTR.99010012"],
  ["suppliers", "/suppliers"],
  ["suppliers of a product", "/suppliers?q=papel"],
  ["companies by name", "/suppliers?q=papeles+del+llano"],
  ["companies by activity", "/suppliers?q=4761"],
  ["one company", "/suppliers/999000101"],
  ["one group of companies", "/suppliers/999000107"],
  ["a company with doubtful contracts", "/suppliers/999000110"],
  ["a number nobody has", "/suppliers/999000888"],
  ["official lists", "/screening"],
  ["what the lists say", "/screening?empresa=999000104"],
] as const;

/** Problems that only show in the console of the browser. */
function complaints(page: Page): string[] {
  const found: string[] = [];
  page.on("console", (message) => message.type() === "error" && found.push(message.text()));
  page.on("pageerror", (error) => found.push(error.message));
  return found;
}

for (const [name, address] of PAGES) {
  test(`${name}: it fits any screen and anybody can use it`, async ({ page }) => {
    const found = complaints(page);
    for (const width of [1440, 1024, 768, 375]) {
      await page.setViewportSize({ width, height: width < 700 ? 812 : 900 });
      expect((await page.goto(address))?.status()).toBe(200);
      await expect(title(page)).toBeVisible();
      await fits(page);
      if (width === 1440 || width === 375) await accessible(page);
    }
    expect(found).toEqual([]);
  });
}

test("on a phone somebody goes from what they sell to the process that is open", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/customers");
  await page.getByLabel("Qué vendes").fill("papel");
  await press(page, "Buscar");
  const stage = (name: string) => page.getByRole("navigation", { name: "Momentos de la compra" }).getByRole("link", { name });
  await stage("Planes de compra").click();
  await expect(stage("Planes de compra")).toHaveAttribute("aria-current", "page");
  await expect(stage("Planes de compra")).toBeInViewport({ ratio: 1 });
  await stage("Compradores").click();
  await page.getByRole("link", { name: "Alcaldía de Ejemplo" }).first().click();
  await page.locator("main .lead").getByRole("link", { name: /proceso abierto, cierra el/ }).click();
  await expect(page.getByRole("heading", { name: "Procesos abiertos" })).toBeInViewport();
  await fits(page);
});

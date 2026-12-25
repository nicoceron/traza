/** What happens to a contract after it is signed. */
import { expect, test, type Page } from "@playwright/test";
import { day } from "../support/clock.js";
import { answer, figure, press, said, short, title, unfold, unique } from "./market.js";
import { openCase } from "./reports.js";

test.describe.configure({ mode: "parallel" });

const CITY = "/customers/709000201";
const number = (contract: string) => `CO1.PCCNTR.9901${contract}`;
const story = (page: Page) => page.locator("#historia li");
/** A day as the pages write it: `3 jun 2025`. */
const written = (date: string) => {
  const [year, month, on] = date.split("-");
  return `${Number(on)} ${["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"][Number(month) - 1]} ${year}`;
};
const pesos = (text: string) => Number(text.replace(/[^\d]/g, ""));

test("from the body to what was added to each of its contracts", async ({ page }) => {
  await page.goto(CITY);
  const after = page.locator("#despues");
  await expect(after).toContainText("De sus 12 contratos desde enero de 2024, 1 tuvo más plazo, 3 recibieron más dinero y 1 se suspendió.");
  const contracts = page.locator("#contratos");
  const kinds = [
    { name: "Más plazo", heading: "Contratos con más plazo", count: 1, says: /con (\d+ días más|\d+ días más y)/ },
    { name: "Más dinero", heading: "Contratos con más dinero", count: 3, says: /\$\s[\d.]+ adicionales/ },
    { name: "Suspendidos", heading: "Contratos que se suspendieron", count: 1, says: /Estuvo suspendido del/ },
  ];
  for (const { name, heading, count, says } of kinds) {
    await after.getByRole("link", { name }).click();
    await expect(page.getByRole("heading", { name: heading })).toBeInViewport();
    const rows = contracts.locator("tbody tr");
    await expect(rows).toHaveCount(count);
    for (const row of await rows.all()) await expect(row).toContainText(says);
    await contracts.getByRole("link", { name: "Volver a ver todos" }).click();
    await expect(rows).toHaveCount(12);
  }

  await contracts.getByRole("row").filter({ hasText: "Mantenimiento de la cubierta" }).getByRole("link", { name: "Pagos y cambios" }).click();
  await expect(title(page)).toHaveText("Mantenimiento de la cubierta de la casa de la cultura");
  await expect(answer(page)).toHaveText("Contrato EJ-011-2025 de Alcaldía de Ejemplo con Construcciones Río Claro SAS, firmado el 3 jun 2025.");
  await expect(figure(page, "de plazo añadido")).toHaveText("120 días");
  await expect(figure(page, "terminó")).toHaveText("30 ene 2026");

  // Its days go in order, from the signature to the end.
  const days = await story(page).locator("time").evaluateAll((all) => all.map((one) => one.getAttribute("datetime")!));
  expect(days).toEqual([...days].sort());
  const told = await story(page).allInnerTexts();
  const wanted = [
    /Se firmó/,
    /Presentó garantías por \$\s54\.500\.000/,
    /Empezó/,
    /Se suspendió\s+Suspensión por lluvias/,
    /Se reanudó, 28 días después/,
    /90 días más y \$\s32\.000\.000 adicionales/,
    /30 días más/,
    /Llegó su fecha de fin/,
  ];
  expect(told).toHaveLength(wanted.length);
  for (const [at, what] of wanted.entries()) expect(told[at]).toMatch(what);

  // What was paid adds up to the value of the contract.
  const paid = await page.getByRole("region", { name: "Pagos" }).locator("tbody td:last-child").allInnerTexts();
  const total = paid.map(pesos).reduce((sum, value) => sum + value, 0);
  await expect(figure(page, "valor del contrato")).toHaveText(short(total));
  await expect(figure(page, "pagado, el 100 % del valor")).toHaveText(short(total));
  await expect(page.getByRole("region", { name: "Garantías" }).locator("tbody tr")).toHaveCount(3);
  await expect(page.getByRole("region", { name: "Garantías" }).getByRole("row").filter({ hasText: "Cumplimiento del contrato" })).toContainText("Venció el 29 jul 2026");
  await expect(page.getByRole("region", { name: "Entregas" }).getByRole("row").filter({ hasText: "Entrega final" })).toContainText("100 %");
  // The supplier is one step away, and back.
  await answer(page).getByRole("link", { name: "Construcciones Río Claro SAS" }).click();
  await expect(title(page)).toHaveText("Construcciones Río Claro SAS");
  await page.getByRole("row").filter({ hasText: "Mantenimiento de la cubierta" }).getByRole("link", { name: "Pagos y cambios" }).click();
  await expect(page).toHaveURL(new RegExp(`/contratos/${number("0011")}$`));
});

test("a contract that is stopped says since when and what is still pending", async ({ page }) => {
  await page.goto(`/contratos/${number("0034")}`);
  await expect(figure(page, "desde el 23 nov 2026")).toHaveText("Suspendido");
  await expect(story(page).filter({ hasText: "Pidieron 30 días más" })).toContainText("Solicitud de prórroga por cierre de vía");
  // Nothing was added until somebody approves it.
  await expect(figure(page, "de plazo añadido")).toHaveCount(0);
  await expect(story(page).last()).toContainText("31 mar 2027");
  await expect(story(page).last()).toContainText("Fecha de fin");
  const waiting = page.getByRole("region", { name: "Pagos" }).getByRole("row").filter({ hasText: "FE-1303" });
  await expect(waiting).toContainText("Sin fecha");
  await expect(waiting).toContainText("Llegó hace 8 días");
  await expect(page.getByRole("region", { name: "Entregas" }).getByRole("row").filter({ hasText: "Tercera entrega" })).toContainText("Pendiente");
});

test("a fine is part of the story of its contract", async ({ page }) => {
  await page.goto("/suppliers/999000103");
  const contracts = page.locator("#contratos");
  await contracts.getByRole("link", { name: /^2024 \(\d+\)$/ }).click();
  await contracts.getByRole("row").filter({ hasText: "23 jul 2024" }).getByRole("link", { name: "Pagos y cambios" }).click();
  await expect(title(page)).toHaveText("Suministro de insumos de aseo y desinfección hospitalaria");
  const fine = story(page).filter({ hasText: "Multa" });
  await expect(fine).toContainText("Multa de $ 1.605.000, Resolución 041 de 2024");
  await expect(fine).toContainText("Entrega tardía de una de las remisiones pactadas");
});

test("a contract with a person is not opened here", async ({ page }) => {
  await page.goto(CITY);
  const row = page.locator("#contratos").getByRole("row").filter({ hasText: "gestión documental" });
  await expect(row).toContainText("Persona natural");
  await expect(row.getByRole("link", { name: "Pagos y cambios" })).toHaveCount(0);
  expect((await page.goto(`/contratos/${number("0012")}`))?.status()).toBe(200);
  await expect(title(page)).toHaveText("Contrato con una persona");
  await expect(page.locator("main")).toContainText("Traza no muestra contratos con personas naturales ni con proveedores que no se sabe si son empresas.");
  expect(await page.content()).not.toMatch(/1000000001|Persona de Muestra|gestión documental/);
  // The search box does not offer it either.
  await page.getByRole("combobox", { name: "Buscar en Traza" }).fill(number("0012"));
  await expect(page.getByRole("option", { name: /gestión documental/ })).toHaveCount(0);
});

test("a contract opens with its number, however somebody writes it", async ({ page }) => {
  await page.goto("/customers");
  const box = page.getByRole("combobox", { name: "Buscar en Traza" });
  await box.fill(` ${number("0034").toLowerCase()} `);
  await page.getByRole("option", { name: /Mantenimiento de vías terciarias/ }).click();
  await expect(title(page)).toHaveText("Mantenimiento de vías terciarias del departamento");
  await expect(page.locator("main")).toContainText(number("0034"));

  expect((await page.goto("/contratos/CO1.PCCNTR.1"))?.status()).toBe(404);
  await expect(title(page)).toHaveText("Ese contrato no aparece");
  await expect(page.locator("main")).toContainText("Buscaste CO1.PCCNTR.1. Los contratos de SECOP II empiezan por CO1.PCCNTR.");
  await page.getByRole("link", { name: "Buscar por entidad" }).click();
  await expect(title(page)).toHaveText("Compradores");
});

test("a case keeps the contract as it was that day", async ({ page }) => {
  const name = unique("¿Seguimos con Río Claro?");
  const path = await openCase(page.request, { title: name, name: "Construcciones Río Claro" });
  await page.goto(`/contratos/${number("0011")}`);
  await press(page, "Guardar en un caso");
  const dialog = page.getByRole("dialog", { name: "Guardar en un caso" });
  await dialog.getByLabel("Caso", { exact: true }).selectOption({ label: name });
  await press(dialog, "Guardar");
  await said(page, "El contrato quedó como una nota");
  await expect(page).toHaveURL(new RegExp(path));
  const note = page.locator("main").getByText(/Contrato EJ-011-2025 de Alcaldía de Ejemplo con Construcciones Río Claro SAS/).first();
  await expect(note).toBeVisible();
  const kept = await page.locator("main").innerText();
  for (const line of [
    `Número en SECOP II: ${number("0011")}`,
    "Valor $ 218.000.000, pagado $ 218.000.000",
    "8 sep 2025: Se suspendió. Suspensión por lluvias que impiden trabajar en la cubierta",
    "18 ene 2026: 90 días más y $ 32.000.000 adicionales",
  ]) expect(kept).toContain(line);

  // What supports the note says which tables were read and when.
  const proofs = await unfold(page, "Se apoya en 7 registros");
  for (const table of ["SECOP II, contratos", "SECOP II, plan de pagos", "SECOP II, garantías"]) {
    await expect(proofs.getByRole("listitem").filter({ has: page.getByRole("link", { name: table, exact: true }) })).toHaveText(`${table}, leído el ${written(day())}`);
  }
});

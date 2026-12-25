/** How long each public body takes to pay, and the invoices that prove it. */
import { expect, test, type Page } from "@playwright/test";
import { day } from "../support/clock.js";
import { sum, taken, type Row } from "./market.files.js";
import { answer, figure, press, search, short, title } from "./market.js";

test.describe.configure({ mode: "parallel" });

const CITY = "/customers/709000201/pagos";
const invoices = (page: Page) => page.getByRole("region", { name: "Facturas" });
const waits = (page: Page) => page.locator("section", { has: page.getByRole("heading", { name: "Cuánto esperó cada factura" }) });

/** Invoices that say how long the body takes: paid, with both dates in order and not rejected. */
const counted = (rows: Row[]) => rows.filter((row) => row["Por qué no cuenta"] === "" && row.Pagada !== "");
/** Days between the two dates of an invoice, without trusting the ones that the file already has. */
const waited = (row: Row) => (Date.parse(row.Pagada!) - Date.parse(row.Recibida!)) / 86_400_000;

/** The fewest days in which a share of the invoices was paid. */
function within(rows: Row[], share: number): number {
  const days = rows.map(waited).sort((one, other) => one - other);
  return days[Math.ceil(days.length * share) - 1]!;
}

test("the days that a body takes are the ones of its invoices, in every period", async ({ page }) => {
  await page.goto("/customers/709000201");
  await expect(figure(page, "tarda en pagar la mitad de sus facturas")).toHaveText("51 días");
  await page.getByRole("link", { name: "Ver sus pagos uno por uno" }).click();
  await expect(title(page)).toHaveText("Pagos de Alcaldía de Ejemplo");
  const periods = page.getByRole("navigation", { name: "Periodo" });
  const spans = [
    { chip: "Últimos 12 meses", from: day(-366), until: day(), told: "en los últimos 12 meses" },
    { chip: "2026", from: "2026-01-01", until: "2026-12-31", told: "en 2026" },
    { chip: "2025", from: "2025-01-01", until: "2025-12-31", told: "en 2025" },
  ];
  for (const { chip, from, until, told } of spans) {
    await periods.getByRole("link", { name: chip }).click();
    await expect(answer(page)).toContainText(told);
    const { rows } = await taken(page);
    const paid = counted(rows);
    expect(paid.length).toBeGreaterThan(29);
    for (const row of paid) {
      expect(row.Pagada! >= from && row.Pagada! <= until, `${row.Factura} was paid on ${row.Pagada}`).toBe(true);
      expect(Number(row["Días de espera"]), row.Factura).toBe(waited(row));
    }
    const [half, most] = [within(paid, 1 / 2), within(paid, 3 / 4)];
    await expect(answer(page)).toHaveText(
      `La mitad de las facturas que pagó ${told} esperó ${half} días o menos. Tres de cada cuatro esperaron ${most} días o menos.`,
    );
    await expect(figure(page, "facturas pagadas")).toHaveText(String(paid.length));
    await expect(figure(page, "valor de esas facturas")).toHaveText(short(sum(paid, "Valor en pesos")));

    // The ones that nobody knows whether were paid are never mixed with those.
    const waiting = rows.filter((row) => row["Por qué no cuenta"] === "" && row.Pagada === "");
    await expect(figure(page, "sin fecha de pago")).toHaveCount(waiting.length > 0 ? 1 : 0);
    if (waiting.length > 0) await expect(figure(page, "sin fecha de pago")).toHaveText(String(waiting.length));
    if (chip.startsWith("20")) {
      const year = page.getByRole("region", { name: "Días de espera por año" }).getByRole("row").filter({ hasText: chip });
      await expect(year.locator("td.num")).toHaveText([`${half} días`, `${most} días`, String(paid.length)]);
    }
  }
});

test("each wait opens the invoices that waited so long", async ({ page }) => {
  const ranges: Record<string, [number, number]> = {
    "30 días o menos": [0, 30],
    "De 31 a 60 días": [31, 60],
    "De 61 a 90 días": [61, 90],
    "De 91 a 180 días": [91, 180],
  };
  await page.goto(CITY);
  let paid = 0;
  for (const [name, [from, until]] of Object.entries(ranges)) {
    const line = waits(page).getByRole("link", { name });
    const count = Number((await line.innerText()).match(/(\d+) facturas?$/)![1]);
    await line.click();
    await expect(page.getByRole("heading", { name: `Facturas que esperaron ${name.toLowerCase()}` })).toBeVisible();
    const { rows } = await taken(page);
    expect(rows).toHaveLength(count);
    for (const row of rows) {
      expect(waited(row), `${row.Factura}: ${name}`).toBeGreaterThanOrEqual(from);
      expect(waited(row), `${row.Factura}: ${name}`).toBeLessThanOrEqual(until);
    }
    paid += count;
    await page.getByRole("link", { name: "Volver a ver todas las del periodo" }).click();
    await expect(page.getByRole("heading", { name: "Todas las facturas" })).toBeVisible();
  }
  await expect(figure(page, "facturas pagadas")).toHaveText(String(paid));
  // Nothing waited more than half a year, so there is nothing to open.
  await expect(waits(page).getByRole("link", { name: "Más de 180 días" })).toHaveCount(0);

  await waits(page).getByRole("link", { name: "Sin fecha de pago" }).click();
  await expect(page.getByRole("heading", { name: "Facturas sin fecha de pago" })).toBeVisible();
  const open = invoices(page).locator("tbody tr");
  await expect(open).toHaveCount(5);
  for (const row of await open.all()) await expect(row).toContainText(/Sin fecha.*Llegó hace \d+ días/s);

  await page.goto(CITY);
  await waits(page).getByRole("link", { name: "No cuentan" }).click();
  await expect(page.getByRole("heading", { name: "Facturas que no cuentan" })).toBeVisible();
  const reasons = (await taken(page)).rows.map((row) => row["Por qué no cuenta"]);
  expect(reasons).toHaveLength(2);
  expect(reasons).not.toContain("");
  for (const reason of reasons) await expect(invoices(page).getByRole("row").filter({ hasText: reason })).not.toHaveCount(0);
});

test("a body with few invoices does not get a number that one of them would change", async ({ page }) => {
  await page.goto("/customers/709000205/pagos");
  await expect(answer(page)).toHaveText("Pagó 6 facturas en los últimos 12 meses. Son pocas para decir cuánto tarda, porque una sola cambiaría la respuesta.");
  await expect(page.locator(".road")).toHaveCount(0);
  await expect(page.locator("main")).not.toContainText("Compararla con las demás");
  await expect(invoices(page).locator("tbody tr")).toHaveCount(6);
  // The year that has too few says so beside the others.
  await page.goto(`${CITY}?anio=2024`);
  await expect(answer(page)).toContainText("Pagó 25 facturas en 2024. Son pocas para decir cuánto tarda");
  await expect(page.getByRole("region", { name: "Días de espera por año" }).getByRole("row").filter({ hasText: "2024" })).toContainText("Menos de 30 facturas");
  // Nobody has invoices there, and the page says so instead of showing zeros.
  await page.goto("/customers/709000299/pagos");
  await expect(answer(page)).toHaveText("SECOP II no tiene facturas de empresas con esta entidad en los últimos 12 meses.");
  await expect(page.getByRole("link", { name: "Descargar en CSV" })).toHaveCount(0);
});

test("the people behind the invoices never appear", async ({ page }) => {
  // The made-up rows also have a person who sold services, and who supervises and approves each payment.
  const people = /1000000001|1000000009|Persona de Muestra|Supervisora de Muestra|Tesorero de Muestra|CO1\.PCCNTR\.99010012|EJ-012/;
  for (const span of ["", "?anio=2026", "?anio=2025", "?anio=2024"]) {
    await page.goto(CITY + span);
    for (;;) {
      expect(await page.content()).not.toMatch(people);
      const next = page.getByRole("link", { name: "Siguiente" });
      if (!(await next.count())) break;
      const there = new URL((await next.getAttribute("href"))!, page.url());
      await page.goto(there.href);
    }
    expect(JSON.stringify((await taken(page)).rows)).not.toMatch(people);
  }
});

test("every body is compared with the others, and each number is the one of its own page", async ({ page }) => {
  await page.goto("/customers");
  await page.getByRole("link", { name: "Comparar cuánto tardan en pagar las entidades" }).click();
  await expect(title(page)).toHaveText("Cuánto tardan en pagar las entidades");
  await expect(answer(page)).toContainText("En los últimos 12 meses 3 entidades pagaron 30 facturas de empresas o más.");
  await expect(page.locator("main")).toContainText("Otras 4 no están porque pagaron menos de 30 facturas.");
  const table = page.getByRole("region", { name: "Entidades por lo que tardan en pagar" });
  const read = async () => {
    const rows = [];
    for (const row of await table.locator("tbody tr").all()) {
      const link = row.getByRole("link");
      const [half, most, paid] = (await row.locator("td.num").allInnerTexts()).map((cell) => cell.trim());
      rows.push({ name: await link.innerText(), href: (await link.getAttribute("href"))!, half: half!, most: most!, paid: paid! });
    }
    return rows;
  };
  const days = (text: string) => Number(text.split(" ")[0]);
  const sooner = await read();
  expect(sooner.map(({ name }) => name)).toEqual(["Gobernación de Muestra", "Alcaldía de Ejemplo", "Hospital San Ejemplo ESE"]);
  expect(days(sooner[0]!.half)).toBeLessThan(days(sooner[1]!.half));
  const places = ["Es la que paga antes entre 3 entidades.", "1 de las otras 2 entidades paga antes.", "Es la que más tarda entre 3 entidades."];
  for (const [at, body] of sooner.entries()) {
    await page.goto(body.href);
    await expect(title(page)).toHaveText(`Pagos de ${body.name}`);
    await expect(answer(page)).toContainText(`esperó ${body.half} o menos. Tres de cada cuatro esperaron ${body.most} o menos.`);
    await expect(figure(page, "facturas pagadas")).toHaveText(body.paid);
    await expect(page.locator("main")).toContainText(places[at]!);
  }

  await page.getByRole("link", { name: "Compararla con las demás" }).click();
  await page.locator("details.menu", { hasText: "Pagan antes" }).locator("summary").click();
  await page.getByRole("link", { name: "Tardan más" }).click();
  await expect(table.locator("tbody tr").first()).toContainText("Hospital San Ejemplo ESE");
  expect((await read()).map(({ name }) => name)).toEqual(sooner.map(({ name }) => name).reverse());
  // The search keeps the order that somebody chose.
  await search(page, "Entidad", "de ejemplo");
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await expect(page).toHaveURL(/orden=tarde/);
  await page.getByLabel("Entidad", { exact: true }).fill("");
  await page.getByLabel(/^Departamento/).selectOption({ label: "Antioquia" });
  await press(page, "Buscar");
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await expect(table).toContainText("Hospital San Ejemplo ESE");
  await search(page, "Entidad", "ministerio");
  await expect(page.locator("main")).toContainText("Ninguna entidad con esas palabras pagó suficientes facturas");
});

test("whoever looks for a buyer can begin with the ones that pay sooner", async ({ page }) => {
  await page.goto("/customers?q=papel");
  const table = page.getByRole("table");
  await expect(table.getByRole("columnheader", { name: "Paga la mitad en" })).toBeVisible();
  await page.locator("details.menu", { hasText: "Orden" }).locator("summary").click();
  await page.getByRole("link", { name: "Pagan antes" }).click();
  await expect(page).toHaveURL(/orden=pagan/);
  await expect(table.locator("tbody tr").first()).toContainText("Gobernación de Muestra");
  const paces = (await table.locator("tbody tr").allInnerTexts()).map((row) => Number(/(\d+) días?\s+Tres de cada cuatro/.exec(row)?.[1] ?? Infinity));
  expect(paces.filter(Number.isFinite).length).toBe(3);
  expect(paces).toEqual(paces.toSorted((one, other) => one - other));
  await table.getByRole("link", { name: "22 días" }).click();
  await expect(page.getByRole("heading", { name: "Cuánto tarda en pagar" })).toBeInViewport();
  await expect(page.locator("#pagos")).toContainText("La mitad de las facturas que pagó en los últimos 12 meses esperó 22 días o menos.");

  // The search box of every page also knows the way.
  const box = page.getByRole("combobox", { name: "Buscar en Traza" });
  await box.fill("cuánto tardan en pagar");
  await page.getByRole("option", { name: /Cuánto tardan en pagar las entidades/ }).click();
  await expect(title(page)).toHaveText("Cuánto tardan en pagar las entidades");
});

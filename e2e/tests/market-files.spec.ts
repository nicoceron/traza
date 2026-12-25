/** The lists of buyers, suppliers and payments as files for a spreadsheet. */
import { expect, test, type Page } from "@playwright/test";
import { both, sum, taken } from "./market.files.js";
import { answer, figure, listed, search, short } from "./market.js";

test.describe.configure({ mode: "parallel" });

const DATE = /^20\d\d-\d\d-\d\d$/;
/** Everything that the pages of a list say, one after the other. */
async function pages(page: Page): Promise<{ text: string; rows: number }> {
  const read = { text: "", rows: 0 };
  for (;;) {
    const table = page.getByRole("main").getByRole("table").last();
    read.text += await table.innerText();
    read.rows += await table.locator("tbody tr").count();
    const next = page.getByRole("link", { name: "Siguiente" });
    if (!(await next.count())) return read;
    await page.goto(new URL((await next.getAttribute("href"))!, page.url()).href);
  }
}

test("who buys a product, with what each entity bought and how long it takes to pay", async ({ page }) => {
  await page.goto("/customers");
  await search(page, "Qué vendes", "papel");
  const { name, columns, rows } = await both(page);
  expect(name).toContain("traza-compradores-papel-");
  await expect(answer(page)).toContainText(`${rows.length} entidades firmaron ${sum(rows, "Contratos")} contratos`);
  expect(columns).toEqual(expect.arrayContaining(["Entidad", "NIT", "Municipio", "Departamento", "Valor en pesos", "Último contrato", "Siguiente compra estimada", "Días en que paga la mitad"]));
  for (const row of rows) {
    const shown = page.getByRole("row").filter({ hasText: row.Entidad! });
    const value = Number(row["Valor en pesos"]);
    await expect(shown).toContainText(value ? short(value) : "Sin valor publicado");
    await expect(shown).toContainText(row["Días en que paga la mitad"] ? `${row["Días en que paga la mitad"]} días` : "Pocas facturas");
    expect(row["Último contrato"]).toMatch(DATE);
  }
});

test("open processes and purchase plans keep the order and the dates of the page", async ({ page }) => {
  await page.goto("/customers?q=papel&etapa=procesos");
  const open = await both(page);
  expect(open.name).toContain("traza-procesos-papel-");
  expect(open.rows).toHaveLength(await page.getByRole("table").locator("tbody tr").count());
  // One of them does not say when it closes, and goes after the ones that do.
  const closing = open.rows.map((row) => row.Cierra!);
  expect(closing.at(-1)).toBe("");
  const known = closing.slice(0, -1);
  for (const day of known) expect(day).toMatch(DATE);
  expect(known).toEqual([...known].sort());

  await page.goto("/customers?q=papel&etapa=planes");
  const planned = await both(page);
  expect(planned.name).toContain("traza-planes-papel-");
  expect(planned.rows).toHaveLength(await page.getByRole("table").locator("tbody tr").count());
  const starting = planned.rows.map((row) => row.Empieza!);
  for (const month of starting) expect(month).toMatch(/^20\d\d-\d\d$/);
  expect(starting).toEqual([...starting].sort());
  // The categories have a name, also in the plans that have more than one.
  expect(planned.rows.map((row) => row.Categoría)).toContain("Útiles de oficina; Material educativo, arte, juegos e instrumentos musicales");
});

test("the contracts of an entity say what was added to each one", async ({ page }) => {
  await page.goto("/customers/709000201");
  const shown = await listed(page.locator("#contratos"));
  const { name, rows } = await both(page);
  expect(name).toContain("traza-contratos-alcaldia_de_ejemplo-");
  expect(rows).toHaveLength(shown.count);
  expect(sum(rows, "Valor en pesos")).toBe(shown.total);
  await expect(figure(page, "valor registrado")).toHaveText(short(sum(rows, "Valor en pesos")));
  const roof = rows.find((row) => row.Referencia === "EJ-011-2025")!;
  expect([roof["Días añadidos"], roof["Pesos añadidos"], roof["Veces suspendido"]]).toEqual(["120", "32000000", "1"]);
  // A person who sold something has neither name nor number.
  const person = rows.find((row) => row.Referencia === "EJ-012-2026")!;
  expect([person.Proveedor, person["NIT del proveedor"]]).toEqual(["Persona natural", ""]);

  await page.locator("#despues").getByRole("link", { name: "Más dinero" }).click();
  await expect(page.getByRole("heading", { name: "Contratos con más dinero" })).toBeVisible();
  const dearer = await both(page);
  expect(dearer.rows).toHaveLength(3);
  for (const row of dearer.rows) expect(Number(row["Pesos añadidos"])).toBeGreaterThan(0);
});

test("the payments of an entity come whole, and not only the page in view", async ({ page }) => {
  await page.goto("/customers/709000201/pagos");
  const { name, rows } = await both(page);
  expect(name).toContain("traza-pagos-alcaldia_de_ejemplo-");
  const shown = await pages(page);
  expect(shown.rows).toBe(rows.length);
  expect(rows.length).toBeGreaterThan(40);
  for (const row of rows) expect(shown.text).toContain(`Factura ${row.Factura}`);

  await page.goto("/customers/pagos");
  const all = await both(page);
  expect(all.name).toContain("traza-cuanto-tardan-en-pagar-");
  expect(all.rows.map((row) => row.Entidad)).toEqual(["Gobernación de Muestra", "Alcaldía de Ejemplo", "Hospital San Ejemplo ESE"]);
});

test("suppliers, companies by name and companies by activity", async ({ page }) => {
  await page.goto("/suppliers");
  const field = "Qué necesitas o qué empresa buscas";
  await search(page, field, "papel");
  const sold = await both(page);
  expect(sold.name).toContain("traza-proveedores-papel-");
  const table = page.getByRole("main").getByRole("table");
  await expect(table.locator("tbody tr")).toHaveCount(sold.rows.length);
  for (const row of sold.rows) {
    const count = table.getByRole("row").filter({ hasText: row.Proveedor! }).locator("td.num").first();
    expect((await count.innerText()).split("\n")[0]).toBe(row.Contratos);
  }

  await search(page, field, "papeles del llano");
  const named = await both(page);
  expect(named.rows.map((row) => [row.Empresa, row.NIT, row["Estado del registro"]])).toEqual([
    ["Papeles del Llano SAS", "999000101", "Activa"],
    ["PAPELES DEL LLANO LTDA", "999000121", "Cancelada"],
  ]);

  await search(page, field, "4761");
  const trade = await both(page);
  expect(trade.name).toContain("traza-empresas-actividad-4761-");
  await expect(answer(page)).toContainText(`${trade.rows.length} empresas activas tienen la actividad 4761`);
  for (const row of trade.rows) expect(row["Actividad principal"]).toMatch(/^Comercio al por menor de libros/);
});

test("the contracts of a company obey the year and the entity that somebody chose", async ({ page }) => {
  await page.goto("/suppliers/999000101");
  const all = await both(page);
  expect(all.name).toContain("traza-contratos-de-papeles_del_llano_sas-");
  await expect(figure(page, "contratos con el Estado")).toHaveText(String(all.rows.length));
  await page.locator("#contratos").getByRole("link", { name: /^2025 \(\d+\)$/ }).click();
  const one = await taken(page);
  expect(one.rows.length).toBeGreaterThan(0);
  expect(one.rows.length).toBeLessThan(all.rows.length);
  for (const row of one.rows) expect(row.Firmado).toMatch(/^2025-/);
  expect(one.rows).toEqual(all.rows.filter((row) => row.Firmado!.startsWith("2025-")));

  await page.goto("/suppliers/999000101");
  await page.getByRole("link", { name: /^Alcaldía de Ejemplo \$/ }).click();
  const city = await taken(page);
  expect(city.rows).toEqual(all.rows.filter((row) => row.Entidad === "Alcaldía de Ejemplo"));
  expect(city.rows.length).toBeGreaterThan(1);
});

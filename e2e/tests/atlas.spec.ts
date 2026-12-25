/** Finding a source among everything the State publishes, reading it and following a company through it. */
import { expect, test, type Page } from "@playwright/test";
import { look } from "./access.steps.js";

const main = (page: Page) => page.getByRole("main");
const results = (page: Page) => page.getByRole("region", { name: "Resultados" });
const section = (page: Page, name: string) =>
  main(page).locator("section").filter({ has: page.getByRole("heading", { name, exact: true }) });
const title = (page: Page, name: string) => page.getByRole("heading", { level: 1, name, exact: true });
const figure = (text: string) => Number(text.replaceAll(".", ""));

/** The number of sources that the list says it has. */
async function total(page: Page): Promise<number> {
  const text = await results(page).getByRole("heading", { level: 2 }).innerText();
  return figure(text.split(" ")[0]);
}

async function search(page: Page, words: string) {
  await main(page).getByRole("searchbox", { name: "Buscar una fuente" }).fill(words);
  await main(page).getByRole("button", { name: "Buscar", exact: true }).click();
  await expect.poll(() => new URL(page.url()).searchParams.get("q")).toBe(words);
}

/** Picks a filter by the start of its text and returns how many sources it promised. */
async function pick(page: Page, filter: string, start: string): Promise<number> {
  const field = main(page).getByRole("combobox", { name: filter, exact: true });
  const choice = field.locator("option").filter({ hasText: new RegExp(`^${start} \\(`) });
  const promised = figure(/\(([\d.]+)\)$/.exec(await choice.innerText())?.[1] ?? "");
  await field.selectOption((await choice.getAttribute("value")) ?? "");
  await expect.poll(() => total(page), `${filter} ${start}`).toBe(promised);
  return promised;
}

test("encontrar los contratos del Estado y saber qué dice cada columna", async ({ page }) => {
  await page.goto("/sources");
  expect(await total(page)).toBe(22_120);
  await search(page, "contratos secop");
  expect(await total(page)).toBeLessThan(2_000);
  await results(page).getByRole("link", { name: "SECOP II - Contratos Electrónicos", exact: true }).click();

  await expect(title(page, "SECOP II - Contratos Electrónicos")).toBeVisible();
  await expect(main(page)).toContainText("Cada fila es un contrato");
  const column = (name: string) => page.getByRole("row").filter({ has: page.getByText(name, { exact: true }) });
  await expect(column("Nit Entidad")).toContainText("NIT de la entidad pública");
  await expect(column("Nit Entidad")).toContainText("Verificado");
  await page.getByText(/^Ver las otras \d+$/).click();
  await expect(column("Nombre Representante Legal")).toContainText("No se trae, señala a una persona");

  // Every other table that names companies the same way is one step away.
  const joins = section(page, "Con qué se cruza");
  await expect(joins.getByRole("heading", { name: "Empresa o entidad por NIT" })).toBeVisible();
  await joins.getByRole("link", { name: "Ver todas" }).first().click();
  await expect(results(page)).toBeVisible();
  expect(await total(page)).toBeGreaterThan(300);
});

test("los filtros se combinan, cumplen el número que dicen y viajan en la dirección", async ({ page }) => {
  await page.goto("/sources");
  const all = await total(page);
  const topic = await pick(page, "Tema", "Gobierno abierto");
  const there = await pick(page, "Lugar", "Antioquia");
  expect(there).toBeLessThan(topic);
  await main(page).getByText("Más filtros").click();
  const tables = await pick(page, "Tipo", "Tablas");
  await main(page).getByRole("combobox", { name: "Orden" }).selectOption("Más filas primero");
  await expect(page).toHaveURL(/orden=filas/);

  const address = page.url();
  await page.getByRole("link", { name: "Siguiente" }).click();
  await expect(page).toHaveURL(/pagina=2/);
  // Someone who receives the address sees the same list.
  await page.goto(address);
  expect(await total(page)).toBe(tables);
  await expect(main(page).getByRole("combobox", { name: "Lugar" }).locator("option:checked")).toContainText("Antioquia");
  await page.getByRole("link", { name: "Quitar filtros" }).click();
  await expect.poll(() => total(page)).toBe(all);
});

test("buscar con otras palabras lleva a lo mismo y una búsqueda sin salida dice qué hacer", async ({ page }) => {
  await page.goto("/sources?q=páramos");
  const paramos = await total(page);
  await search(page, "PARAMOS");
  expect(await total(page)).toBe(paramos);
  // The code of a table goes to it, however it was copied.
  await search(page, "https://www.datos.gov.co/d/jbjy-vk9h");
  await expect(results(page).getByRole("link", { name: "SECOP II - Contratos Electrónicos" })).toBeVisible();
  await search(page, "xilófono cuántico");
  await expect(page.getByRole("heading", { name: "Ninguna fuente cumple todo eso" })).toBeVisible();
  await page.getByRole("link", { name: "Ver todas las fuentes" }).click();
  await expect.poll(() => total(page)).toBe(22_120);
});

test("la ficha de una tabla muestra filas ya convertidas y no trae personas", async ({ page }) => {
  await page.goto("/sources/uhs6-qp53");
  await expect(title(page, "Establecimientos vigilados por el INVIMA en la disciplina de alimentos")).toBeVisible();
  const rows = page.getByRole("region", { name: "Primeras filas de la tabla" });
  await expect(rows.getByRole("row").nth(1)).toContainText("Café tostado y molido");
  await expect(rows.getByRole("columnheader", { name: "representante" })).toHaveCount(0);
  await expect(section(page, "Cómo se traería")).toContainText("Las filas que nombran a una persona se quedan en la fuente");
  await expect(section(page, "Cómo se traería")).toContainText("La descarga está cerrada");

  const card = page.getByRole("complementary");
  await card.getByRole("link", { name: /INVIMA/ }).click();
  await expect(results(page)).toContainText("Publicadas por");
  const own = await total(page);
  await search(page, "disciplina");
  await expect(results(page).getByRole("link", { name: /vigilados por el INVIMA en la disciplina de alimentos/ })).toBeVisible();
  expect(await total(page), "the search stays within the publisher").toBeLessThan(own);
});

test("seguir una empresa por las tablas que la nombran", async ({ page }) => {
  await page.goto("/sources");
  await page.getByRole("link", { name: "Seguir una empresa" }).click();
  await expect(title(page, "Rastro de una empresa")).toBeVisible();
  const box = page.getByRole("searchbox", { name: "NIT de la empresa o entidad" });
  const follow = page.getByRole("button", { name: "Seguir", exact: true });
  await box.fill("café monte verde");
  await follow.click();
  await expect(main(page)).toContainText("Eso no es un NIT");
  // A number of a person never gets an answer.
  await box.fill("52.123.456");
  await follow.click();
  await expect(main(page)).toContainText("Traza solo sigue empresas y entidades");

  await box.fill("999.000.105-1");
  await follow.click();
  await expect(page.getByRole("heading", { name: "NIT 999.000.105-1" })).toBeVisible();
  const tables = page.getByRole("region", { name: "Tablas donde puede estar la empresa" });
  const food = tables.getByRole("row").filter({ hasText: "INVIMA en la disciplina de alimentos" });
  await expect(food).toContainText("En la copia");
  await expect(food.getByRole("cell").nth(2)).toContainText("2");
  // Nothing was asked to the sources: each row takes to the portal with the question already written.
  await expect(main(page)).toContainText("Las consultas en vivo están apagadas");
  const question = new URL((await food.getByRole("link", { name: "Ver en el portal" }).getAttribute("href")) ?? "");
  expect(question.origin + question.pathname).toBe("https://www.datos.gov.co/resource/uhs6-qp53.csv");
  expect(question.searchParams.get("$where")).toContain("999000105");
});

test("llegar a un mapa, copiar su dirección y ver otros sobre lo mismo", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/sources?tipo=mapa&q=gestión del riesgo quindío");
  await results(page).getByRole("link", { name: /Gestión del Riesgo.*Quindío/ }).first().click();
  await expect(main(page)).toContainText("en Quindío");
  const way = section(page, "Cómo llegar a los datos").getByRole("listitem").first();
  const address = await way.getByRole("link", { name: "Abrir" }).getAttribute("href");
  await way.getByRole("button", { name: "Copiar dirección" }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(address);
  await section(page, "Más sobre lo mismo").getByRole("listitem").first().getByRole("link").click();
  await expect(main(page).getByRole("complementary")).toContainText("Licencia");
});

test("la página del método cuenta lo mismo que el buscador", async ({ page }) => {
  await page.goto("/sources");
  const of = async (sort: string) => {
    await page.goto("/sources");
    await main(page).getByText("Más filtros").click();
    return pick(page, "Tipo", sort);
  };
  const [tables, maps, portals] = [await of("Tablas"), await of("Mapas y capas"), await of("Portales")];
  expect(tables + maps + portals).toBe(22_120);
  await page.getByRole("contentinfo").getByRole("link", { name: "Método y límites" }).click();
  await expect(title(page, "Cómo se hizo el Atlas")).toBeVisible();
  for (const [name, count] of [["Tablas de datos.gov.co", tables], ["Mapas y servicios geográficos", maps], ["Portales fuera del catálogo", portals]] as const) {
    await expect(page.getByRole("row").filter({ hasText: name })).toContainText(count.toLocaleString("es-CO", { useGrouping: "always" } as Intl.NumberFormatOptions));
  }
});

test("las páginas se entienden sin verlas y caben en cualquier pantalla", async ({ page }) => {
  const pages = [
    "/sources", "/sources?q=contratos", "/sources/uhs6-qp53", "/sources/clase/contrato",
    "/sources/0a94013e-c8aa-49a5-a1e5-eb956c106667", "/sources/portal-2",
    "/sources/rastro", "/sources/rastro?nit=999000105", "/metodo",
  ];
  for (const path of pages) {
    await test.step(path, async () => {
      await page.goto(path);
      await look(page);
    });
  }
});

/** Crops, tourism and public purchases of a department: counting the source again, comparing, keeping and reviewing it. */
import { expect, type Page } from "@playwright/test";
import {
  button, crops, link, look, main, providers, reader, row, said, test, title, unique, written, type Crop,
} from "./territory.js";

const YEAR = 2025;

const sum = (rows: Crop[], column: "producci_n" | "rea_cosechada") =>
  rows.reduce((total, one) => total + Math.round(Number(one[column]) * 10), 0) / 10;

/** Tonnes and hectares of each crop of a department in a year, with every report of its municipalities added up. */
function harvest(department: string, year: number) {
  const groups = new Map<string, Crop[]>();
  for (const one of crops()) {
    if (one.c_digo_dane_departamento !== department || one.a_o !== String(year)) continue;
    const name = `${one.cultivo} ${one.estado_f_sico_del_cultivo}, ${one.ciclo_del_cultivo}`;
    groups.set(name, [...(groups.get(name) ?? []), one]);
  }
  return new Map([...groups].map(([name, rows]) => [name, { tonnes: sum(rows, "producci_n"), hectares: sum(rows, "rea_cosechada") }]));
}

/** Chooses a question and its places the way a person does it, one list at a time. */
async function ask(page: Page, question: string, department: string, other?: string) {
  await page.goto("/markets");
  await main(page).getByRole("link", { name: "¿Qué tan grande es un sector en un departamento?" }).click();
  await link(main(page), question).click();
  await page.getByLabel("Departamento").selectOption({ label: department });
  if (other) await page.getByLabel("Comparar con").selectOption({ label: other });
  const places = other ? `${department} y ${other}` : department;
  await expect(page.getByRole("heading", { name: `${question} en ${places}, ${YEAR}` })).toBeVisible();
}

test("la cosecha de cada cultivo es la suma de lo que reportó cada municipio, junto a la del año anterior", async ({ page }) => {
  await ask(page, "Qué se cultiva", "Antioquia");
  const [now, before] = [harvest("05", YEAR), harvest("05", YEAR - 1)];
  expect(now.size).toBeGreaterThan(3);
  const table = page.getByRole("region", { name: "Grupos de Antioquia" });
  await expect(table.locator("tbody tr")).toHaveCount(now.size);
  for (const [name, { tonnes, hectares }] of now) {
    const previous = before.get(name)!.tonnes;
    await expect(row(table, name.split(" ")[0]!).getByRole("cell")).toHaveText([
      name, written(tonnes, 1), written(previous, 1), `${written(((tonnes - previous) / previous) * 100, 1)} %`,
      written(hectares, 1), /^\d+(,\d+)?$/,
    ], { useInnerText: true });
  }
  // Fresh fruit and dry grain are not the same tonnes, so there is no total.
  await expect(main(page)).toContainText("Un total de todos los cultivos. No se suman");
  await expect(main(page)).toContainText("Quién compra la cosecha, a qué precio ni con qué ganancia");
});

test("al comparar dos departamentos, un cultivo que falta en uno no es un cero", async ({ page }) => {
  await ask(page, "Qué se cultiva", "Antioquia", "Valle del Cauca");
  const [here, there] = [harvest("05", YEAR), harvest("76", YEAR)];
  const table = page.getByRole("region", { name: "Cifras de Antioquia y Valle del Cauca" });
  const names = new Set([...here.keys(), ...there.keys()]);
  await expect(table.locator("tbody tr")).toHaveCount(names.size);
  for (const name of names) {
    const [first, second] = [here.get(name)?.tonnes, there.get(name)?.tonnes];
    const shown = (value?: number) => (value === undefined ? "Sin dato" : written(value, 1));
    const apart = first === undefined || second === undefined ? "Falta un dato" : written(second - first, 1);
    await expect(row(table, name.split(" ")[0]!).getByRole("cell")).toHaveText([name, shown(first), shown(second), apart], { useInnerText: true });
  }
  expect([...names].some((name) => !here.has(name) || !there.has(name))).toBe(true);
  await expect(main(page)).toContainText("Un grupo sin dato no es un cero");
});

test("el registro de turismo cuenta los que entraron en un año, no los que están abiertos", async ({ page }) => {
  await ask(page, "Quién atiende turistas", "Antioquia");
  await expect(main(page)).toContainText("Prestadores que entraron al registro nacional de turismo en 2025, con el estado que tenían cuando se leyó");
  const own = providers().filter((one) => Number(one.cod_dpto) === 5 && one.ano === String(YEAR));
  const registered = new Map<string, Set<string>>();
  for (const one of own) {
    const name = `${one.categoria} ${one.estado_rnt}`;
    registered.set(name, (registered.get(name) ?? new Set()).add(one.codigo_rnt));
  }
  // The source repeats a registration, and it is still one provider.
  expect(new Set(own.map((one) => one.codigo_rnt)).size).toBeLessThan(own.length);
  const table = page.getByRole("region", { name: "Grupos de Antioquia" });
  const rows = (await table.getByRole("row").allInnerTexts()).slice(1).map((text) => text.replace(/\s+/g, " ").trim());
  expect(rows.sort()).toEqual([...registered].map(([name, codes]) => `${name} ${codes.size}`).sort());
  // Each year has its own registrations, so the one before says nothing about growth.
  await expect(table).not.toContainText("Cambio");
  await expect(main(page)).toContainText("Cuántos turistas llegan");
});

test("las compras públicas se cuentan por la sede de la entidad y dicen lo que no saben", async ({ page }) => {
  for (const [question, group] of [
    ["Cómo compra el Estado", "Mínima cuantía"],
    ["Qué sectores del Estado compran", "Salud y Protección Social"],
    ["Qué tipo de contratos firma el Estado", "Suministros"],
  ] as const) {
    await ask(page, question, "Antioquia");
    const cells = row(page.getByRole("region", { name: "Grupos de Antioquia" }), group).getByRole("cell");
    // A number of contracts, never a name or a price that someone is asking for today.
    await expect(cells.nth(1)).toHaveText(/^[\d.]+$/);
    await expect(cells.last()).toHaveText(/^(\$\s.+|Sin dato)$/);
    await expect(main(page)).toContainText("Cuenta dónde está la entidad, no dónde se hace el trabajo");
    await expect(main(page)).toContainText("Cuánto se compra de un producto o servicio");
    await expect(main(page)).toContainText("Lo que se compra por fuera de SECOP II");
  }
});

test("lo que se filtró y se comparó llega igual a un caso", async ({ page }) => {
  await ask(page, "Qué se cultiva", "Santander", "Antioquia");
  await page.getByLabel("Solo los que digan").fill("cafe");
  await expect(page).toHaveURL(/grupo=cafe/);
  const table = main(page).getByRole("region", { name: "Cifras de Santander y Antioquia" });
  await expect(table.locator("tbody tr")).toHaveCount(1);
  const seen = await table.getByRole("cell").allInnerTexts();

  const [name, question] = [unique("Compra de café"), "¿Dónde compramos café pergamino?"];
  await page.getByLabel("Qué quieres decidir").fill(question);
  await page.getByLabel("Nombre del caso").fill(name);
  await button(page, "Guardar en un caso nuevo").click();
  await said(page, "Caso abierto con estas cifras");
  await expect(title(page, name)).toBeVisible();
  await expect(main(page)).toContainText(question);
  const kept = main(page).getByRole("region", { name: "Cifras de Santander y Antioquia" });
  await expect(kept.getByRole("row").filter({ hasText: "Café" }).getByRole("cell")).toHaveText(seen, { useInnerText: true });
});

test("un año vacío se dice, y alguien puede anotar por qué sin cambiar ninguna cifra", async ({ page }) => {
  await ask(page, "Qué se cultiva", "Meta");
  await expect(page.getByRole("heading", { name: "La fuente no tiene filas de Meta para 2025" })).toBeVisible();
  await expect(main(page)).toContainText("Eso no quiere decir que no haya actividad");
  await expect(main(page)).toContainText("Qué tan grande es Meta");
  await link(main(page), "Revisar este dato").click();
  await expect(title(page, "Qué se cultiva en Meta, 2025")).toBeVisible();

  // A conclusion without a reason is of no use to the next person.
  await page.getByRole("radio", { name: /^Es cierto y hay que tenerlo en cuenta/ }).check();
  await button(page, "Guardar conclusión").click();
  await expect(page.getByLabel("Por qué")).toBeFocused();
  const reason = unique("La entidad todavía no publica el año.");
  await page.getByLabel("Por qué").fill(reason);
  await button(page, "Guardar conclusión").click();
  await said(page, "Conclusión guardada");
  await expect(main(page).getByRole("listitem").filter({ hasText: reason })).toContainText("concluyó «Es cierto»");

  await link(main(page), "Ver las cifras").click();
  await expect(main(page)).toContainText(reason);
  await expect(page.getByRole("heading", { name: "La fuente no tiene filas de Meta para 2025" })).toBeVisible();
  await page.goto("/markets/revision?ver=revisados");
  await expect(main(page).getByRole("listitem").filter({ hasText: "Qué se cultiva en Meta, 2025" })).toContainText("Es un límite conocido");
  await link(main(page), "Sin revisar").click();
  await expect(main(page).getByRole("link", { name: "Qué se cultiva en Meta, 2025" })).toHaveCount(0);
  // The year before does have rows.
  await page.goto("/markets/sectores?tema=cultivos&departamento=50&anio=2024");
  await expect(page.getByRole("region", { name: "Grupos de Meta" }).locator("tbody tr")).toHaveCount(harvest("50", 2024).size);
});

test("quien solo puede leer ve las cifras, sin guardarlas ni revisarlas", async ({ browser }) => {
  const page = await reader(browser);
  test.skip(!page, "Este servidor no tiene a nadie que solo lea.");
  await page!.goto("/markets/sectores?tema=cultivos&departamento=05");
  await expect(page!.getByRole("region", { name: "Grupos de Antioquia" }).locator("tbody tr")).toHaveCount(harvest("05", YEAR).size);
  await expect(button(main(page!), "Guardar en un caso nuevo")).toHaveCount(0);
  await expect(link(main(page!), "Datos por revisar")).toHaveCount(0);
  expect((await page!.goto("/markets/revision"))?.status()).toBe(403);
  await page!.context().close();
});

test("las páginas de sectores se entienden sin verlas y caben en un teléfono", async ({ page }) => {
  for (const address of [
    "/markets/sectores", "/markets/sectores?tema=cultivos&departamento=05", "/markets/sectores?tema=cultivos&departamento=05&otro=76",
    "/markets/sectores?tema=turismo&departamento=05&otro=68", "/markets/sectores?tema=cultivos&departamento=50",
    "/markets/sectores?tema=cultivos&departamento=05&grupo=nadie", "/markets/revision", "/markets/revision?ver=revisados",
  ]) {
    await page.goto(address);
    await look(page);
  }
});

/** Deciding where: finding a place, reading what the DANE says about it, comparing it and keeping it. */
import { expect } from "@playwright/test";
import { button, DEPARTMENTS, link, look, main, of, openCase, row, said, section, test, title, unique, written } from "./territory.js";

const POPULATION = 2026;
const LATEST = 2025;

test("un lugar cuyo nombre se repite se encuentra por su departamento y no toma cifras prestadas", async ({ page }) => {
  await page.goto("/markets");
  await expect(title(page, "Territorio")).toBeVisible();
  // Nobody has chosen a place, so none is shown.
  await expect(page.getByRole("heading", { name: "Lo esencial" })).toHaveCount(0);

  await page.getByLabel("Departamento o municipio").fill("san francisco");
  const found = page.getByRole("list", { name: "Lugares encontrados" });
  await expect(found.getByRole("link")).toHaveText(["San Francisco, Antioquia", "San Francisco, Cundinamarca", "San Francisco, Putumayo"]);
  await link(found, "San Francisco, Antioquia").click();

  await expect(title(page, "San Francisco")).toBeVisible();
  await expect(main(page)).toContainText("Municipio de Antioquia");
  await expect(row(section(page, "Lo esencial"), "Población")).toContainText("Sin dato");
  // The figure of the department is there, under its own name.
  const around = section(page, "Su departamento");
  await expect(around).toContainText("Estas cifras son de todo Antioquia, no solo de San Francisco");
  await expect(row(around, "Población")).toContainText(written(of(DEPARTMENTS["05"]!.population, POPULATION).total_population));
  await expect(section(page, "Todo el país")).toContainText("No dicen cómo es San Francisco en particular");
});

test("las cifras de un departamento son las que publicó el DANE, con su año", async ({ page }) => {
  for (const [code, name] of [["05", "Antioquia"], ["27", "Chocó"], ["91", "Amazonas"]] as const) {
    const published = DEPARTMENTS[code]!;
    await page.goto(`/markets/${code}`);
    await expect(title(page, name)).toBeVisible();
    const essential = section(page, "Lo esencial");
    await expect(row(essential, "Población")).toContainText(written(of(published.population, POPULATION).total_population));
    await expect(row(essential, "Población")).toContainText("2026, proyección");
    await expect(row(essential, "PIB por habitante")).toContainText(`$ ${written(of(published.gdp, LATEST).current_price_per_capita_cop)}`);
    await expect(row(essential, "PIB por habitante")).toContainText("2025, preliminar");
    // Nobody measured poverty in Amazonas. That is not a zero.
    const poverty = published.poverty ? `${written(of(published.poverty, LATEST).monetary_poverty_percent, 1)} %` : "Sin dato";
    await expect(row(essential, "Pobreza monetaria")).toContainText(poverty);
  }
  expect(DEPARTMENTS["91"]!.poverty).toBeUndefined();
});

test("un precio que el DANE dejó de publicar no pasa por actual", async ({ page }) => {
  await page.goto("/markets/27001");
  const prices = row(section(page, "Lo esencial"), "Cambio de precios en el mes");
  await expect(prices).toContainText("Sin dato");
  await expect(prices).toContainText("Publicado hasta dic 2018");
});

test("Bogotá es un solo lugar, aunque sea departamento y municipio", async ({ page }) => {
  await page.goto("/markets");
  await page.getByLabel("Departamento o municipio").fill("bogota");
  const found = page.getByRole("list", { name: "Lugares encontrados" });
  await expect(found.getByRole("link", { name: "Bogotá, D.C." })).toHaveCount(1);
  await found.getByRole("link", { name: "Bogotá, D.C." }).click();
  const people = written(of(DEPARTMENTS["11"]!.population, POPULATION).total_population);
  await expect(row(section(page, "Lo esencial"), "Población")).toContainText(people);
  // Its municipal code says the same instead of an empty row.
  await page.goto("/markets/11001");
  await expect(title(page, "Bogotá, D.C.")).toBeVisible();
  await expect(row(section(page, "Lo esencial"), "Población")).toContainText(people);
});

test("el mapa se colorea por otra cifra y su tabla ordena los departamentos", async ({ page }) => {
  await page.goto("/markets");
  await page.getByLabel("Colorear el mapa por").selectOption({ label: "Pobreza monetaria" });
  const map = page.getByRole("figure", { name: "Pobreza monetaria por departamento" });
  await map.getByText("Ver los datos").click();
  const measured = Object.values(DEPARTMENTS)
    .flatMap(({ poverty }) => (poverty ? of(poverty, LATEST).monetary_poverty_percent : []))
    .sort((a, b) => b - a);
  const cells = map.locator("tbody tr").filter({ hasText: "%" }).locator("td:last-child");
  await expect(cells).toHaveText(measured.map((value) => `${written(value, 1)} %`));
  // Those without a figure stay in the table, without a position.
  await expect(map.locator("tbody tr").filter({ hasText: "Sin dato" })).toHaveCount(33 - measured.length);

  const address = page.url();
  await map.locator("tbody").getByRole("link").first().click();
  await expect(section(page, "Lo esencial")).toBeVisible();
  // Someone who gets the address sees the same map.
  await page.goto(address);
  await expect(map).toBeVisible();
});

test("las direcciones de la aplicación anterior siguen llevando a su lugar", async ({ page }) => {
  for (const [address, path, heading] of [
    ["/markets?department=05&municipality=05001", "/markets/05001", "Medellín"],
    ["/markets?department=76", "/markets/76", "Valle del Cauca"],
    ["/markets/5001", "/markets/05001", "Medellín"],
    ["/markets?consumer_family=ECC", "/markets/consumo?familia=ECC", "Qué hacen y en qué gastan las personas"],
  ] as const) {
    await page.goto(address);
    await expect(title(page, heading)).toBeVisible();
    const { pathname, search } = new URL(page.url());
    expect(pathname + search).toBe(path);
  }
  expect((await page.goto("/markets/99999"))?.status()).toBe(404);
  await expect(main(page)).toContainText("Ese código no es de un departamento ni de un municipio de Colombia");
});

test("comparar departamentos deja fuera lo que no se puede comparar y dice por qué", async ({ page }) => {
  await page.goto("/markets/05");
  await link(page, "Comparar con otro lugar").click();
  await page.getByLabel(/^(Agrega|Con qué|Departamento)/).fill("valle del cauca");
  await page.getByRole("list", { name: "Lugares encontrados" }).getByRole("link", { name: /^Valle del Cauca/ }).click();
  await expect(title(page, "Antioquia y Valle del Cauca")).toBeVisible();

  const [here, there] = [DEPARTMENTS["05"]!, DEPARTMENTS["76"]!].map((one) => of(one.population, POPULATION).total_population);
  const table = section(page, "Lado a lado");
  await expect(row(table, "Población").getByRole("cell")).toHaveText([
    "Población", written(here!), written(there!), written(here! - there!), "2026, proyección",
  ]);

  // A municipality has other figures, so it never sits beside two departments.
  await page.goto(`${page.url()}&lugar=05001`);
  await expect(main(page)).toContainText("Medellín, Antioquia es un municipio y aquí comparas departamentos");
  await expect(title(page, "Antioquia y Valle del Cauca")).toBeVisible();

  await link(page, "Quitar Antioquia").click();
  await expect(page.getByRole("list", { name: "Lugares elegidos" }).getByRole("link")).toHaveText(["Valle del Cauca"]);

  await page.goto("/markets/comparar?lugar=05001&lugar=27001");
  await expect(row(section(page, "Lado a lado"), "Cambio de precios en el mes")).toContainText("Sin dato");
  await expect(section(page, "Lo que no se puede comparar")).toContainText("El DANE no publica esta cifra para Quibdó");
  await expect(section(page, "Lo que no se puede comparar")).toContainText("Traza las tiene por departamento, no por municipio");
});

test("lo que se guarda en un caso es lo que se veía, y otro lugar se agrega al mismo caso", async ({ page }) => {
  const [name, question] = [unique("Segunda sede"), "¿Dónde conviene abrir la segunda sede?"];
  await page.goto("/markets/guardar?lugar=05&lugar=76");
  await page.getByRole("checkbox", { name: "Economía por actividad" }).uncheck();
  await page.getByRole("checkbox", { name: "Unidades económicas" }).uncheck();
  await page.getByRole("checkbox", { name: "Pobreza e ingreso" }).uncheck();
  await page.getByRole("radio", { name: "Solo el último dato" }).check();
  await expect(page.getByRole("heading", { name: /^Economía por actividad/ })).toHaveCount(0);
  const seen = page.getByRole("region", { name: "Economía (PIB) de Antioquia y Valle del Cauca" });
  const figures = await seen.getByRole("cell").allInnerTexts();
  expect(figures.length).toBeGreaterThan(8);

  await page.getByLabel("Qué quieres decidir").fill(question);
  await page.getByLabel("Nombre del caso").fill(name);
  await button(page, "Guardar en un caso nuevo").click();
  await said(page, "Caso abierto con estas cifras");
  await expect(title(page, name)).toBeVisible();
  await expect(main(page)).toContainText(question);
  await expect(main(page).getByRole("region", { name: "Economía (PIB) de Antioquia y Valle del Cauca" }).getByRole("cell")).toHaveText(figures);

  await page.goto("/markets/guardar?lugar=68");
  await expect(title(page, "Guardar en un caso")).toBeVisible();
  await page.getByLabel("Caso de mercado").selectOption({ label: name });
  await button(page, "Agregar a ese caso").click();
  await said(page, "Cifras agregadas al caso");
  await expect(title(page, name)).toBeVisible();
  await expect(main(page)).toContainText("Santander");
  await expect(main(page)).toContainText("Valle del Cauca");
});

test("sin elegir un tema no hay nada que guardar", async ({ page }) => {
  await page.goto("/markets/guardar?lugar=05");
  for (const box of await page.getByRole("checkbox").all()) await box.uncheck();
  await expect(main(page)).toContainText("Elige al menos un tema");
  await page.getByRole("checkbox", { name: "Población", exact: true }).check();
  await expect(main(page)).not.toContainText("Elige al menos un tema");
});

test("un caso que cambió mientras tanto no se pisa", async ({ page, request }) => {
  const name = unique("Mercado que cambia");
  const { case_id: id } = await openCase(request, name);
  await page.goto("/markets/guardar?lugar=17");
  await page.getByLabel("Caso de mercado").selectOption({ label: name });
  // Someone else adds something to the case in the meantime.
  const other = await page.context().newPage();
  await other.goto("/markets/guardar?lugar=63");
  await other.getByLabel("Caso de mercado").selectOption({ label: name });
  await button(other, "Agregar a ese caso").click();
  await other.waitForURL(`**/cases/${id}/evidencia`);

  await button(page, "Agregar a ese caso").click();
  await expect(main(page).getByRole("alert")).toContainText("cambió");
  await page.goto(`/cases/${id}/evidencia`);
  await expect(main(page)).toContainText("Quindío");
  await expect(main(page)).not.toContainText("Caldas");
});

test("la búsqueda de arriba también encuentra municipios", async ({ page }) => {
  await page.goto("/markets");
  await page.getByLabel("Buscar en Traza").fill("rionegro");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/search\?q=rionegro/);
  const found = main(page).getByRole("listitem").filter({ hasText: "Municipio de Santander" });
  await found.getByRole("link", { name: "Rionegro" }).first().click();
  await expect(title(page, "Rionegro")).toBeVisible();
  await expect(main(page)).toContainText("Municipio de Santander");
});

test("las páginas de lugares se entienden sin verlas y caben en un teléfono", async ({ page }) => {
  for (const address of [
    "/markets", "/markets?q=san%20francisco&indicador=pobreza", "/markets/05", "/markets/05001", "/markets/11", "/markets/88",
    "/markets/colombia", "/markets/comparar", "/markets/comparar?lugar=05&lugar=76&lugar=11&lugar=68",
    "/markets/comparar?lugar=05001&lugar=27001", "/markets/guardar?lugar=05&lugar=76&periodo=todo",
  ]) {
    await page.goto(address);
    await look(page);
  }
});

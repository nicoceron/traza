/** Calculating with one's own numbers: no result without every number, what moves it, keeping it, correcting it and comparing it. */
import { expect, type Locator, type Page } from "@playwright/test";
import { button, link, look, main, reader, row, said, test, title, unique } from "./territory.js";

const group = (page: Page, name: string) => page.getByRole("group", { name, exact: true });
/** The figure in large type at the top of a result. */
const result = (page: Page) => main(page).getByRole("definition").first();

/** Writes a number, and why, in its part of the form. */
async function put(page: Page, name: string, label: string, value: string, why?: string) {
  await group(page, name).getByLabel(label).fill(value);
  if (why) await group(page, name).getByLabel("Por qué este valor").fill(why);
}

async function calculate(page: Page, name = "Calcular") {
  await button(page, name).click();
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
}

/** A mistake is told beside its field, and that is where the person is taken. */
async function wrong(page: Page, field: Locator, message: string) {
  await calculate(page);
  await expect(field).toBeFocused();
  await expect(field).toHaveAccessibleDescription(new RegExp(message.replace(/[.%]/g, "\\$&")));
  await expect(button(page, "Cambiar los datos")).toHaveCount(0);
}

async function start(page: Page, calculation: string, place: string, name: string, from: string, until: string) {
  await page.goto("/scenarios");
  await link(main(page), calculation).click();
  await expect(title(page, calculation)).toBeVisible();
  await page.getByLabel("Nombre del escenario").fill(name);
  await page.getByRole("textbox", { name: "Qué quieres saber" }).fill("¿Cuánto necesitamos?");
  await page.getByLabel("Lugar", { exact: true }).fill(place);
  await page.getByLabel("Desde", { exact: true }).fill(from);
  await page.getByLabel("Hasta", { exact: true }).fill(until);
}

/** `1.200 × 2,5 × 2 ÷ 10 × 1,08 = 648` litres of paint, with everything filled in. */
async function paint(page: Page, name: string) {
  await start(page, "Cuánta pintura se necesita", "Bogotá, D.C.", name, "2027-01-01", "2027-03-31");
  await page.getByLabel("Qué construcción es").fill("Bloque norte, 24 apartamentos");
  await page.getByRole("radio", { name: "Superficie que ya existe y se midió" }).check();
  await page.getByLabel("Qué parte se pinta y cuál no").fill("Muros por dentro");
  await put(page, "Área", "Cuánto, en m²", "1.200", "Medida en obra");
  await put(page, "Superficie pintable", "Cuántos m² por m²", "2,5", "Muros y techos");
  await put(page, "Manos de pintura", "Cuántas manos", "2", "Lo que pide la ficha");
  await put(page, "Rendimiento de la pintura", "Cuántos m² por litro y mano", "10", "Ficha del producto");
  await put(page, "Desperdicio", "Qué porcentaje", "8", "Experiencia");
}

/** Calculates the paint and keeps it in a case of its own. Returns the address of what was kept. */
async function keepPaint(page: Page, name: string) {
  await paint(page, name);
  await calculate(page);
  await button(page, "Guardar en un caso nuevo").click();
  await page.waitForURL(/case_id=/);
  await expect(result(page)).toHaveText("648 litros");
  return page.url();
}

test("no hay resultado mientras falte un dato, y un dato en blanco no cuenta como cero", async ({ page }) => {
  await paint(page, unique("Pintura del bloque norte"));
  const coats = group(page, "Manos de pintura").getByLabel("Cuántas manos");
  await coats.fill("");
  await calculate(page);
  await expect(coats).toBeFocused();
  await expect(button(page, "Cambiar los datos")).toHaveCount(0);
  await coats.fill("0");
  await wrong(page, coats, "Este dato debe ser mayor que cero.");
  await coats.fill("dos");
  await wrong(page, coats, "Escribe un número positivo, sin letras.");
  await coats.fill("2");
  const until = page.getByLabel("Hasta", { exact: true });
  await until.fill("2026-01-31");
  await wrong(page, until, "El periodo debe terminar después de empezar.");
  await until.fill("2027-03-31");
  await group(page, "Superficie pintable").getByLabel("Mínimo").fill("2");
  await group(page, "Superficie pintable").getByLabel("Máximo").fill("3");
  await calculate(page);

  await expect(result(page)).toHaveText("648 litros");
  await expect(main(page)).toContainText("Área × superficie pintable × manos ÷ rendimiento de la pintura × (1 + desperdicio)");
  await expect(main(page)).toContainText("1.200 × 2,5 × 2 ÷ 10 × (1 + 8 %) = 648 litros");
  await expect(row(page.getByRole("region", { name: "Datos y supuestos" }), "Área").getByRole("cell")).toHaveText(["Área", "1.200 m²", "Supuesto", "Medida en obra"]);
  // Between 2 and 3 m² per m² with the rest still: 518.4 and 777.6 litres.
  await expect(main(page)).toContainText("El dato que más lo mueve es Superficie pintable");
  await expect(page.getByRole("img", { name: /^648 litros, Superficie pintable.*Entre 518,4 litros y 777,6 litros$/ })).toBeVisible();
  await expect(main(page)).toContainText("no son un margen de error");
});

test("probar otro número deja todo lo demás, y volver atrás trae lo que se escribió", async ({ page }) => {
  const name = unique("Pintura para probar");
  await paint(page, name);
  await calculate(page);
  await expect(result(page)).toHaveText("648 litros");
  await page.getByLabel("Área, en m²").fill("2.400");
  await calculate(page, "Calcular con estos números");
  await expect(result(page)).toHaveText("1.296 litros");
  await expect(title(page, name)).toBeVisible();

  await page.goBack();
  await expect(result(page)).toHaveText("648 litros");
  await page.goBack();
  await expect(page.getByLabel("Nombre del escenario")).toHaveValue(name);
  await expect(group(page, "Área").getByLabel("Cuánto, en m²")).toHaveValue("1.200");
  await expect(group(page, "Desperdicio").getByLabel("Por qué este valor")).toHaveValue("Experiencia");
  await page.goForward();
  await expect(result(page)).toHaveText("648 litros");
  await button(page, "Cambiar los datos").click();
  await expect(page.getByLabel("Qué construcción es")).toHaveValue("Bloque norte, 24 apartamentos");
});

test("un escenario guardado se corrige y el caso conserva la versión anterior", async ({ page }) => {
  const name = unique("Pintura del conjunto");
  const first = await keepPaint(page, name);
  await expect(main(page)).toContainText("Versión 1");
  await link(main(page), "Corregir el escenario").click();
  await expect(page.getByLabel("Nombre del escenario")).toHaveValue(name);
  await put(page, "Área", "Cuánto, en m²", "2.400");
  await calculate(page);
  await expect(main(page)).toContainText("El escenario guardado dice 648 litros. Ahora da 648 litros más, un 100 %.");
  // The number that changed needs someone to say where it comes from.
  const changed = group(page, "Confirma de dónde sale cada dato que cambió").getByRole("checkbox");
  await expect(changed).toHaveCount(1);
  await button(page, "Guardar la corrección").click();
  await expect(changed).toBeFocused();
  await changed.check();
  await button(page, "Guardar la corrección").click();
  await page.waitForURL((url) => url.href !== first && url.searchParams.has("case_id"));
  await expect(result(page)).toHaveText("1.296 litros");
  await expect(main(page)).toContainText("Versión 2");
  const now = page.url();

  await link(main(page), name).click();
  await expect(title(page, name)).toBeVisible();
  await page.goto(`${new URL(page.url()).pathname}/evidencia`);
  await expect(main(page)).toContainText("1.296 litros");
  await expect(main(page)).not.toContainText("648 litros");
  // The first address still opens what was kept then, and says that there is something newer.
  await page.goto(first);
  await expect(result(page)).toHaveText("648 litros");
  await expect(main(page).getByRole("link", { name: /versión|escenario/i }).first()).toBeVisible();
  await page.goto(now);
  await expect(result(page)).toHaveText("1.296 litros");
});

test("dos personas que corrigen lo mismo no se pisan", async ({ page }) => {
  await keepPaint(page, unique("Pintura a dos manos"));
  await link(main(page), "Corregir el escenario").click();
  const other = await page.context().newPage();
  await other.goto(page.url());
  for (const [tab, area] of [[page, "1.300"], [other, "1.400"]] as const) {
    await put(tab, "Área", "Cuánto, en m²", area);
    await calculate(tab);
    await tab.getByRole("checkbox", { name: /^Área/ }).check();
  }
  await button(page, "Guardar la corrección").click();
  await page.waitForURL(/case_id=/);
  await button(other, "Guardar la corrección").click();
  await expect(main(other).getByRole("alert")).toBeVisible();
  // What the second person wrote is still there, ready to be kept somewhere else.
  await calculate(other, "Cambiar los datos");
  await expect(group(other, "Área").getByLabel("Cuánto, en m²")).toHaveValue("1.400");
  await calculate(other);
  await expect(main(other)).toContainText("El caso ya no usa el escenario que corriges");
  await expect(button(other, "Guardar la corrección")).toHaveCount(0);
  await expect(button(other, "Guardar en un caso nuevo")).toBeVisible();
});

test("un costo sin impuestos los suma una sola vez", async ({ page }) => {
  await start(page, "Cuánto cuesta cada unidad entregada", "Bogotá, D.C.", unique("Sillas para una oficina"), "2027-01-01", "2027-01-31");
  await page.getByLabel(/Qué producto y para quién/).fill("Silla de oficina para una empresa");
  await page.getByLabel("Unidad que entregas").fill("silla");
  await page.getByLabel(/Dónde y cómo se entrega/).fill("Bodega del cliente en Bogotá");
  await put(page, "Unidades entregadas", "Cuántas", "100", "El pedido");
  await put(page, "Producto", "Cuánto cuesta en total", "20.000.000", "Cotización");
  await put(page, "Flete", "Cuánto cuesta en total", "1.500.000", "Cotización");
  await group(page, "Producto").getByRole("radio", { name: "Sin impuestos" }).check();
  await group(page, "Flete").getByRole("radio", { name: "No lleva impuestos" }).check();
  await calculate(page);
  await expect(main(page)).toContainText("Este costo va sin impuestos. Agrega el impuesto que se le suma, o cambia esta respuesta.");

  await calculate(page, "Agregar impuesto");
  await expect(group(page, "Producto").getByLabel("Cuánto cuesta en total")).toHaveValue("20.000.000");
  await group(page, "Impuesto").getByLabel("Qué impuesto es").fill("IVA");
  await put(page, "Impuesto", "Cuánto es en total", "3.800.000", "19 % del producto");
  await group(page, "Impuesto").getByRole("checkbox", { name: "Flete" }).check();
  await calculate(page);
  await expect(main(page)).toContainText("Cobra el impuesto una sola vez, y solo sobre los costos que marcaste sin impuestos.");
  await group(page, "Impuesto").getByRole("checkbox", { name: "Flete" }).uncheck();
  await group(page, "Impuesto").getByRole("checkbox", { name: "Producto" }).check();
  await calculate(page);
  // (20.000.000 + 1.500.000 + 3.800.000) ÷ 100
  await expect(result(page)).toHaveText(/^\$\s253\.000$/);
  await expect(main(page)).toContainText("por silla");
});

test("un dato de otro lugar entra solo si se dice de dónde es, y así queda escrito", async ({ page }) => {
  await start(page, "Cuánta ropa se lava", "Antioquia", unique("Lavado de un hotel"), "2027-01-01", "2027-01-31");
  await page.getByLabel(/Qué hotel o qué hoteles/).fill("Hotel de muestra, 40 habitaciones");
  await put(page, "Habitaciones", "Cuántas habitaciones", "40,5", "Las que tiene");
  await put(page, "Días de operación", "Cuántos días", "45", "Enero completo");
  await put(page, "Ocupación", "Qué porcentaje", "160", "Lo publicado");
  await put(page, "Ropa por habitación", "Cuántos kg por noche", "3,5", "Lo que dice la gobernanta");
  await wrong(page, group(page, "Habitaciones").getByLabel("Cuántas habitaciones"), "Escribe un número entero.");
  await put(page, "Habitaciones", "Cuántas habitaciones", "40");
  await wrong(page, group(page, "Ocupación").getByLabel("Qué porcentaje"), "Un porcentaje va de 0 a 100.");
  await put(page, "Ocupación", "Qué porcentaje", "60");
  await wrong(page, group(page, "Días de operación").getByLabel("Cuántos días"), "Hay más días de operación que días en el periodo.");
  await put(page, "Días de operación", "Cuántos días", "31");

  const occupancy = group(page, "Ocupación");
  await occupancy.getByLabel("De dónde sale").selectOption({ label: "Una fuente de otro lugar o grupo" });
  await occupancy.getByLabel("Dónde se puede revisar").fill("https://www.dane.gov.co");
  await occupancy.getByLabel("Qué fuente es").fill("Encuesta de alojamiento");
  await occupancy.getByLabel("De qué fecha o versión").fill("Boletín de 2025");
  await wrong(page, occupancy.getByLabel("De qué lugar es el dato"), "Di de qué otro lugar o de qué otro grupo es este dato.");
  await occupancy.getByLabel("De qué lugar es el dato").fill("Cartagena");
  await calculate(page);
  // 40 × 31 × 60 % × 3,5
  await expect(result(page)).toHaveText("2.604 kg");
  const numbers = page.getByRole("region", { name: "Datos y supuestos" });
  await expect(row(numbers, "Ocupación")).toContainText("Cartagena");
  await expect(row(numbers, "Ocupación")).toContainText("Encuesta de alojamiento");
  await expect(row(numbers, "Habitaciones")).toContainText("Supuesto");
});

test("dos escenarios se comparan solo si responden lo mismo", async ({ page }) => {
  const [small, large] = [unique("Pintura del bloque sur"), unique("Pintura del bloque oriental")];
  await keepPaint(page, small);
  await page.getByLabel("Área, en m²").fill("2.400");
  await calculate(page, "Calcular con estos números");
  await calculate(page, "Cambiar los datos");
  await page.getByLabel("Nombre del escenario").fill(large);
  await calculate(page);
  await button(page, "Guardar en un caso nuevo").click();
  await expect(title(page, large)).toBeVisible();

  await page.goto("/scenarios/comparar");
  const [first, second] = [page.getByLabel("Primer escenario"), page.getByLabel("Segundo escenario")];
  const choose = async (one: string, two: string) => {
    for (const [select, name] of [[first, one], [second, two]] as const) {
      const option = select.locator("option").filter({ hasText: name });
      await select.selectOption((await option.getAttribute("value"))!);
    }
    await calculate(page, "Comparar");
  };
  await choose(small, small);
  await expect(main(page)).toContainText("Elegiste el mismo escenario dos veces");
  await choose(small, large);
  await expect(main(page)).toContainText("648 litros");
  await expect(main(page)).toContainText("1.296 litros");
  await expect(main(page)).toContainText("100 %");
  await expect(row(main(page), "Área")).toContainText("1.200 m²");
  await expect(row(main(page), "Área")).toContainText("2.400 m²");
  await look(page);
});

test("quien solo puede leer calcula, pero no guarda en ningún caso", async ({ browser }) => {
  const page = await reader(browser);
  test.skip(!page, "Este servidor no tiene a nadie que solo lea.");
  await paint(page!, unique("Pintura de prueba"));
  await calculate(page!);
  await expect(result(page!)).toHaveText("648 litros");
  await expect(main(page!)).toContainText("Tu rol permite calcular, no guardar en casos.");
  await expect(button(page!, "Guardar en un caso nuevo")).toHaveCount(0);
  await page!.context().close();
});

test("las páginas de escenarios se entienden sin verlas y caben en un teléfono", async ({ page }) => {
  for (const address of [
    "/scenarios", "/scenarios/nuevo?calculo=paint&lugar=05", "/scenarios/nuevo?calculo=laundry", "/scenarios/nuevo?calculo=delivered_cost",
    "/scenarios/comparar",
  ]) {
    await page.goto(address);
    await look(page);
  }
  await keepPaint(page, unique("Pintura para mirar"));
  await look(page);
  await link(main(page), "Corregir el escenario").click();
  await put(page, "Área", "Cuánto, en m²", "1.250");
  await calculate(page);
  await look(page);
  expect((await page.goto("/scenarios/nuevo?calculo=pan"))?.status()).toBe(400);
  expect((await page.goto("/scenarios/abrir?caso=case_no_existe&escenario=scenario-nada"))?.status()).toBe(404);
});

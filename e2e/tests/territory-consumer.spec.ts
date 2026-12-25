/** What surveys say about people: finding a question, reading it well, keeping it, and knowing what nobody answers. */
import { expect } from "@playwright/test";
import {
  button, figures, link, look, main, reader, row, said, section, test, title, unique, written, type Figure,
} from "./territory.js";

/** `12,2 % de 11,7 a 12,7 %`, as a cell reads. */
const interval = ({ value, confidence_interval: range }: Figure) =>
  `${written(value, 1)} % de ${written(range!.lower, 1)} a ${written(range!.upper, 1)} %`;

/** The published figures of one activity: everyone, men and women, each with its interval. */
const published = (label: string, scope: string, place = "Total nacional") =>
  ["Total", "Hombre", "Mujer"].map((cohort) => {
    const own = figures().filter((one) => one.label === label && one.geographic_scope === scope);
    return interval(own.find((one) => one.cohort?.label === cohort && one.geography?.label === place)!);
  });

const PETS = "Cuidar mascotas (participación) (%)";
const CARE = "Participación en actividades de cuidado a menores de 5 años pertenecientes al hogar";
const COMPLETE = "eight_regions_2024_2025";
const COMPARABLE = "comparable_previous_waves_2024_2025";

test("una pregunta se encuentra con las palabras de la gente y trae intervalo, población y periodo", async ({ page }) => {
  await page.goto("/markets/consumo");
  const search = page.getByRole("searchbox", { name: "Qué te interesa" });
  // Someone who starts with a question mark has not asked anything yet.
  await search.fill("¿");
  await expect(page).toHaveURL(/q=/);
  await expect(page.getByRole("heading", { name: "Temas", exact: true })).toBeVisible();
  // A whole question is about its topic, not about the words that every survey has.
  await search.fill("¿cuántas personas tienen mascotas?");
  await expect(page.getByRole("heading", { name: "2 preguntas con cifras" })).toBeVisible();
  await expect(main(page).getByRole("heading", { level: 3 })).toHaveText(["Cuidar mascotas", "Hogares con al menos una mascota"]);
  await link(main(page), "Cuidar mascotas").click();

  await expect(title(page, "Cuidar mascotas")).toBeVisible();
  await expect(main(page)).toContainText("No se puede filtrar por municipio");
  const people = section(page, "Cuántas personas lo hacen");
  await expect(people).toContainText("Porcentaje de la población de 10 años y más, en 2024 a 2025");
  await expect(people).toContainText("intervalo con 95 % de confianza");
  const cells = row(people, "Porcentaje").getByRole("cell");
  await expect(cells).toHaveText(["Porcentaje", ...published(PETS, COMPLETE)], { useInnerText: true });

  // The DANE calculated the survey twice, and the two results never share a table.
  await link(main(page), "Comparable con encuestas anteriores").click();
  await expect(people).toContainText("Deja por fuera la Orinoquía y la Amazonía");
  await expect(cells).toHaveText(["Porcentaje", ...published(PETS, COMPARABLE)], { useInnerText: true });
  expect(published(PETS, COMPARABLE)).not.toEqual(published(PETS, COMPLETE));
});

test("una cifra de Bogotá no pasa por una del país ni gana una confianza que nadie publicó", async ({ page }) => {
  await page.goto("/markets/consumo?q=mascotas");
  await link(main(page), "Hogares con al menos una mascota").click();
  await expect(main(page)).toContainText("Solo describe los lugares que nombra");
  await expect(main(page)).toContainText("El DANE no dice con qué nivel de confianza lo calculó");
  await expect(main(page)).toContainText("Porcentaje de los hogares de Bogotá urbana, en 2021");
  await expect(main(page).getByRole("table").getByRole("row")).toHaveCount(2);
  await expect(row(main(page), "Bogotá, zona urbana")).toBeVisible();
});

test("las filas marcadas llegan al caso con su intervalo, su población y su periodo", async ({ page }) => {
  await page.goto("/markets/consumo?q=menores%20de%205");
  await link(main(page), "Cuidado de menores de 5 años del hogar").click();
  const care = page.url();
  // Without a mark there is nothing to keep, and there is a way back.
  await button(page, "Guardar las filas marcadas").click();
  await expect(page.getByRole("heading", { name: "No marcaste ninguna fila" })).toBeVisible();
  await link(main(page), "Volver a las cifras").click();
  await expect(title(page, "Cuidado de menores de 5 años del hogar")).toBeVisible();

  const people = page.getByRole("region", { name: "Cuántas personas lo hacen, por lugar" });
  await people.getByRole("checkbox", { name: "Caribe" }).check();
  await people.getByRole("checkbox", { name: "Bogotá" }).check();
  const kept = await Promise.all(["Caribe", "Bogotá"].map((place) => row(people, place).getByRole("cell").allInnerTexts()));
  expect(kept[0]!.map((text) => text.replace(/\s+/g, " ").trim())).toEqual([
    "Caribe", ...published(CARE, COMPLETE, "Caribe"),
  ]);
  await button(page, "Guardar las filas marcadas").click();
  await expect(title(page, "Guardar en un caso")).toBeVisible();
  // Changing one's mind leads to the same question.
  await expect(link(main(page), "Cambiar las filas")).toHaveAttribute("href", new RegExp(`^${new URL(care).pathname}`));

  const [name, question] = [unique("Guardería"), "¿En qué región hay más niños por cuidar?"];
  await page.getByLabel("Qué quieres decidir").fill(question);
  await page.getByLabel("Nombre del caso").fill(name);
  await button(page, "Guardar en un caso nuevo").click();
  await said(page, "Caso abierto con estas cifras");
  await expect(title(page, name)).toBeVisible();
  await expect(main(page)).toContainText(question);
  const table = main(page).getByRole("region", { name: "Cuántas personas lo hacen, por lugar" });
  await expect(table.getByRole("cell")).toHaveText(kept.flat(), { useInnerText: true });
  await expect(main(page)).toContainText("población de 10 años y más, en 2024 a 2025");

  await page.goto("/markets/consumo?q=mascotas");
  await link(main(page), "Hogares con al menos una mascota").click();
  await page.getByRole("checkbox", { name: "Bogotá, zona urbana" }).check();
  await button(page, "Guardar las filas marcadas").click();
  await page.getByLabel("Caso de mercado").selectOption({ label: name });
  await button(page, "Agregar a ese caso").click();
  await said(page, "Cifras agregadas al caso");
  await expect(title(page, name)).toBeVisible();
  await expect(page.getByRole("heading", { name: /Hogares con al menos una mascota/ })).toBeVisible();
  await expect(table).toBeVisible();
});

test("cada comprador recibe lo que los datos responden y lo que nadie publica", async ({ page }) => {
  await page.goto("/markets/respuestas");
  const answers = page.getByRole("region", { name: "Qué responden los datos públicos" });
  // Nobody has said whom they sell to, so there is no answer yet.
  await expect(answers).toHaveCount(0);

  await link(main(page), "Entidades públicas").click();
  await expect(row(answers, "¿Qué compran las entidades públicas?")).toContainText("Sí responde");
  await expect(row(answers, "¿Quién vive ahí y qué se produce?")).toContainText("Solo da contexto");
  await expect(row(answers, "¿Cuánto se vende de verdad?")).toContainText("No hay fuente");
  await expect(main(page)).toContainText("Las encuestas del DANE. Preguntan a hogares y personas, no a entidades");

  await link(main(page), "Hogares y personas").click();
  await expect(row(answers, "¿Cuánto gastan?")).toContainText("No son ventas de hoy");
  await expect(row(answers, "¿Cuánto se vende de verdad?")).toContainText("No hay fuente");
  await expect(main(page)).toContainText("Las compras del Estado. No dicen qué compran los hogares");

  await link(main(page), "Empresas").click();
  // One figure about small businesses never becomes an answer about every company.
  await expect(row(answers, "¿Cuántos lo tienen, lo usan o lo hacen?")).toContainText("No describe a empresas más grandes");
  await expect(answers).not.toContainText("Sí responde");
  await expect(row(answers, "¿Qué pasaría si se cumplen mis supuestos?")).toContainText("no para predecir");
  await page.getByRole("searchbox", { name: "Actividad o código CIIU" }).fill("panadería");
  await link(main(page), "Elaboración de productos de panadería").click();
  // The group of activities is wider than bakeries, and the page says so.
  await expect(main(page)).toContainText("junto con otras actividades");
});

test("una encuesta sin cifras es una fuente por explorar y nunca da un número", async ({ page }) => {
  await page.goto("/markets/encuestas");
  await page.getByRole("searchbox", { name: "Tema o nombre de la encuesta" }).fill("ingresos");
  await button(main(page), "Buscar").click();
  const found = main(page).getByRole("listitem").filter({ hasText: "Gran Encuesta Integrada de Hogares, 2026" });
  await expect(found).toContainText("Fuente por explorar");
  // The ones with figures go first.
  await expect(main(page).getByRole("heading", { level: 3 }).first()).toHaveText("Encuesta de Micronegocios, 2025");
  await link(found, "1 pregunta de su cuestionario lo menciona").click();

  await expect(page.getByRole("heading", { name: "Es una fuente por explorar" })).toBeVisible();
  await expect(main(page)).toContainText("Traza no tiene resultados de esta encuesta");
  const asked = page.getByRole("region", { name: "Preguntas del cuestionario" });
  await expect(row(asked, "Ingreso laboral antes de descuentos el mes pasado")).toContainText("P6500");
  await expect(main(page)).not.toContainText("%");
  await expect(button(main(page), "Guardar las filas marcadas")).toHaveCount(0);

  await page.getByRole("searchbox", { name: "Buscar en las preguntas" }).fill("");
  await expect(asked.locator("tbody tr")).toHaveCount(7);
  expect((await page.goto("/markets/encuestas/no-existe"))?.status()).toBe(404);
});

test("un caso de mercado empieza con lo que dicen las encuestas de su producto", async ({ page }) => {
  const open = async (product: string) => {
    await page.goto("/cases/nuevo?tipo=market");
    await page.getByLabel("Título").fill(unique(`Mercado de ${product}`));
    await page.getByLabel("Qué quieres decidir").fill(`¿Hay mercado para ${product}?`);
    await page.getByLabel(/^Producto o servicio/).fill(product);
    await button(page, "Abrir el caso").click();
    await page.waitForURL(/\/cases\/case_/);
    await page.goto(`${new URL(page.url()).pathname.split("/").slice(0, 3).join("/")}/evidencia`);
  };
  await open("mascotas");
  await expect(page.getByRole("heading", { name: "Encuestas sobre mascotas" })).toBeVisible();
  const cells = row(main(page).getByRole("region", { name: "Cuántas personas lo hacen" }), "Porcentaje").getByRole("cell");
  await expect(cells).toHaveText(["Porcentaje", ...published(PETS, COMPLETE)], { useInnerText: true });

  // Nobody measures it. The case says so instead of borrowing a figure.
  await open("drones de carga");
  await expect(main(page)).toContainText("Ninguna de las encuestas que Traza tiene revisadas mide «drones de carga»");
  await expect(main(page).getByRole("table")).toHaveCount(0);
});

test("quien solo puede leer ve las cifras, sin nada que marcar ni guardar", async ({ browser }) => {
  const page = await reader(browser);
  test.skip(!page, "Este servidor no tiene a nadie que solo lea.");
  await page!.goto("/markets/consumo?q=mascotas");
  await link(main(page!), "Cuidar mascotas").click();
  await expect(row(section(page!, "Cuántas personas lo hacen"), "Porcentaje")).toContainText(published(PETS, COMPLETE)[0]!.split(" de ")[0]!);
  await expect(main(page!).getByRole("checkbox")).toHaveCount(0);
  await expect(button(main(page!), "Guardar las filas marcadas")).toHaveCount(0);
  await page!.context().close();
});

test("las páginas de encuestas se entienden sin verlas y caben en un teléfono", async ({ page }) => {
  for (const address of [
    "/markets/consumo", "/markets/consumo?q=mascotas", "/markets/consumo?q=drones", "/markets/consumo/cc6b473d95bb",
    "/markets/consumo/e195ae902998", "/markets/respuestas", "/markets/respuestas?comprador=public_institutions",
    "/markets/respuestas?comprador=households", "/markets/respuestas?comprador=private_businesses&actividad=1081",
    "/markets/encuestas", "/markets/encuestas?q=ingresos", "/markets/encuestas/900?q=ingresos", "/markets/encuestas/910",
  ]) {
    await page.goto(address);
    await look(page);
  }
});

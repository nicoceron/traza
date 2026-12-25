/** Investigations, from a question to records that stay in a case. */
import { expect, test } from "@playwright/test";
import {
  approve, CLEANING, CONTRACTS, decide, ended, idOf, investigate, lines, look, main, METHODS, openCase, person, PLANS,
  press, PROCESSES, propose, said, section, SECTORS, standing, tab, title, unfold, unique, word,
} from "./research.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

const ASKED = "Esto se va a consultar";
const LEFT_OUT = "Esto queda sin responder";
/** What the invented contracts and processes about cleaning buy. */
const SUPPLIES = "Suministro de insumos de aseo y desinfección hospitalaria";

test("a question becomes a plan, and only what a person leaves in it is asked", async ({ page }) => {
  await propose(page, CLEANING);
  const steps = lines(section(page, ASKED));
  await expect(steps).toHaveCount(5);
  await page.getByRole("link", { name: `Quitar ${SECTORS}` }).click();
  await expect(steps).toHaveCount(4);
  await expect(section(page, LEFT_OUT)).toContainText(SECTORS);
  await page.getByRole("link", { name: `Volver a poner ${SECTORS}` }).click();
  await expect(steps).toHaveCount(5);
  await expect(section(page, LEFT_OUT)).toHaveCount(0);

  // What was taken out stays out when somebody changes what to look for.
  await page.getByRole("link", { name: `Quitar ${SECTORS}` }).click();
  await page.getByRole("link", { name: `Quitar ${METHODS}` }).click();
  await expect(steps).toHaveCount(3);
  await page.getByLabel("Año", { exact: true }).selectOption("2024");
  await expect(steps.last()).toContainText("¿Qué contratos firmados en 2024 en Antioquia mencionan «aseo»?");
  await expect(steps).toHaveCount(3);
  await page.getByLabel("Año", { exact: true }).selectOption("2025");
  await expect(steps.last()).toContainText("firmados en 2025");

  await approve(page);
  await expect(standing(page)).toHaveText("Terminada");
  await expect(title(page)).toHaveText(CLEANING);
  await expect(main(page)).toContainText("Estos resultados son de ejemplo, inventados.");
  await expect(main(page)).toContainText("SECOP II no tiene planes de compra de 2025 con «aseo».");
  await expect(main(page)).toContainText("SECOP II tiene 4 contratos de 2025 con «aseo» en Antioquia.");
  await expect(lines(section(page, "Lo que no se consultó"))).toHaveText([new RegExp(METHODS), new RegExp(SECTORS)]);
  await tab(page, "Registros");
  await expect(page.getByRole("heading", { name: "8 registros" })).toBeAttached();
  await expect(main(page).getByRole("table")).toHaveCount(2);
});

test("every name in an answer opens the record that says it", async ({ page }) => {
  await investigate(page, CLEANING);
  await section(page, "¿Qué contratos firmados en 2025 en Antioquia mencionan «aseo»?").getByRole("link", { name: SUPPLIES }).click();
  await expect(title(page)).toHaveText(SUPPLIES);
  await expect(page.locator("main .lead")).toHaveText(/^CO1\.PCCNTR\.\d+$/);
  const facts = page.locator("main dl").first();
  await expect(facts).toContainText("Hospital San Ejemplo ESE");
  await expect(facts).toContainText(/Fecha de firma\s*\d{1,2} \w{3} 2025/);
  const how = await unfold(page, "Cómo se leyó");
  await expect(how).toContainText("Huella de este registro");
  await expect(how.locator("code").last()).toHaveText(/^[0-9a-f]{64}$/);
  await page.getByRole("link", { name: "Ver quién compra" }).click();
  await expect(title(page)).toHaveText("Hospital San Ejemplo ESE");

  // An answer without records says how it was looked for.
  await page.goBack();
  await page.getByRole("navigation", { name: "Ruta" }).getByRole("link", { name: CLEANING }).click();
  await page.getByRole("link", { name: "Ver cómo se buscó" }).click();
  await expect(main(page)).toContainText("Palabras que se buscaron");
  await expect(main(page)).toContainText(/Registros encontrados\s*0/);
});

test("the records can be read in a table, by date, on the map and by who buys", async ({ page }) => {
  await investigate(page, CLEANING);
  await tab(page, "Registros");
  const found = (text: string) => expect(page.locator("#registros h2.sr")).toHaveText(text);
  const view = (name: string) => page.locator("#registros").getByRole("link", { name, exact: true }).click();
  await found("11 registros");
  await page.getByRole("combobox", { name: "Consulta" }).selectOption({ label: CONTRACTS });
  await found("4 registros");
  await expect(main(page).getByRole("table").getByRole("row")).toHaveCount(5);

  await view("Por fecha");
  const days = await page.locator("#registros time").evaluateAll((all) => all.map((one) => one.getAttribute("datetime") ?? ""));
  expect(days).toHaveLength(4);
  expect(days).toEqual([...days].sort().reverse());
  expect(days.every((day) => day.startsWith("2025-"))).toBe(true);

  await view("Por comprador");
  const buyer = page.locator("#registros section", { hasText: "Hospital San Ejemplo ESE" });
  await expect(lines(buyer)).toHaveCount(4);

  await view("En el mapa");
  await expect(main(page).getByText("Registros por departamento de quien compra")).toBeVisible();
  await page.locator("#registros").getByRole("link", { name: "Antioquia" }).last().click();
  await expect(page).toHaveURL(/lugar=05/);
  await found("4 registros");

  await view("Tabla");
  await page.getByRole("searchbox", { name: "Que digan" }).fill("terminado");
  await found("1 registro");
  await expect(main(page).getByRole("table")).toContainText("CO1.PCCNTR.99010018");
  await page.getByRole("searchbox", { name: "Que digan" }).fill("ferrocarril");
  await expect(main(page).getByRole("heading", { name: "Ningún registro dice eso" })).toBeVisible();
});

test("a company known by its name is chosen among the ones found, and every plan stays", async ({ page }) => {
  await propose(page, "¿Qué empresa es Papeles del Llano y qué le vendió al Estado en 2025?");
  await page.getByLabel(/^Empresa/).fill("Papeles del Llano");
  await expect(section(page, LEFT_OUT)).toContainText("Para ver sus contratos falta el NIT.");
  const path = await approve(page);
  await expect(main(page)).toContainText("Escoge la empresa que buscas");
  await main(page).getByRole("link", { name: "Papeles del Llano SAS", exact: true }).last().click();
  await expect(title(page)).toHaveText("Cambiar el plan");
  await expect(page.getByLabel(/^NIT de la empresa/)).toHaveValue("999.000.101-0");
  await approve(page);
  await expect(main(page)).toContainText(/3 contratos.*\$\s99\.500\.000/);

  // The same plan can be asked again, and nothing of what was asked before goes away.
  await press(page, "Consultar de nuevo");
  await ended(page);
  await tab(page, "Plan");
  await expect(main(page)).toContainText("Versión 2 de 2.");
  await expect(main(page).getByRole("region", { name: "Veces que se consultó" }).getByRole("row")).toHaveCount(4);
  await page.getByRole("link", { name: "Versión 1", exact: true }).click();
  await expect(main(page)).toContainText("Versión 1 de 2.");
  await expect(section(page, "Lo que se consulta")).not.toContainText("999.000.101");
  await main(page).getByRole("region", { name: "Veces que se consultó" }).getByRole("link").last().click();
  await expect(main(page)).toContainText("Esta consulta es del");
  await expect(page.getByRole("button", { name: "Consultar de nuevo" })).toHaveCount(0);
  await page.getByRole("link", { name: "Ver la última" }).click();
  await expect(page).toHaveURL(new RegExp(`${idOf(path)}$`));

  // Approving twice what was already approved changes nothing.
  await page.getByRole("link", { name: "Cambiar el plan" }).click();
  await expect(main(page)).toContainText("Es el mismo plan que ya aprobaste.");
  await expect(page.getByRole("button", { name: "Aprobar y empezar" })).toHaveCount(0);
});

test("records go to a case as they were read, and its decision waits again", async ({ page, browser }) => {
  const name = unique("Aseo de la sede");
  const work = await openCase(page.request, { title: name });
  await decide(page, work, "Rechazada", "No hay presupuesto este año.");
  await propose(page, CLEANING);
  await page.getByRole("link", { name: `Quitar ${PROCESSES}` }).click();
  await page.getByRole("link", { name: `Quitar ${PLANS}` }).click();
  await approve(page);
  await tab(page, "Registros");
  await page.getByLabel("Caso", { exact: true }).selectOption({ label: name });
  await press(page, "Llevar al caso");
  await expect(main(page)).toContainText("Escoge al menos un resultado.");
  const boxes = main(page).getByRole("table").first().getByRole("checkbox");
  await boxes.nth(0).check();
  await boxes.nth(1).check();
  await press(page, "Llevar al caso");
  await said(page, "2 registros quedaron en el caso");
  expect(new URL(page.url()).pathname).toBe(`${work}/evidencia`);
  const kept = main(page).locator("section", { hasText: "Ver el registro en la investigación" });
  await expect(kept).toHaveCount(2);
  await expect(kept.first()).toContainText("Hospital San Ejemplo ESE");
  await page.goto(`${work}/decision`);
  await expect(section(page, "La decisión vuelve a estar pendiente")).toContainText("Llegaron registros de una investigación. Antes quedó «Rechazada»");
  await look(page);

  await page.goto(`${work}/evidencia`);
  await kept.first().getByRole("link", { name: "Ver el registro en la investigación" }).click();
  await expect(section(page, "Ya está en").getByRole("link")).toHaveAttribute("href", `${work}/evidencia`);
  await page.getByLabel("Caso", { exact: true }).selectOption({ label: name });
  await press(page, "Llevar al caso");
  await expect(main(page)).toContainText("Ese caso ya tiene estos resultados.");

  // Somebody else changes the case while this person chooses.
  const other = (await person(browser, "usr_marta"))!;
  await tab(page, "Registros").catch(() => page.goto(page.url().replace(/\/registros\/.*$/, "/registros")));
  await main(page).getByRole("table").last().getByRole("checkbox").first().check();
  await page.getByLabel("Caso", { exact: true }).selectOption({ label: name });
  await decide(other, work, "Falta información", "Falta comparar precios.");
  await press(page, "Llevar al caso");
  await expect(main(page)).toContainText("El caso cambió mientras escogías.");
});

test("the search box finds an investigation by the words of its question", async ({ page }) => {
  const mine = word("Llano");
  const path = await investigate(page, `¿Papeles del Llano está sancionada? Lo pregunta ${mine}`);
  await page.goto("/");
  await page.getByRole("combobox", { name: "Buscar en Traza" }).fill(mine);
  const option = page.getByRole("option", { name: new RegExp(mine) });
  await expect(option).toContainText("Terminada");
  await option.click();
  await expect(page).toHaveURL(new RegExp(`${idOf(path)}$`));

  // The addresses of the first version still lead to the same place.
  await page.goto(`/investigations?investigation=${idOf(path)}&tab=investigation`);
  await expect(title(page)).toContainText(mine);
  await page.goto(`/investigations?q=${encodeURIComponent(CLEANING)}`);
  await expect(title(page)).toHaveText("Nueva investigación");
  await expect(page.getByLabel("Tu pregunta")).toHaveValue(CLEANING);
  await page.goto("/investigations?tab=organization");
  await expect(page).toHaveURL(/\/screening$/);
  const gone = await page.goto("/investigations/investigation_que-no-existe");
  expect(gone?.status()).toBe(404);
});

test("whoever only reads sees the answers and cannot ask", async ({ page, browser }) => {
  const reader = await person(browser, "usr_vera");
  test.skip(!reader, "there is nobody who only reads here");
  const path = await investigate(page, CLEANING);
  await reader!.goto(path);
  await expect(standing(reader!)).toHaveText("Terminada");
  await expect(reader!.getByRole("button", { name: "Consultar de nuevo" })).toHaveCount(0);
  await expect(reader!.getByRole("link", { name: "Cambiar el plan" })).toHaveCount(0);
  await tab(reader!, "Registros");
  await expect(reader!.getByRole("checkbox")).toHaveCount(0);
  await expect(reader!.getByRole("button", { name: "Llevar al caso" })).toHaveCount(0);
  await propose(reader!, CLEANING);
  await expect(main(reader!)).toContainText("Tu acceso permite leer investigaciones, no empezarlas.");
  expect((await reader!.goto(`${path}/cambiar`))?.status()).toBe(403);
});

test("a question that no source answers says so before anybody waits", async ({ page }) => {
  await propose(page, "¿Cuál es la contraseña del correo de mi proveedor?");
  await expect(section(page, ASKED)).toContainText("Nada todavía. Mira abajo qué falta.");
  await expect(page.getByRole("button", { name: "Aprobar y empezar" })).toHaveCount(0);
  await propose(page, "¿Qué cooperativas están sancionadas en Antioquia?");
  await expect(section(page, LEFT_OUT).getByRole("link", { name: "Completar" }).first()).toBeVisible();
  await page.getByLabel(/^NIT de la empresa/).fill("123");
  await page.getByLabel(/^NIT de la empresa/).blur();
  await expect(main(page)).toContainText("Ese número no es el NIT de una empresa.");
});

test("every page of an investigation can be read on a phone and with a keyboard", async ({ page }) => {
  await page.goto("/investigations");
  await look(page);
  await propose(page, CLEANING);
  await look(page);
  const path = await approve(page);
  await look(page);
  for (const rest of ["/registros", "/registros?ver=tiempo", "/registros?ver=mapa", "/registros?ver=compradores", "/plan", "/cambiar"]) {
    await page.goto(path + rest);
    await look(page);
  }
  await page.goto(`${path}/registros`);
  await main(page).getByRole("table").first().getByRole("link").first().click();
  await expect(title(page)).toHaveText(SUPPLIES);
  await look(page);
});

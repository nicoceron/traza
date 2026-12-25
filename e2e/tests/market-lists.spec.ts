/** What official lists say about a company or a person, and what a case keeps of it. */
import { expect, test, type Page } from "@playwright/test";
import { fresh, integration } from "./integration.js";
import { answer, press, said, title, unfold, unique } from "./market.js";
import { idOf, openCase } from "./reports.js";

test.describe.configure({ mode: "parallel" });

async function check(page: Page, name: string, number = "") {
  await page.goto("/screening");
  await page.getByLabel("Nombre o razón social").fill(name);
  await page.getByLabel("NIT o cédula").fill(number);
  await press(page, "Revisar en las listas");
}

/** What one list answered. */
const list = (page: Page, name: string) => page.getByRole("row").filter({ hasText: name });

/** One record of a list, with the reasons to believe it and to doubt it. */
const record = (page: Page, name: string | RegExp, from: string) =>
  page.locator("div.stack.tight").filter({ has: page.getByRole("heading", { level: 3, name }) }).filter({ hasText: from });

test("a similar name is explained and never taken for the same company", async ({ page }) => {
  await check(page, "Papeles del Llano SAS", "999.000.101-0");
  await expect(title(page)).toHaveText("Papeles del Llano SAS");
  await expect(answer(page)).toContainText("Compara los datos antes de decidir");
  const match = record(page, "PAPELES DEL LLANO LTDA.", "Lista OFAC SDN");
  await expect(match).toContainText("PAPELES DEL LLANO LTDA");
  await expect(match).toContainText("La lista no trae su número, así que solo coincide el nombre.");
  await expect(match).toContainText("La lista la ubica en Panamá.");
  await expect(list(page, "Lista OFAC SDN")).toContainText("Posible coincidencia");
  // The same name with another NIT is another company, so it does not count.
  await expect(list(page, "Multas y sanciones en SECOP I").last()).toContainText("Sin coincidencias");
  const similar = await unfold(page, /nombres? parecidos? que no cuentan? como coincidencia/);
  await expect(similar).toContainText("Tiene otro NIT, 999.000.121-8.");
  // What somebody checks never stays in the address, which browsers and servers remember.
  await expect(page).toHaveURL(/\/screening$/);
});

test("a list that nobody could read is never reported as clean", async ({ page }) => {
  await check(page, "Tostadores de Ejemplo SAS", "999000126");
  await expect(answer(page)).toContainText(/No aparece en \d+ listas que se consultaron completas\. Eso no prueba que no tenga problemas en otra parte\./);
  await expect(answer(page)).toContainText("1 lista quedó sin consultar");
  const unread = list(page, "Sanciones financieras de la Unión Europea");
  await expect(unread).toContainText("No consultada");
  await expect(unread).not.toContainText("Sin coincidencias");
  await expect(list(page, "Lista OFAC SDN")).toContainText(/Sin coincidencias.*Leída el/s);
  await expect(list(page, "Sanciones disciplinarias, Procuraduría")).toContainText("Solo trae personas");
  await page.goto("/screening");
  await expect(list(page, "Sanciones financieras de la Unión Europea")).toContainText("No se consulta");
});

test("the NIT alone finds the company and what each list has under that number", async ({ page }) => {
  await check(page, "", "999000104");
  await expect(title(page)).toHaveText("Construcciones Río Claro SAS");
  const fine = record(page, "Construcciones Río Claro SAS", "Multas y sanciones en SECOP I");
  await expect(fine).toContainText("Mismo número");
  await expect(fine).toContainText("Tiene el mismo NIT, 999.000.104-2.");
  await expect(fine.getByRole("link", { name: "Ver la decisión en su fuente" })).toHaveAttribute("href", /^https:\/\//);
  const namesake = record(page, "CONSTRUCCIONES RIO CLARO S.A.", "Banco Mundial");
  await expect(namesake).toContainText("Mismo nombre, otro tipo de sociedad");
  await expect(namesake).toContainText("En la lista es SA y buscaste SAS.");
  await expect(namesake).toContainText("La lista la ubica en Uruguay.");
});

test("a person is checked by name and document, and the document is not shown whole", async ({ page }) => {
  await check(page, "", "1000000003");
  await expect(page.getByLabel("Nombre o razón social")).toHaveAccessibleDescription(/escribe también su nombre y su apellido/);
  await page.getByLabel("Nombre o razón social").fill("Carlos Andrés Prueba Inventada");
  await press(page, "Revisar en las listas");
  await expect(title(page)).toHaveText("Carlos Andrés Prueba Inventada");
  const sanction = record(page, "CARLOS ANDRES PRUEBA INVENTADA", "Sanciones disciplinarias, Procuraduría");
  await expect(sanction).toContainText("Tiene el mismo número de documento.");
  await expect(sanction).toContainText("La sanción terminó el 17 ago 2024.");
  await expect(sanction).toContainText("***003");
  await expect(sanction).not.toContainText("1000000003");
  await expect(page.getByRole("link", { name: "Abrir un caso de contraparte" })).toHaveCount(0);
});

test("a wrong number or a name that belongs to somebody else is pointed out", async ({ page }) => {
  await check(page, "", "");
  await expect(page.getByLabel("Nombre o razón social")).toHaveAccessibleDescription(/Escribe un nombre, un NIT o una cédula/);
  await check(page, "", "999000101-9");
  await expect(page.getByLabel("NIT o cédula")).toHaveAccessibleDescription(/El dígito de verificación no corresponde a ese NIT/);
  await check(page, "Papeles del Llano SAS", "999000102");
  const warning = page.locator("main .note").filter({ hasText: "Ese NIT aparece con otro nombre" });
  await expect(warning).toContainText("En los directorios públicos es de Oficina Clara Ltda");
});

test("a case keeps what every list said and lets a person review it", async ({ page }) => {
  const name = unique("Papelería del año");
  await page.goto("/suppliers/999000101");
  await page.getByRole("link", { name: "Revisar en listas oficiales" }).click();
  await page.getByRole("link", { name: "Abrir un caso de contraparte" }).click();
  await page.getByLabel("Título").fill(name);
  await page.getByLabel("Qué quieres decidir").fill("¿Le compramos la papelería del año?");
  await page.getByLabel("Qué relación tendrán").fill("Proveedor");
  await page.getByLabel("Para qué actividad").fill("Suministro de papelería");
  await press(page, "Abrir el caso");
  await expect(title(page)).toHaveText(name);
  const address = new URL(page.url()).pathname;

  await page.goto(`${address}/verificaciones`);
  await press(page, "Consultar listas oficiales");
  await said(page, "Listas consultadas");
  const found = page.locator("details").filter({ hasText: "Lista OFAC SDN" }).first();
  await expect(found.locator("> summary")).toContainText(/Posible coincidencia.*Sin revisar/s);
  const unread = page.locator("details").filter({ hasText: "Sanciones financieras de la Unión Europea" }).first();
  await expect(unread.locator("> summary")).toContainText("Fuente no disponible");

  // Asking again repeats only what failed, so the case does not fill up with copies.
  const kept = page.locator("main .tabs").getByRole("link", { name: /^(Verificaciones|Evidencia)/ });
  const before = await kept.allTextContents();
  expect(before.join()).toMatch(/^Verificaciones\d+,Evidencia\d+$/);
  await press(page, "Consultar listas oficiales");
  await said(page, "Listas consultadas");
  await expect(kept).toHaveText(before);

  await page.goto(`${address}/evidencia`);
  const evidence = page.locator("main");
  await expect(evidence).toContainText("999.000.101-0");
  await expect(evidence).toContainText("La lista la ubica en Panamá.");
  await expect(evidence).toContainText("Las consultas en vivo están apagadas y no hay una copia guardada. No sabemos si está en ella.");
  await evidence.getByRole("link", { name: "Ver todo lo que se sabe de esta empresa" }).click();
  await expect(title(page)).toHaveText("Papeles del Llano SAS");

  // Links of the previous application still open the finding, now a check of its case.
  await page.goto(`/w/cpdi-default/findings/${address.split("/").at(-1)}?revision=1&check=source-OFAC_SDN`);
  await expect(page).toHaveURL(new RegExp(`${address}/verificaciones#source-OFAC_SDN$`));
  await expect(found).toHaveAttribute("open", "");
});

test("the same check sent several times at once is done once", async ({ page }) => {
  const call = integration(page.request);
  const about = { case_id: idOf(await openCase(page.request, { title: unique("Verificación repetida") })) };
  const key = fresh();
  const order = () => call<{ revision: number; sha256: string }>("workflows.screening", about, { body: { expected_revision: 1 }, key });
  const answers = await Promise.all(Array.from({ length: 6 }, order));
  expect(new Set(answers.map((work) => `${work.revision} ${work.sha256}`)).size).toBe(1);
  expect((await call<{ revision: number }>("workflows.get", about)).revision).toBe(2);
});

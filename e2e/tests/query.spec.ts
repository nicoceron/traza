/** Questions in SQL over the complete tables, as somebody who knows what they want to compute. */
import { expect, test, type Page } from "@playwright/test";
import { sheet } from "../support/xlsx.js";
import { integration } from "./integration.js";
import { download, look, main, marta, person, press, said, section, title, unfold, unique } from "./research.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

const HERE = "/investigations/consulta";
const CONTRACTS = "secop_ii_contratos_electronicos";

const editor = (page: Page) => page.getByRole("textbox", { name: "Consulta", exact: true });
const answer = (page: Page) => page.getByRole("region", { name: "Resultado de la consulta" });
const row = (page: Page, at: number) => answer(page).locator("tbody tr").nth(at).getByRole("cell");

async function ask(page: Page, sql: string) {
  await page.goto(HERE);
  await editor(page).fill(sql);
  await press(page, "Consultar");
}

test("an example becomes an answer that can be taken to a spreadsheet", async ({ page }) => {
  await page.goto("/investigations");
  await page.getByRole("link", { name: "Consultar con SQL" }).click();
  await expect(title(page)).toHaveText("Consultar con SQL");
  await look(page);
  await page.getByRole("link", { name: "Cuánto ha contratado cada entidad" }).click();
  await expect(editor(page)).toHaveValue(/^SELECT nombre_entidad,/);
  await press(page, "Consultar");
  const count = main(page).getByRole("heading", { name: /^\d+ filas$/ });
  await expect(count).toBeFocused();
  await expect(row(page, 0)).toHaveText(["Gobernación de Muestra", "13", "6.754.900.000"]);
  await expect(page.getByRole("contentinfo")).toContainText("SECOP II - Contratos Electrónicos");
  await look(page);

  const excel = await download(page, page.getByRole("button", { name: "Descargar en Excel" }));
  expect(excel.name).toMatch(/^traza-consulta-\d{4}-\d\d-\d\d\.xlsx$/);
  expect(sheet(excel.bytes).slice(0, 2)).toEqual([["nombre_entidad", "contratos", "total"], ["Gobernación de Muestra", "13", "6754900000"]]);
  const csv = await download(page, page.getByRole("button", { name: "Descargar en CSV" }));
  expect(csv.bytes.toString("utf8").split("\n").slice(0, 2)).toEqual(["\ufeffnombre_entidad;contratos;total", "Gobernación de Muestra;13;6754900000"]);
});

test("a question can leave a value open and be asked again with another one", async ({ page }) => {
  await ask(page, `SELECT nombre_entidad, avg(valor_del_contrato) AS promedio, '=1+1' AS formula\nFROM ${CONTRACTS}\nWHERE contains(ciudad, :ciudad)\nGROUP BY 1\nORDER BY 2 DESC`);
  const city = page.getByLabel("Valor de :ciudad");
  await expect(city).toBeFocused();
  await expect(answer(page)).toHaveCount(0);
  await city.fill("bogota");
  await city.press("Enter");
  await expect(row(page, 0).first()).toHaveText("Alcaldía de Ejemplo");
  const csv = await download(page, page.getByRole("button", { name: "Descargar en CSV" }));
  const [, first] = csv.bytes.toString("utf8").split("\n");
  // A spreadsheet would run the last cell if it arrived as it is.
  expect(first).toMatch(/^Alcaldía de Ejemplo;\d+(,\d+)?;'=1\+1$/);
  await city.fill("medellin");
  await editor(page).press("ControlOrMeta+Enter");
  await expect(row(page, 0).first()).toHaveText("Hospital San Ejemplo ESE");
});

test("on a phone the answer comes up by itself, with its dates written as dates", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await ask(page, `SELECT nombre_entidad, min(fecha_de_firma) AS primero\nFROM ${CONTRACTS}\nGROUP BY 1\nORDER BY 1`);
  await expect(row(page, 0)).toHaveText(["Alcaldía de Ejemplo", /^\d{4}-\d\d-\d\d$/]);
  await expect(row(page, 0).first()).toBeInViewport();
  const csv = await download(page, page.getByRole("button", { name: "Descargar en CSV" }));
  expect(csv.bytes.toString("utf8").split("\n")[1]).toMatch(/^Alcaldía de Ejemplo;\d{4}-\d\d-\d\d$/);
});

test("the tables beside the question write their names in it", async ({ page }) => {
  await page.goto(HERE);
  const table = await unfold(page, "SECOP II - Contratos Electrónicos");
  await expect(table).toContainText("Cada fila es un contrato");
  await editor(page).fill("SELECT ");
  await table.getByRole("button", { name: "ciudad", exact: true }).click();
  await editor(page).pressSequentially(" FROM");
  await table.getByRole("button", { name: CONTRACTS }).click();
  await expect(editor(page)).toHaveValue(`SELECT ciudad FROM ${CONTRACTS}`);
  await editor(page).pressSequentially(" LIMIT 1");
  await press(page, "Consultar");
  await expect(row(page, 0)).toHaveText(["Bogotá"]);

  // What points to a person stays out, and the page says so.
  const people = await unfold(page, "Responsabilidad Fiscal");
  await expect(people).toContainText("Solo están las de empresas.");
  await expect(people).toContainText("señala a una persona");
  await expect(main(page).getByText("ANTECEDENTES DE SIRI")).toHaveCount(0);
});

test("whoever makes a mistake reads how to correct it and keeps what they wrote", async ({ page }) => {
  await page.goto(HERE);
  const wrong = async (sql: string, says: string) => {
    await editor(page).fill(sql);
    await press(page, "Consultar");
    await expect(main(page).locator(".error")).toHaveText(says);
    await expect(editor(page)).toHaveValue(sql);
  };
  await wrong(`SELECT nombre_entida FROM ${CONTRACTS}`, "Ninguna tabla de la consulta tiene la columna nombre_entida. Tal vez querías escribir nombre_entidad.");
  await wrong("SELECT ciudad FROM secop_contratos_electronicos", "No hay ninguna tabla «secop_contratos_electronicos» para consultar. Tal vez querías escribir secop_ii_contratos_electronicos.");
  await wrong(`DELETE FROM ${CONTRACTS}`, "Aquí solo se lee. La consulta empieza por SELECT, WITH o VALUES.");
  await wrong(`SELECT ciudad\nFROM ${CONTRACTS}\nWHERE\nGROUP BY 1`, "La consulta no se entiende en la línea 4, cerca de «GROUP».");
  await wrong("SELECT 1; SELECT 2", "Escribe una sola consulta. Lo que va después del punto y coma sobra.");
  await wrong("SELECT descripci_n_o_detalle_resumen FROM responsabilidad_fiscal", "La columna descripci_n_o_detalle_resumen no se puede consultar porque señala a una persona.");
});

test("a question is saved for everybody who may ask, and changed or deleted later", async ({ page, browser }) => {
  const name = unique("Contratos por ciudad");
  await ask(page, `SELECT ciudad, count(*) AS contratos FROM ${CONTRACTS} GROUP BY ciudad ORDER BY contratos DESC`);
  await press(page, "Guardar");
  const dialog = page.getByRole("dialog", { name: "Guardar la consulta" });
  await press(dialog, "Guardar");
  await expect(dialog.locator(".error")).toHaveText("Escribe un nombre para encontrarla después.");
  await dialog.getByLabel("Nombre").fill(name);
  await dialog.getByLabel("Nombre").press("Enter");
  await said(page, "La consulta quedó guardada.");
  await expect(title(page)).toHaveText(name);
  await look(page);

  const ana = (await person(browser, "usr_ana")) ?? (await marta(browser));
  await ana.goto(HERE);
  await section(ana, "Guardadas").getByRole("link", { name }).click();
  await editor(ana).fill(`SELECT ciudad FROM ${CONTRACTS} LIMIT 1`);
  await press(ana, "Consultar");
  await expect(row(ana, 0)).toHaveCount(1);
  await press(ana, "Guardar");
  await press(ana.getByRole("dialog", { name: "Guardar la consulta" }), "Guardar los cambios");
  await said(ana, "La consulta quedó guardada.");
  await expect(editor(ana)).toHaveValue(`SELECT ciudad FROM ${CONTRACTS} LIMIT 1`);

  // Who still has the first text in view does not undo the change of somebody else.
  await press(page, "Guardar");
  await press(dialog, "Guardar los cambios");
  await expect(main(page)).toContainText("Alguien cambió esta consulta mientras la editabas.");
  await dialog.getByLabel("Nombre").fill(`${name} otra`);
  await press(dialog, "Guardar como otra");
  await said(page, "La consulta quedó guardada.");
  await expect(title(page)).toHaveText(`${name} otra`);

  await press(page, "Borrar esta consulta");
  await press(page.getByRole("dialog", { name: "Borrar la consulta" }), "Borrar");
  await said(page, "La consulta se borró.");
  await expect(section(page, "Guardadas").getByRole("link", { name: `${name} otra` })).toHaveCount(0);
  await expect(section(page, "Guardadas").getByRole("link", { name, exact: true })).toBeVisible();
});

test("who only reads does not find the page", async ({ browser }) => {
  const vera = await person(browser, "usr_vera");
  test.skip(!vera, "this server has nobody who only reads");
  await vera!.goto("/investigations");
  await expect(title(vera!)).toHaveText("Investigaciones");
  await expect(vera!.getByRole("link", { name: "Consultar con SQL" })).toHaveCount(0);
  expect((await vera!.goto(HERE))?.status()).toBe(403);
});

type Hash = { algorithm: string; hex_digest: string };
type Answer = {
  columns: { name: string; logical_type: string }[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
  warnings: string[];
  query_hash: Hash;
  result_hash: Hash;
  query_execution_id: string;
  evidence: { evidence_type: string; object_id: string; source_revision_id: string | null; uri: string | null }[];
};

test("a program asks the same question twice and proves that nothing changed", async ({ page }) => {
  const call = integration(page.request);
  const body = { sql: `SELECT id_contrato, valor_del_contrato, fecha_de_firma FROM ${CONTRACTS} WHERE valor_del_contrato > :minimo ORDER BY 1`, parameters: { minimo: 1000000 }, limits: { max_rows: 3 } };
  const first = await call<Answer>("query.execute", {}, { body });
  expect(first).toMatchObject({ row_count: 3, truncated: true, warnings: ["RESULT_TRUNCATED"] });
  expect(first.columns.map((column) => column.logical_type)).toEqual(["text", "integer", "date"]);
  expect(first.evidence.map((item) => [item.evidence_type, item.object_id])).toEqual([["query_execution", first.query_execution_id], ["source_revision", "jbjy-vk9h"]]);
  expect(first.evidence[1]).toMatchObject({ uri: "https://www.datos.gov.co/d/jbjy-vk9h", source_revision_id: expect.stringMatching(/^sample-/) });
  const again = await call<Answer>("query.execute", {}, { body });
  expect([again.query_hash, again.result_hash]).toEqual([first.query_hash, first.result_hash]);
  expect(again.query_execution_id).not.toBe(first.query_execution_id);
  const other = await call<Answer>("query.execute", {}, { body: { ...body, parameters: { minimo: 2000000 } } });
  expect(other.query_hash).not.toEqual(first.query_hash);
  // The code of a table in the portal is another name for it.
  const byCode = await call<Answer>("query.execute", {}, { body: { sql: 'SELECT count(*) FROM "jbjy-vk9h"', limits: {} } });
  expect(byCode.rows).toEqual([[62]]);
  // One more was signed with a person, and nobody finds it here.
  const person = await call<Answer>("query.execute", {}, { body: { sql: `SELECT count(*) FROM ${CONTRACTS} WHERE id_contrato = 'CO1.PCCNTR.99010012'`, limits: {} } });
  expect(person.rows).toEqual([[0]]);
});

const refused: [string, string, string, object?][] = [
  ["writes", "INSERT INTO secop_ii_contratos_electronicos DEFAULT VALUES", "READ_QUERY_REQUIRED"],
  ["settings", "PRAGMA database_list", "READ_QUERY_REQUIRED"],
  ["other files", "ATTACH DATABASE '/etc/hosts' AS other", "READ_QUERY_REQUIRED"],
  ["copies", "VACUUM INTO '/tmp/copy.sqlite'", "READ_QUERY_REQUIRED"],
  ["how it would be done", "EXPLAIN SELECT 1", "READ_QUERY_REQUIRED"],
  ["the catalogue of the database", "SELECT count(*) FROM sqlite_master", "VIEW_NOT_APPROVED"],
  ["the settings as a table", "SELECT * FROM pragma_database_list", "VIEW_NOT_APPROVED"],
  ["the table behind the view", "SELECT * FROM t0.data", "VIEW_NOT_APPROVED"],
  ["a part with the name of a table", "WITH secop_ii_contratos_electronicos AS (SELECT * FROM t0.data) SELECT * FROM secop_ii_contratos_electronicos", "VIEW_NOT_APPROVED"],
  ["columns that it does not offer", "SELECT descripci_n_o_detalle_resumen FROM responsabilidad_fiscal", "COLUMN_NOT_APPROVED"],
  ["the number of a row", "SELECT rowid FROM secop_ii_contratos_electronicos", "COLUMN_NOT_APPROVED"],
  ["programs of others", "SELECT load_extension('x')", "FUNCTION_NOT_APPROVED"],
  ["chance", "SELECT random()", "FUNCTION_NOT_APPROVED"],
  ["questions without end", "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT sum(i) FROM n", "RECURSION_FORBIDDEN"],
  ["values without a name", "SELECT 1 WHERE 1 = ?", "POSITIONAL_PARAMETER_FORBIDDEN"],
  ["a missing value", "SELECT 1 WHERE 1 = :one", "PARAMETER_SET_MISMATCH"],
  ["a value of more", "SELECT 1", "PARAMETER_SET_MISMATCH", { one: 1 }],
  ["a list as a value", "SELECT 1 WHERE 1 = :one", "PARAMETER_TYPE_FORBIDDEN", { one: [1] }],
  ["texts that grow without end", "SELECT replace(printf('%.*c', 900000, 'x'), 'x', printf('%.*c', 900000, 'y'))", "QUERY_TOO_LARGE"],
];
for (const [what, sql, code, parameters] of refused) {
  test(`a question cannot reach ${what}`, async ({ page }) => {
    const answer = await integration(page.request)<{ error: { code: string } }>("query.execute", {}, { body: { sql, limits: {}, ...(parameters ? { parameters } : {}) }, status: 422 });
    expect(answer.error.code).toBe(code);
  });
}

test("a question that never ends stops when its time is over", async ({ page }) => {
  const six = ["a", "b", "c", "d", "e", "f"];
  const sql = `SELECT count(*) FROM ${six.map((name) => `${CONTRACTS} ${name}`).join(", ")} WHERE ${six.map((name) => `${name}.valor_del_contrato`).join(" + ")} = 7`;
  const began = Date.now();
  const answer = await integration(page.request)<{ error: { code: string } }>("query.execute", {}, { body: { sql, limits: { timeout_seconds: 1 } }, status: 422 });
  expect(answer.error.code).toBe("QUERY_TIMEOUT");
  expect(Date.now() - began).toBeLessThan(25_000);
});

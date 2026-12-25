/** Bringing the main tables complete, from a portal that this computer plays. */
import { expect, test, type Page } from "@playwright/test";
import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { Portal, type Table } from "../support/portal.js";
import { folder, open, run, type Program } from "../support/program.js";
import { button, look } from "./access.steps.js";

const PAYMENTS = "uymx-8p3j";
const OPEN = {
  pagos: [PAYMENTS],
  contratos: ["jbjy-vk9h", "qmzu-gj57", "cb9c-h8sn", "u99c-7mfm", "gjp9-cutm", "mfmm-jqmq", "ibyt-yi2f"],
  compras: ["p6dx-8zbt", "wi7w-2nvm", "b28v-edj8", "9sue-ezhx", "rgxm-mmea", "3hdv-smhz"],
  gasto: ["it5q-hg94", "4n4q-k399", "4f7r-epif", "uwns-mbwd"],
};
/** The ways in which the State writes the number of a company, all of them invented. */
const COMPANIES = ["999000101", "9990001028", "999000103-7", "999.000.104", "999.000.105-1"];
const PEOPLE = ["80123456", "80.123.456", "9990001", "1999000101", "CC 80123456"];

let place: Awaited<ReturnType<typeof folder>>;
let portal: Portal;
let traza: Program | undefined;
let settings: Record<string, string>;

test.beforeEach(async () => {
  test.setTimeout(240_000);
  place = await folder();
  portal = await new Portal().open();
  settings = { TRAZA_REROUTE: portal.reroute, TRAZA_PAGE_ROWS: "2" };
});
test.afterEach(async () => {
  await traza?.stop();
  traza = undefined;
  await portal.close();
  await place.remove();
});

const start = async () => (traza = await open(place.path, ["--puerto", "0"], settings));
const restart = async () => {
  await traza?.stop();
  return start();
};
const line = (page: Page, title: string) => page.getByRole("row").filter({ hasText: title });

/** Opens the copies from the terminal, as the page says. */
async function ask(...groups: string[]) {
  const told = await run(place.path, ["datos", "completos", ...groups]);
  expect(told.code, told.err).toBe(0);
  return told.out;
}

async function complete(page: Page, title = "SECOP II - Plan de pagos") {
  await page.goto(`${traza?.origin}/datos`);
  await expect(line(page, title)).toContainText("revisada hace", { timeout: 60_000 });
}

/** The payments of a few suppliers, one per number. */
async function payments(numbers: (string | undefined)[], value = 1000): Promise<Table> {
  const [table] = await Portal.described([PAYMENTS]);
  if (!table) throw new Error("the catalogue has no payments");
  table.rows = numbers.map((number, index) => ({
    id_del_contrato: `CO1.PCCNTR.${1000 + index}`,
    nombre_entidad: "ALCALDÍA DE MUESTRA",
    documento_proveedor: number,
    nombre_proveedor: number && `Proveedor ${number}`,
    notas: number && `Cuenta de ${number}`,
    valor_a_pagar: value + index,
  }));
  return table;
}

/** What is stored in this computer, read as any program would. */
function stored<T>(sql: string, dataset = PAYMENTS) {
  const db = new DatabaseSync(join(place.path, "lake", `${dataset}.sqlite`), { readOnly: true });
  try {
    return db.prepare(sql).all() as T[];
  } finally {
    db.close();
  }
}

const pages = (from = 0) =>
  portal.asked.slice(from).filter((url) => url.pathname.startsWith("/resource/") && !url.searchParams.get("$select")?.startsWith("count"));

test("llega solo lo que se pidió, sin ninguna persona", async ({ page }) => {
  for (const table of await Portal.described(Object.values(OPEN).flat())) portal.publish(table);
  portal.publish(await payments([...COMPANIES, ...PEOPLE, undefined, "No Definido"]));
  await start();
  await page.goto(`${traza?.origin}/datos`);
  await expect(page.getByText("Están cerradas, y ninguna página puede abrirlas")).toBeVisible();
  await page.getByRole("radio", { name: /^Datos en vivo/ }).check();
  await button(page, "Usar estos datos").click();
  await expect(page.getByRole("banner").getByText("Datos en vivo")).toBeVisible();
  expect(portal.asked).toEqual([]);

  expect(await run(place.path, ["datos", "completos", "empresas"])).toMatchObject({ code: 1, err: /abogado/ });
  expect(await run(place.path, ["datos", "completos", "todo"])).toMatchObject({ code: 1, err: /pagos, contratos, compras, gasto/ });
  expect(portal.asked).toEqual([]);
  expect(await ask("pagos")).toContain("Son 1 tabla, cerca de");
  await complete(page);
  await expect(page.getByText("tablas que pediste están completas")).toBeVisible();
  await expect(line(page, "SECOP II - Contratos Electrónicos")).toContainText("sin copia");
  await look(page);

  const rows = stored<{ number: string | null }>("SELECT documento_proveedor AS number FROM data ORDER BY id_del_contrato");
  expect(rows.map((row) => row.number)).toEqual([...COMPANIES, null, null]);
  for (const name of await readdir(join(place.path, "lake"))) {
    const bytes = await readFile(join(place.path, "lake", name));
    for (const person of ["80123456", "80.123.456", "1999000101"]) expect(bytes.includes(person), name).toBe(false);
  }
  expect(new Set(portal.asked.map((url) => /[a-z0-9]{4}-[a-z0-9]{4}/.exec(url.pathname)?.[0]))).toEqual(new Set([PAYMENTS]));

  // The copy answers questions in SQL, and only that one.
  await page.goto(`${traza?.origin}/investigations/consulta`);
  await expect(page.locator("summary").filter({ hasText: "SECOP II" })).toHaveText(["SECOP II - Plan de pagos"]);
  await page.getByRole("textbox", { name: "Consulta", exact: true }).fill("SELECT count(*) AS pagos, count(documento_proveedor) AS con_nit FROM secop_ii_plan_de_pagos");
  await button(page, "Consultar").click();
  await expect(page.getByRole("region", { name: "Resultado de la consulta" }).locator("tbody").getByRole("cell")).toHaveText(["7", "5"]);
  await expect(page.getByRole("contentinfo")).toContainText("Solo las filas de empresas");
});

test("todas las tablas de la lista caben como las describe el portal", async ({ page }) => {
  const tables = await Portal.described(Object.values(OPEN).flat());
  expect(tables).toHaveLength(18);
  for (const table of tables) portal.publish({ ...table, rows: [{}, {}, {}] });
  await start();
  expect(await ask()).toContain("Son 18 tablas");
  await page.goto(`${traza?.origin}/datos`);
  await expect(page.getByText("Las 18 tablas que pediste están completas")).toBeVisible({ timeout: 90_000 });
  for (const { name } of tables) await expect(line(page, name).first()).toContainText("revisada hace");
});

test("si la cierran a la mitad, sigue donde iba", async ({ page }) => {
  portal.publish(await payments(Array.from({ length: 60 }, () => "999000101")));
  portal.slow(400);
  await start();
  await ask("pagos");
  await page.goto(`${traza?.origin}/datos`);
  await expect(line(page, "SECOP II - Plan de pagos")).toContainText(/van \d+ filas/, { timeout: 30_000 });
  await traza?.stop();
  const before = portal.asked.length;
  expect(before).toBeLessThan(30);
  expect((await readdir(join(place.path, "lake"))).some((name) => name.endsWith(".sqlite"))).toBe(false);

  portal.slow(0);
  await start();
  await complete(page);
  expect(pages(before)[0]?.searchParams.get("$where")).toContain(":id > 'row-");
  expect(pages().length).toBeLessThan(36);
  expect(stored("SELECT count(*) AS n, count(DISTINCT id_del_contrato) AS different FROM data")).toEqual([{ n: 60, different: 60 }]);
});

test("después pide solo lo que cambió, y se da cuenta de lo que borraron", async ({ page }) => {
  portal.publish(await payments(["999000101", "999000102", "999000103", "999000104", "999000105"]));
  await start();
  await ask("pagos");
  await complete(page);
  const first = portal.asked.length;

  await restart();
  await complete(page);
  expect(pages(first)).toEqual([]);

  portal.change(PAYMENTS, { valor_a_pagar: 77 }, "id_del_contrato = 'CO1.PCCNTR.1001'");
  portal.change(PAYMENTS, { documento_proveedor: "80123456", nombre_proveedor: "Una persona" }, "id_del_contrato = 'CO1.PCCNTR.1004'");
  portal.add(PAYMENTS, (await payments(["999000201"], 5000)).rows.map((row) => ({ ...row, id_del_contrato: "CO1.PCCNTR.2000" })));
  await restart();
  await complete(page);
  expect(pages(first).length).toBeGreaterThan(0);
  const values = () => stored<{ id: string; value: number }>("SELECT id_del_contrato AS id, valor_a_pagar AS value FROM data ORDER BY 1");
  // Somebody was left out of the table, so its rows did not add up and it came whole.
  expect(values()).toEqual([
    { id: "CO1.PCCNTR.1000", value: 1000 },
    { id: "CO1.PCCNTR.1001", value: 77 },
    { id: "CO1.PCCNTR.1002", value: 1002 },
    { id: "CO1.PCCNTR.1003", value: 1003 },
    { id: "CO1.PCCNTR.2000", value: 5000 },
  ]);

  const second = portal.asked.length;
  portal.change(PAYMENTS, { valor_a_pagar: 88 }, "id_del_contrato = 'CO1.PCCNTR.1001'");
  await restart();
  await complete(page);
  for (const { searchParams } of pages(second)) expect(searchParams.get("$where")).toContain(":updated_at >=");
  expect(values()[1]).toEqual({ id: "CO1.PCCNTR.1001", value: 88 });

  portal.delete(PAYMENTS, "id_del_contrato IN ('CO1.PCCNTR.1000', 'CO1.PCCNTR.1002')");
  await restart();
  await complete(page);
  expect(values().map((row) => row.id)).toEqual(["CO1.PCCNTR.1001", "CO1.PCCNTR.1003", "CO1.PCCNTR.2000"]);
});

test("una tabla que cambió de columnas o de licencia no reemplaza la copia buena", async ({ page }) => {
  portal.publish(await payments(["999000101", "999000102"]));
  await start();
  await ask("pagos");
  await complete(page);

  portal.rename(PAYMENTS, "valor_a_pagar", "valor_del_pago");
  await restart();
  await page.goto(`${traza?.origin}/datos`);
  await expect(page.getByRole("heading", { name: "1 tabla no llegó" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("El portal quitó o cambió estas columnas: valor_a_pagar.")).toBeVisible();
  await look(page);
  expect(stored("SELECT sum(valor_a_pagar) AS total FROM data")).toEqual([{ total: 2001 }]);

  portal.publish({ ...(await payments(["999000101"])), licence: "CC_40_BY_NC_SA" });
  await restart();
  await page.goto(`${traza?.origin}/datos`);
  await expect(page.getByText("Su publicador cambió la licencia")).toBeVisible({ timeout: 30_000 });
  expect(stored("SELECT count(*) AS n FROM data")).toEqual([{ n: 2 }]);
});

test("si el portal falla un rato, la copia termina igual", async ({ page }) => {
  portal.publish(await payments(Array.from({ length: 12 }, () => "999000101")));
  portal.slow(150);
  await start();
  await ask("pagos");
  await expect.poll(() => pages().length, { timeout: 30_000 }).toBeGreaterThan(1);
  portal.refuse(4);
  await complete(page);
  expect(stored("SELECT count(*) AS n FROM data")).toEqual([{ n: 12 }]);
});

test("al detenerlas se conservan, y se borran desde la página", async ({ page }) => {
  portal.publish(await payments(["999000101"]));
  await start();
  await ask("pagos");
  await complete(page);
  expect((await run(place.path, ["datos", "vivo"])).code).toBe(0);
  await expect(async () => {
    await page.goto(`${traza?.origin}/datos`);
    await expect(button(page, "Borrar las copias")).toBeVisible({ timeout: 500 });
  }).toPass({ timeout: 20_000 });
  await expect(line(page, "SECOP II - Plan de pagos")).toContainText(/del \d+ \w+ \d{4}/);
  await button(page, "Borrar las copias").first().click();
  await page.getByRole("dialog").getByRole("button", { name: "Borrar las copias" }).click();
  await expect(page.getByText("Copias borradas")).toBeVisible();
  await expect(line(page, "SECOP II - Plan de pagos")).toContainText("sin copia");
  expect(await readdir(join(place.path, "lake"))).toEqual([]);
});

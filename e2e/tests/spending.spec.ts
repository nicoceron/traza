/** What municipalities, departments and other public bodies spend, on what and with whom. */
import { readFileSync } from "node:fs";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { look } from "./access.steps.js";
import { both, sum, taken, type Row } from "./market.files.js";
import { answer, press, said, search, short, title, unfold, unique } from "./market.js";
import { openCase } from "./reports.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

const CITY = "/markets/05001/dinero";
/** What the bodies reported, read here without any of the program. */
type Reported = Record<string, string | number | undefined>;
const reported: Reported[] = JSON.parse(readFileSync(new URL("../../crates/spending/sample/spending.json", import.meta.url), "utf8")).rows;
const YEAR = ["1", "4"];

/** The totals that a body gave in one report, for the budget of the year or for older ones. */
function totals(code: string, period: string, terms = YEAR) {
  const rows = reported.filter((row) => row.codigo_entidad === code && row.periodo === period && row.cuenta === "2" && terms.includes(String(row.cod_vigencia_del_gasto)));
  const add = (column: string) => rows.reduce((all, row) => all + Number(row[column]), 0);
  return { committed: add("compromisos"), owed: add("obligaciones"), paid: add("pagos") };
}

const part = (paid: number, committed: number) => `${Math.round((paid / committed) * 100)} %`;
const big = (page: Page, words: string) => page.locator("dl.figures > div").filter({ has: page.getByText(words, { exact: true }) }).locator("dd");
const table = (page: Page, name: string) => page.getByRole("region", { name, exact: true });
/** The numbers of a row: what was committed, what was paid and the part that it is. */
const says = (row: Locator) => row.locator("td.num");

async function shows(row: Locator, committed: number, paid: number) {
  await expect(says(row)).toHaveText([short(committed), short(paid), part(paid, committed)]);
}

/** Adds up the rows of a file by one of its columns. */
function by(rows: Row[], column: string) {
  const groups = new Map<string, Row[]>();
  for (const row of rows) if (row[column]) groups.set(row[column]!, [...(groups.get(row[column]!) ?? []), row]);
  return groups;
}
const COMMITTED = "Comprometido en pesos";
const PAID = "Pagado en pesos";
const ofYear = (rows: Row[]) => rows.filter((row) => /^Vigencia actual|^Vigencias futuras/.test(row.Presupuesto!));

test("every place shows what it reported, each with its period", async ({ page }) => {
  const places = [
    ["05001", "210105001"],
    ["11001", "210111001"],
    ["76001", "210176001"],
    ["17001", "210117001"],
    ["05756", "215605756"],
    ["76403", "210376403"],
    ["05", "110505000"],
  ] as const;
  for (const [place, code] of places) {
    await page.goto(`/markets/${place}/dinero`);
    const { committed, owed, paid } = totals(code, "20260901");
    expect(committed).toBeGreaterThan(0);
    await expect(big(page, "comprometió")).toHaveText(short(committed));
    await expect(big(page, "en bienes y servicios que ya recibió")).toHaveText(short(owed));
    await expect(big(page, "pagó")).toHaveText(short(paid));
    await expect(big(page, "de lo que comprometió ya está pagado")).toHaveText(part(paid, committed));
    await expect(answer(page)).toContainText("entre enero y septiembre de 2026");
    const older = totals(code, "20260901", ["2", "3"]).paid;
    if (older) await expect(answer(page)).toContainText(`Además pagó ${short(older)} de compromisos de años anteriores.`);
    else await expect(answer(page)).not.toContainText("Además");
  }
});

test("each year and each quarter is another report", async ({ page }) => {
  await page.goto(CITY);
  const chips = (name: string) => page.getByRole("navigation", { name, exact: true }).getByRole("link");
  await expect(chips("Año")).toHaveText(["2026", "2025", "2024", "2023", "2022"]);
  await expect(chips("Hasta qué mes")).toHaveText(["Hasta marzo", "Hasta junio", "Hasta septiembre"]);

  await chips("Hasta qué mes").filter({ hasText: "Hasta marzo" }).click();
  await expect(answer(page)).toContainText("entre enero y marzo de 2026");
  await expect(big(page, "pagó")).toHaveText(short(totals("210105001", "20260301").paid));

  // A year that ended says what the whole year was.
  await chips("Año").filter({ hasText: "2025" }).click();
  await expect(answer(page)).toContainText("en todo 2025");
  await expect(big(page, "pagó")).toHaveText(short(totals("210105001", "20251201").paid));
  const same = table(page, "Los mismos meses de cada año").locator("tbody tr");
  await expect(same).toHaveCount(4);
  await shows(same.filter({ hasText: "2022" }), totals("210105001", "20221201").committed, totals("210105001", "20221201").paid);
  await same.getByRole("link", { name: "2023" }).click();
  await expect(answer(page)).toContainText("en todo 2023");
});

test("the file has every expense, and adds up to each part of the page", async ({ page }) => {
  await page.goto(CITY);
  const { name, rows } = await both(page);
  expect(name).toContain("traza-gastos-medellin-2026-09-");
  const year = ofYear(rows);
  const all = totals("210105001", "20260901");
  expect(sum(year, COMMITTED)).toBe(all.committed);
  expect(sum(year, PAID)).toBe(all.paid);
  expect(sum(rows, PAID) - all.paid).toBe(totals("210105001", "20260901", ["2", "3"]).paid);

  const inside = await unfold(page, "Ver quién lo gasta por dentro");
  for (const [label, column] of [
    ["Inversión por sector", "Sector"],
    ["Dependencias", "Dependencia"],
  ] as const) {
    const lines = (label === "Dependencias" ? inside : page).getByRole("region", { name: label, exact: true }).locator("tbody tr");
    const groups = by(year, column);
    await expect(lines).toHaveCount(groups.size);
    for (const [group, own] of groups) await shows(lines.filter({ has: page.locator("td:first-child").getByText(group, { exact: true }) }), sum(own, COMMITTED), sum(own, PAID));
  }

  // The largest sources and projects go first.
  for (const [label, column] of [
    ["Fuentes del dinero", "Fuente del dinero"],
    ["Proyectos de inversión", "Proyecto"],
  ] as const) {
    const groups = [...by(year, column).values()].sort((one, other) => sum(other, COMMITTED) - sum(one, COMMITTED));
    const lines = table(page, label).locator("tbody tr");
    await shows(lines.first(), sum(groups[0]!, COMMITTED), sum(groups[0]!, PAID));
    await shows(lines.nth(1), sum(groups[1]!, COMMITTED), sum(groups[1]!, PAID));
  }
});

test("from a sector to a project, and from it to the contracts with companies", async ({ page }) => {
  await page.goto(CITY);
  await table(page, "Inversión por sector").getByRole("link", { name: "Salud y protección social" }).click();
  await expect(page.getByRole("heading", { name: "Inversión en salud y protección social" })).toBeInViewport();
  await expect(table(page, "Productos de Salud y protección social").locator("tbody tr")).toHaveCount(2);
  await expect(page.locator("#proyectos")).toContainText("2 proyectos de este sector recibieron dinero de este presupuesto.");

  await page.getByRole("link", { name: "Prevención de riesgos en salud pública Medellín" }).click();
  await expect(title(page)).toHaveText("Prevención de riesgos en salud pública Medellín");
  await expect(page.getByRole("main")).toContainText("2025050010005");
  const spent = reported.filter((row) => row.codigo_entidad === "210105001" && row.bpin === "2025050010005" && row.periodo === "20260901");
  const add = (column: string) => spent.reduce((all, row) => all + Number(row[column]), 0);
  await shows(table(page, "Gasto del proyecto por año").locator("tbody tr").first(), add("compromisos"), add("pagos"));

  // The person who has a contract of this project is not counted as a company, nor named.
  const contracts = page.locator("#contratos");
  await expect(contracts).toContainText("3 contratos con empresas por $ 91,4 millones, sin los cancelados. Los contratos con personas no se muestran.");
  await expect(contracts.locator("tbody tr")).toHaveCount(3);
  const file = await both(page);
  expect(file.rows.map((row) => row.Contrato).sort()).toEqual(["CO1.PCCNTR.99010013", "CO1.PCCNTR.99010018", "CO1.PCCNTR.99010027"]);
  expect(sum(file.rows, "Valor en pesos")).toBe(91_400_000);

  await contracts.getByRole("link", { name: "CO1.PCCNTR.99010027" }).click();
  await expect(title(page)).toHaveText("Suministro de papelería, formularios y útiles de oficina para el hospital");
});

test("a long list of contracts goes by pages, and its values are read however they are written", async ({ page }) => {
  await page.goto(`${CITY}/2023050010006`);
  const contracts = page.locator("#contratos");
  await expect(contracts).toContainText("27 contratos con empresas por");
  await expect(contracts.locator("tbody tr")).toHaveCount(20);
  const { rows } = await taken(page);
  expect(rows).toHaveLength(27);
  for (const row of rows) expect(Number(row["Valor en pesos"])).toBeGreaterThan(18_000_000);
  await contracts.getByRole("link", { name: "Siguiente" }).click();
  await expect(contracts.locator("tbody tr")).toHaveCount(7);
  // Those of the older system lead to its page.
  await expect(contracts.locator("tbody tr").first().getByRole("link").first()).toHaveAttribute("href", /^https:\/\/www\.contratos\.gov\.co\//);
});

test("a person is never named, not even where only a person was hired", async ({ page }) => {
  await page.goto(`${CITY}/2024050010016`);
  await expect(page.getByRole("main")).toContainText("no publica contratos con empresas para este proyecto");
  for (const path of [CITY, `${CITY}/2024050010016`, `${CITY}/2025050010005`]) {
    for (const end of ["", "/archivo?formato=csv"]) {
      const said = await (await page.request.get(path + end)).text();
      expect(said).not.toMatch(/Persona de Muestra|1000000001/i);
    }
  }
});

test("a report that does not add up is not split as if it did", async ({ page }) => {
  // One account comes twice, so the parts are far more than the total.
  await page.goto("/markets/23079/dinero");
  const warning = page.getByRole("main").getByText(/sus gastos uno por uno suman/);
  await expect(warning).toContainText(`La entidad reportó ${short(totals("217923079", "20260901").committed)} comprometidos`);
  await expect(warning).toContainText("Traza no reparte el dinero por sectores ni por proyectos");
  await expect(table(page, "Para qué es el dinero")).toBeVisible();
  await expect(table(page, "Inversión por sector")).toHaveCount(0);
  await expect(page.locator("#proyectos")).toHaveCount(0);
  const { rows } = await both(page);
  expect(sum(rows, COMMITTED)).toBeGreaterThan(totals("217923079", "20260901").committed);

  // Something is missing, but what there is can be read.
  await page.goto("/markets/20060/dinero");
  await expect(page.getByRole("main")).toContainText("Lo que falta no está en las tablas que siguen.");
  await expect(table(page, "Inversión por sector")).toBeVisible();

  // An account that comes whole and also split counts once.
  await page.goto("/markets/05756/dinero");
  await expect(page.getByRole("main")).not.toContainText("no cuadra");
  expect(sum(ofYear((await taken(page)).rows), COMMITTED)).toBe(totals("215605756", "20260901").committed);
});

test("hospitals and institutes have accounts of their own", async ({ page }) => {
  await page.goto("/customers/709000202");
  await page.locator("#pagos").getByRole("link", { name: "En qué gasta su dinero" }).click();
  await expect(title(page)).toHaveText("En qué gasta Hospital San Ejemplo ESE");
  await expect(big(page, "comprometió")).toHaveText(short(totals("923272402", "20260901").committed));
  await expect(page.getByRole("complementary").last()).toContainText("NIT 999.000.202-6");

  await page.getByRole("navigation", { name: "Ruta" }).getByRole("link", { name: "Medellín" }).click();
  await page.getByRole("link", { name: "En qué gasta su dinero" }).click();
  const others = table(page, "Otras entidades públicas").locator("tbody tr");
  await expect(others).toHaveCount(2);
  const { committed, paid } = totals("923272402", "20260901");
  await shows(others.filter({ hasText: "Hospital San Ejemplo ESE" }), committed, paid);

  // The number of the government of a place leads to the page of the place.
  await page.goto("/customers/709000201");
  await page.locator("#pagos").getByRole("link", { name: "En qué gasta su dinero" }).click();
  await expect(title(page)).toHaveText("En qué gasta Bogotá, D.C.");
  await page.goto("/markets/dinero/entidades?nit=999000104");
  await expect(page.getByRole("heading", { name: "Esta entidad no reporta sus cuentas por separado" })).toBeVisible();
});

test("all the municipalities side by side, and all the departments", async ({ page }) => {
  await page.goto("/markets/dinero");
  const places = [...new Set(reported.filter((row) => row.periodo === "20260901" && String(row.codigo_entidad).startsWith("21")).map((row) => String(row.codigo_entidad)))];
  const all = places.map((code) => totals(code, "20260901"));
  const committed = all.reduce((total, one) => total + one.committed, 0);
  await expect(answer(page)).toHaveText(
    `${places.length} municipios comprometieron ${short(committed)} entre enero y septiembre de 2026 y ya pagaron el ${part(all.reduce((total, one) => total + one.paid, 0), committed)}.`,
  );
  const lines = page.locator("#lista tbody tr");
  await expect(lines.first()).toContainText("Bogotá, D.C.");
  await expect(lines).toHaveCount(20);
  const file = await both(page);
  expect(file.rows).toHaveLength(places.length);
  expect(sum(file.rows, COMMITTED)).toBe(committed);

  const paid = (row: Row) => Number(row[PAID]) / Number(row[COMMITTED]);
  const slowest = [...file.rows].sort((one, other) => paid(one) - paid(other))[0]!;
  await page.locator("#lista details.menu summary").click();
  await page.getByRole("link", { name: "Menos pagado" }).click();
  await expect(lines.first()).toContainText(slowest.Lugar!);

  // The map leads to the municipalities of one department.
  await page.locator(".map a[href='/markets/dinero?dep=05']").dispatchEvent("click");
  await expect(lines).toHaveCount(4);
  for (const line of await lines.all()) await expect(line).toContainText("Antioquia");
  await search(page, "Municipio o departamento", "sonson");
  await lines.getByRole("link", { name: "Sonsón" }).click();
  await expect(title(page)).toHaveText("En qué gasta Sonsón");

  await page.goto("/markets/dinero");
  await page.getByRole("link", { name: "Departamentos", exact: true }).click();
  await expect(answer(page)).toContainText("3 departamentos comprometieron");
  await expect(lines).toHaveCount(3);
  await lines.getByRole("link", { name: "Valle del Cauca" }).click();
  await expect(title(page)).toHaveText("En qué gasta Valle del Cauca");
});

test("the search box and the start of the section lead there", async ({ page }) => {
  await page.goto("/markets");
  await page.getByRole("link", { name: "¿En qué gasta un municipio su dinero?" }).click();
  await expect(title(page)).toHaveText("Cuánto dinero público se mueve y cuánto ya se pagó");
  const box = page.getByRole("combobox", { name: "Buscar en Traza" });
  await box.fill("en qué gasta sonsón");
  await page.getByRole("option", { name: /En qué gasta Sonsón/ }).click();
  await expect(title(page)).toHaveText("En qué gasta Sonsón");
});

test("the accounts of a place stay in a case with their source", async ({ page, request }) => {
  const name = unique("Obras de la ciudad");
  const path = await openCase(request, { title: name });
  await page.goto(`${CITY}?anio=2025&corte=12`);
  await press(page, "Guardar en un caso");
  const dialog = page.getByRole("dialog", { name: "Guardar en un caso" });
  await dialog.getByLabel("Caso").selectOption({ label: name });
  await press(dialog, "Guardar");
  await said(page, "Las cuentas quedaron como una nota");
  expect(new URL(page.url()).pathname).toBe(path);
  const main = page.getByRole("main");
  await expect(main).toContainText("En qué gasta Medellín, todo 2025");
  await expect(main).toContainText(`Comprometió ${short(totals("210105001", "20251201").committed)} en todo 2025`);
  await expect(main).toContainText("Inversión por sector");
});

test("someone reads all of it with a keyboard, a screen reader or a phone", async ({ page }) => {
  for (const path of [CITY, `${CITY}?sector=22`, `${CITY}/2025050010005`, "/markets/23079/dinero", "/markets/dinero", "/markets/dinero?nivel=departamentos", "/markets/dinero/entidades/923272402", "/markets/88/dinero"]) {
    await page.goto(path);
    await look(page);
  }
});

/** Finding any case of the workspace again, and handing several over at once. */
import { expect, test, type Page } from "@playwright/test";
import { day, marta, openCounterparty, openFolder, openWork, person, press, said, unfold, unique } from "./cases.js";

test.describe.configure({ mode: "parallel" });

/** A word that only the cases of one spec have. */
const word = () => unique("w").replace(" ", "");
const rows = (page: Page) => page.locator("#casos tbody").getByRole("row");
const field = (page: Page, name: string) => page.getByRole("combobox", { name, exact: true });

/** Types in the search field of the page and waits for the list to answer. */
async function look(page: Page, text: string, count: string) {
  await page.getByRole("searchbox", { name: "Buscar", exact: true }).fill(text);
  await expect(page.locator("#casos caption")).toHaveText(new RegExp(`^${count},`));
}

test("a case is found by its words, its company, its NIT or its identifier", async ({ page }) => {
  const mine = word();
  const coffee = `Café de la sede ${mine}`;
  const paper = `Cuadernos del colegio ${mine}`;
  const path = await openCounterparty(page, coffee, "Café Monte Verde");
  await openCounterparty(page, paper);
  await page.goto("/cases");
  await look(page, mine, "2 casos");
  await look(page, `${mine} SEDE cafe`, "1 caso");
  await expect(rows(page)).toContainText(coffee);
  await look(page, `llano ${mine}`, "1 caso");
  await expect(rows(page)).toContainText(paper);
  await expect(rows(page)).toContainText("Papeles del Llano SAS");
  await look(page, path.split("/").at(-1) as string, "1 caso");
  await expect(rows(page)).toContainText(coffee);

  await page.getByRole("searchbox", { name: "Buscar", exact: true }).fill("999.000.105");
  await expect(rows(page).filter({ hasText: coffee })).toBeVisible();
  await expect(rows(page).filter({ hasText: paper })).toHaveCount(0);

  // The address keeps the search, so it can be shared, reloaded and undone.
  await page.goto(`/cases?q=${mine}`);
  await field(page, "Tipo de caso").selectOption({ label: "Proveedores" });
  await expect(page).toHaveURL(new RegExp(`q=${mine}&tipo=shortlist$`));
  await expect(page.locator("#casos")).toContainText("Ningún caso coincide");
  await page.goBack();
  await expect(field(page, "Tipo de caso")).toHaveValue("");
  await expect(rows(page)).toHaveCount(2);
  await rows(page).filter({ hasText: paper }).getByRole("link", { name: paper }).click();
  await expect(page.getByRole("heading", { level: 1, name: paper })).toBeVisible();
});

test("filters say who has it, where it stands and what comes next", async ({ page }) => {
  const mine = word();
  const [one, two, three] = [`Contratar ${mine}`, `Comparar ${mine}`, `Apuntes ${mine}`];
  await openWork(page.request, one, { tasks: [{ title: "Pedir referencias", owner: "usr_marta", due: day(3) }] });
  await openWork(page.request, two, { names: ["Papeles del Llano", "Oficina Clara"], owner: "usr_marta" });
  await openFolder(page.request, three);
  const only = async (...titles: string[]) => {
    await expect(rows(page)).toHaveCount(titles.length);
    for (const title of titles) await expect(rows(page).filter({ hasText: title })).toHaveCount(1);
  };
  const filter = async (name: string, option: string, ...titles: string[]) => {
    await field(page, name).selectOption({ label: option });
    await only(...titles);
    await field(page, name).selectOption({ index: 0 });
    await only(one, two, three);
  };
  await page.goto(`/cases?q=${mine}`);
  await only(one, two, three);
  const first = rows(page).filter({ hasText: one });
  await expect(first).toContainText("Vence en 3 días");
  await expect(first).toContainText("1 tarea abierta");
  await expect(first).toContainText("verificación sin evidencia");
  await expect(rows(page).filter({ hasText: three })).toContainText("Nadie todavía");

  await filter("Tipo de caso", "Sin análisis", three);
  await filter("A cargo de", "Marta Ríos", two);
  await filter("Estado", "Selección, en preparación", two);
  await filter("Estado", "Decisión, pendiente", one, two);
  await filter("Próxima revisión", "En 7 días o antes", one);
  await filter("Próxima revisión", "Venció o vence hoy");
  await filter("Próxima revisión", "Sin fecha", two, three);
  await unfold(page, "Más filtros");
  await filter("Con tareas de", "Marta Ríos", one);
  await filter("Evidencia", "Falta evidencia", one);

  // What makes no sense together is explained without losing the filters.
  await page.getByLabel("Cambió desde").fill(day(0));
  await only(one, two, three);
  await page.getByLabel("Cambió hasta").fill(day(-3));
  await expect(page.locator("#casos")).toContainText("La primera fecha es posterior a la segunda");
  await expect(page.getByLabel("Cambió hasta")).toHaveValue(day(-3));
});

test("a later page never repeats or skips a case while someone else keeps saving", async ({ page, browser }) => {
  test.slow();
  const mine = word();
  const titles = Array.from({ length: 28 }, (_, index) => `Caso ${String(index + 1).padStart(2, "0")} ${mine}`);
  const oldest = await openWork(page.request, titles[0] as string);
  for (const title of titles.slice(1)) await openWork(page.request, title);
  await page.goto(`/cases?q=${mine}`);
  await expect(page.locator("#casos caption")).toHaveText(/^28 casos, primero lo último que cambió/);
  const read = () => rows(page).getByRole("link").allInnerTexts();
  const first = await read();
  expect(first).toEqual(titles.slice(3).reverse());

  // Marta changes the oldest case, which goes to the top, and opens another one.
  const other = await marta(browser);
  await other.goto(`/cases/${oldest.case_id}/tareas`);
  await other.getByLabel("Qué hay que hacer").fill("Llamar al proveedor");
  await press(other, "Agregar tarea");
  await said(other, "Tarea agregada");
  await openWork(other.request, `Caso nuevo ${mine}`);

  await page.getByRole("link", { name: "Ver más" }).click();
  await expect(page).toHaveURL(/cursor=/);
  await expect(page.locator("#casos")).toContainText("Vuelve al inicio para ver lo que cambió después");
  expect(await read()).toEqual(titles.slice(0, 3).reverse());
  await expect(page.locator("#casos caption")).toHaveText(/^28 casos/);
  await page.getByRole("link", { name: "Volver al inicio" }).click();
  await expect(page.locator("#casos caption")).toHaveText(/^29 casos/);
  expect((await read()).slice(0, 3)).toEqual([`Caso nuevo ${mine}`, titles[0], titles[27]]);
  await page.getByRole("columnheader", { name: "Próxima revisión" }).getByRole("link").click();
  await expect(page.locator("#casos caption")).toHaveText(/^29 casos, primero lo que vence antes/);

  // The address of a later page only works for whoever opened it.
  await page.goto(`/cases?q=${mine}`);
  const later = (await page.getByRole("link", { name: "Ver más" }).getAttribute("href")) as string;
  await other.goto(later);
  await expect(other.locator("#casos")).toContainText("La página solicitada pertenece a otra búsqueda");
  await other.getByRole("link", { name: "Volver al inicio de la lista" }).click();
  await expect(rows(other)).toHaveCount(25);
});

test("several cases change hands from the list, with a look before", async ({ page }) => {
  const mine = word();
  const titles = [`Entrega uno ${mine}`, `Entrega dos ${mine}`, `Entrega tres ${mine}`];
  for (const title of titles) await openWork(page.request, title);
  await openFolder(page.request, `Entrega sin análisis ${mine}`);
  await page.goto(`/cases?q=${mine}&tipo=relationship`);
  await expect(rows(page)).toHaveCount(3);
  await press(page, "Revisar el cambio");
  await expect(page.getByRole("alert")).toContainText("Elige una opción");
  await page.getByLabel("Pasar los marcados a").selectOption({ label: "Marta Ríos" });
  await press(page, "Revisar el cambio");
  await expect(page.getByRole("alert")).toContainText("Elige al menos un caso");
  await page.getByRole("checkbox", { name: `Marcar ${titles[0]}` }).check();
  await page.getByRole("checkbox", { name: `Marcar ${titles[2]}` }).check();
  await press(page, "Revisar el cambio");
  await expect(page.getByRole("heading", { name: "2 casos pasan a Marta Ríos" })).toBeVisible();
  await expect(page.getByRole("table")).toContainText(titles[2] as string);
  await page.getByRole("button", { name: "Pasar los casos" }).dblclick();
  await said(page, "2 casos asignados");
  await expect(page).toHaveURL(new RegExp(`/cases\\?q=${mine}&tipo=relationship$`));
  await expect(rows(page).filter({ hasText: "Marta Ríos" })).toHaveCount(2);
  await page.goto(`/cases?q=${mine}`);
  await expect(rows(page)).toHaveCount(4);
  await expect(page.getByRole("checkbox")).toHaveCount(3);
});

test("someone who only reads finds cases but has nothing to change", async ({ page, browser }) => {
  const mine = word();
  await openWork(page.request, `Solo lectura ${mine}`);
  const vera = await person(browser, "usr_vera");
  test.skip(!vera, "this server has nobody who only reads");
  await vera!.goto(`/cases?q=${mine}`);
  await expect(rows(vera!)).toHaveCount(1);
  await expect(vera!.getByRole("checkbox")).toHaveCount(0);
  await expect(vera!.getByRole("link", { name: "Abrir un caso" })).toHaveCount(0);
  await expect(vera!.getByRole("link", { name: "Conservación" })).toHaveCount(0);
});

type Item = { case_id: string; title: string; kind: string; owner: string | null; revision: number | null; status: string };
type Library = { items: Item[]; next_cursor: string | null; as_of: string; projection_watermark: number; order: string };

test("the API pages, filters and refuses as its contract says", async ({ page, browser }) => {
  const mine = word();
  const work = await openWork(page.request, `Por la API ${mine}`, { owner: "usr_marta" });
  await openFolder(page.request, `Carpeta por la API ${mine}`);
  const ask = (params: Record<string, string | number>) => page.request.get("/v1/case-library", { params });
  const read = async (params: Record<string, string | number>) => {
    const reply = await ask(params);
    expect(reply.status(), await reply.text()).toBe(200);
    return (await reply.json()) as Library;
  };
  const both = await read({ query: mine });
  expect(both.order).toBe("updated_desc_case_id/1");
  expect(both.items.map((item) => [item.kind, item.status, item.owner, item.revision])).toEqual([
    ["case", "open", null, null],
    ["relationship", "pending", "usr_marta", 1],
  ]);
  const first = await read({ query: mine, limit: 1 });
  expect(first.items).toHaveLength(1);
  const second = await read({ query: mine, limit: 1, cursor: first.next_cursor as string });
  expect(second.items.map((item) => item.case_id)).toEqual([work.case_id]);
  expect([second.next_cursor, second.as_of]).toEqual([null, first.as_of]);
  expect((await read({ query: mine, owner: "usr_marta", disposition: "pending", freshness: "missing" })).items).toHaveLength(1);
  expect((await read({ query: mine, updated_from: day(1) })).items).toHaveLength(0);

  const refused = async (params: Record<string, string | number>, status: number, code: string) => {
    const reply = await ask(params);
    expect(reply.status(), JSON.stringify(params)).toBe(status);
    expect(((await reply.json()) as { error: { code: string } }).error.code).toBe(code);
  };
  await refused({ updated_from: day(2), updated_to: day(1) }, 400, "CASE_LIBRARY_QUERY_INVALID");
  await refused({ kind: "case", owner: "usr_marta" }, 400, "CASE_LIBRARY_QUERY_INVALID");
  await refused({ updated_from: "1890-01-01" }, 400, "CASE_LIBRARY_QUERY_INVALID");
  await refused({ kind: "inventado" }, 422, "REQUEST_VALIDATION_FAILED");
  await refused({ limit: 51 }, 422, "REQUEST_VALIDATION_FAILED");
  await refused({ color: "azul" }, 422, "PARAMETERS_INVALID");
  await refused({ query: "otra", limit: 1, cursor: first.next_cursor as string }, 400, "CURSOR_SCOPE_MISMATCH");
  const other = await marta(browser);
  const borrowed = await other.request.get("/v1/case-library", { params: { query: mine, limit: 1, cursor: first.next_cursor as string } });
  expect(borrowed.status()).toBe(400);
});

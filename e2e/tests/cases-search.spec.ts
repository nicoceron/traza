/** The search box of every page, the page with all its results and the same search for other programs. */
import { devices, expect, test, type Page } from "@playwright/test";
import { marta, openCounterparty, openFolder, openWork, person, unique } from "./cases.js";

test.describe.configure({ mode: "parallel" });

/** A word that only the cases of one spec have. */
const word = () => unique("w").replace(" ", "");
const box = (page: Page) => page.getByRole("combobox", { name: "Buscar en Traza" });
const list = (page: Page) => page.getByRole("listbox", { name: "Resultados" });
const option = (page: Page, name: string) => list(page).getByRole("option", { name });
/** Everything under the box, also what it says when there is nothing to choose. */
const under = (page: Page) => page.locator(".omni .suggest");
/** The results of one kind in the page of the search. */
const results = (page: Page, heading: string) =>
  page.locator("#resultados section", { has: page.getByRole("heading", { level: 2, name: heading, exact: true }) });
/** What a screen reader says after something changed. */
const spoken = (page: Page) => page.locator("body > p[role=status]");
const idOf = (path: string) => path.split("/")[2] as string;

/** The result that Enter would open, as a screen reader follows it. */
async function chosen(page: Page): Promise<string | null> {
  const id = await box(page).getAttribute("aria-activedescendant");
  if (!id) return null;
  const one = page.locator(`#${id}`);
  await expect(one).toHaveAttribute("aria-selected", "true");
  await expect(list(page).locator("[aria-selected=true]")).toHaveCount(1);
  return (await one.textContent()) ?? "";
}

test("the box is used from the keyboard and says aloud what it finds", async ({ page }) => {
  const mine = word();
  const [first, second] = [`Contratar vigilancia ${mine}`, `Carpeta de vigilancia ${mine}`];
  const path = await openCounterparty(page, first);
  await openFolder(page.request, second);
  await page.goto("/cases");
  await page.keyboard.press("/");
  await expect(box(page)).toBeFocused();
  await expect(box(page)).toHaveAttribute("aria-expanded", "false");
  await page.keyboard.type(mine);
  await expect(list(page).getByRole("group", { name: "Casos" }).getByRole("option")).toHaveCount(2);
  await expect(box(page)).toHaveAttribute("aria-expanded", "true");
  expect(await list(page).getAttribute("id")).toBe(await box(page).getAttribute("aria-controls"));
  await expect(spoken(page)).toHaveText("2 resultados");
  expect(await chosen(page)).toBeNull();

  await page.keyboard.press("ArrowDown");
  expect(await chosen(page)).toContain(second);
  await page.keyboard.press("ArrowDown");
  expect(await chosen(page)).toContain(first);
  await page.keyboard.press("ArrowDown");
  expect(await chosen(page)).toContain(second);
  await page.keyboard.press("ArrowUp");
  expect(await chosen(page)).toContain(first);
  await expect(box(page)).toBeFocused();

  // Escape closes the list and nothing else. An arrow opens it again.
  await page.keyboard.press("Escape");
  await expect(list(page)).toHaveCount(0);
  await expect(box(page)).toHaveValue(mine);
  await expect(box(page)).toHaveAttribute("aria-expanded", "false");
  expect(await chosen(page)).toBeNull();
  await page.keyboard.press("ArrowUp");
  await expect(option(page, first)).toHaveAttribute("aria-selected", "true");

  // Writing again forgets what was chosen, so Enter never opens something from before.
  await page.keyboard.type("x");
  await expect(box(page)).not.toHaveAttribute("aria-activedescendant");
  await expect(under(page)).toContainText("Nada con ese texto");
  await expect(spoken(page)).toHaveText(/^Nada con ese texto/);
  await page.keyboard.press("Backspace");
  await expect(option(page, first)).toBeVisible();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(new RegExp(`${path}$`));
  await expect(page.getByRole("heading", { level: 1, name: first })).toBeVisible();
});

test("results are opened with the mouse, and the list closes when someone goes elsewhere", async ({ page }) => {
  const mine = word();
  const title = `Comprar sillas ${mine}`;
  const id = await openFolder(page.request, title);
  await page.goto("/cases");
  await box(page).fill(mine);
  await expect(option(page, title)).toBeVisible();
  await page.locator("#casos caption").click();
  await expect(list(page)).toHaveCount(0);
  await box(page).click();
  await expect(option(page, title)).toBeVisible();
  // The only thing after the box is the way to every result.
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Ver todos los resultados" })).toBeFocused();
  await expect(list(page)).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(list(page)).toHaveCount(0);

  await box(page).click();
  await option(page, title).click();
  await expect(page).toHaveURL(new RegExp(`/cases/${id}$`));
  // Coming back does not find the old list open.
  await page.goBack();
  await expect(page.getByRole("heading", { level: 1, name: "Casos" })).toBeVisible();
  await expect(list(page)).toHaveCount(0);
});

test("Enter opens every result, and each part of Traza can go on with the same text", async ({ page }) => {
  const mine = word();
  const title = `Renovar el arriendo ${mine}`;
  await openWork(page.request, title);
  await page.goto("/cases");
  await box(page).fill(mine);
  await box(page).press("Enter");
  await expect(page).toHaveURL(new RegExp(`/search\\?q=${mine}$`));
  const field = page.getByRole("searchbox", { name: "Qué buscas" });
  await expect(field).toHaveValue(mine);
  await expect(results(page, "Casos").getByRole("link", { name: title })).toBeVisible();
  await expect(results(page, "Casos")).toContainText("Contraparte, pendiente. Papeles del Llano SAS");

  const parts = results(page, `Buscar «${mine}» en`);
  for (const [name, address] of [
    ["Compradores", `/customers?q=${mine}`],
    ["Proveedores", `/suppliers?q=${mine}`],
    ["Verificar", `/screening?q=${mine}`],
    ["Territorio", `/markets?q=${mine}`],
    ["Mapa", `/geo?buscar=${mine}`],
    ["Atlas de fuentes", `/sources?q=${mine}`],
  ] as const) {
    await expect(parts.getByRole("link", { name, exact: true })).toHaveAttribute("href", address);
  }

  // The page answers while someone types, says what it did not find and where it looked.
  await field.fill(`${mine}nada`);
  await expect(page.getByRole("heading", { name: `Nada con «${mine}nada»` })).toBeVisible();
  await expect(page.locator("#resultados")).toContainText("Eso no quiere decir que no exista");
  await expect(spoken(page)).toHaveText(`Nada con «${mine}nada»`);
  await expect(page).toHaveURL(new RegExp(`q=${mine}nada$`));
  await field.fill("");
  await expect(page.getByRole("heading", { name: "Empieza por una de estas partes" })).toBeVisible();
  await field.fill("é");
  await expect(page.locator("#resultados")).toContainText("Escribe al menos dos letras o números");
  await field.fill(mine);
  await expect(spoken(page)).toHaveText("1 resultado");
  await parts.getByRole("link", { name: "Casos", exact: true }).click();
  await expect(page.locator("#casos caption")).toHaveText(/^1 caso,/);
  // Lists that change while someone types also say how they went.
  await page.getByRole("searchbox", { name: "Buscar", exact: true }).fill(`${mine}nada`);
  await expect(spoken(page)).toHaveText("Ningún caso coincide");
});

test("many cases with the same text are one step away", async ({ page }) => {
  const mine = word();
  for (let number = 1; number <= 6; number += 1) await openFolder(page.request, `Sede ${number} ${mine}`);
  await page.goto("/cases");
  await box(page).fill(mine);
  const cases = list(page).getByRole("group", { name: "Casos" });
  await expect(cases.getByRole("option")).toHaveCount(5);
  await cases.getByRole("option", { name: "Ver los 6 casos con este texto" }).click();
  await expect(page.locator("#casos caption")).toHaveText(/^6 casos,/);
});

test("a case is found by the NIT of its company, however it is written", async ({ page }) => {
  const title = `Café para la oficina ${word()}`;
  const path = await openCounterparty(page, title, "Café Monte Verde");
  for (const text of ["999000105", "999.000.105", `cafe OFICINA ${title.split(" ").at(-1)}`]) {
    const reply = await page.request.get("/v1/search", { params: { query: text } });
    const { groups } = (await reply.json()) as { groups: { kind: string; items: { case_id?: string }[]; truncated: boolean }[] };
    const cases = groups.find((group) => group.kind === "cases");
    // Other specs may have opened enough cases of the same company to leave this one out.
    if (!cases?.truncated) expect(cases?.items.map((item) => item.case_id), text).toContain(idOf(path));
  }
  await page.goto("/cases");
  await box(page).fill(`llano ${title.split(" ").at(-1)}`);
  await expect(under(page)).toContainText("Nada con ese texto");
});

test("the pages of Traza are found by what they are for", async ({ page, browser }) => {
  await page.goto("/cases");
  await box(page).fill("borradores");
  await expect(list(page).getByRole("group", { name: "Ir a" })).toContainText("Lo que dejaste a medio escribir");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1, name: "Textos sin guardar" })).toBeVisible();
  await box(page).fill("políticas verificacion");
  await option(page, "Políticas de verificación").click();
  await expect(page).toHaveURL(/\/policies$/);

  const reader = await person(browser, "usr_vera");
  test.skip(!reader, "this server has nobody who only reads");
  if (!reader) return;
  await box(reader).fill("caso");
  await expect(option(reader, "Lo que tu equipo está decidiendo")).toBeVisible();
  await expect(option(reader, "Abrir un caso")).toHaveCount(0);
  await box(reader).fill("retencion");
  await expect(under(reader).getByRole("link", { name: /Ver todos los resultados|Buscar en otra parte/ })).toBeVisible();
  await expect(option(reader, "Conservación")).toHaveCount(0);
});

test("a late answer never replaces a newer one or opens a list that was closed", async ({ page }) => {
  const mine = word();
  const [early, late] = [`Apuntes ${mine}`, `Bodega ${mine}`];
  await openFolder(page.request, early);
  await openFolder(page.request, late);
  await page.goto("/cases");
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route(`**/search/opciones?q=${mine}%20apuntes`, async (route) => {
    await held;
    await route.continue();
  });
  const slow = page.waitForRequest(/apuntes$/);
  await box(page).fill(`${mine} apuntes`);
  await slow;
  await expect(under(page)).toContainText("Buscando…");
  await box(page).fill(`${mine} bodega`);
  await expect(option(page, late)).toBeVisible();
  const answered = page.waitForResponse(/apuntes$/);
  release();
  await answered;
  await expect(option(page, late)).toBeVisible();
  await expect(option(page, early)).toHaveCount(0);

  await page.unroute(`**/search/opciones?q=${mine}%20apuntes`);
  await page.route("**/search/opciones?*", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 600));
    await route.continue();
  });
  const again = page.waitForResponse(/apuntes$/);
  await box(page).fill(`${mine} apuntes`);
  await page.waitForRequest(/apuntes$/);
  await page.keyboard.press("Escape");
  await again;
  await expect(list(page)).toHaveCount(0);
});

test("the box says when Traza does not answer, and works again by itself", async ({ page }) => {
  const mine = word();
  const title = `Transporte ${mine}`;
  await openFolder(page.request, title);
  await page.goto("/cases");
  await page.context().setOffline(true);
  await box(page).fill(mine);
  await expect(under(page)).toContainText("Traza no respondió. Intenta de nuevo.");
  await expect(spoken(page)).toHaveText("Traza no respondió. Intenta de nuevo.");
  await page.context().setOffline(false);
  await page.keyboard.press("ArrowDown");
  await expect(option(page, title)).toHaveAttribute("aria-selected", "true");
});

test("on a phone the list uses the whole screen", async ({ browser }) => {
  const context = await browser.newContext({ ...devices["Pixel 7"], viewport: { width: 375, height: 700 } });
  const page = await context.newPage();
  const mine = word();
  const title = `Mantenimiento de los ascensores de la sede principal ${mine}`;
  await openWork(page.request, title);
  await page.goto("/cases");
  await box(page).tap();
  await box(page).pressSequentially(mine);
  await expect(option(page, title)).toBeVisible();
  const area = await list(page).boundingBox();
  expect(area?.width).toBeGreaterThan(340);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await option(page, title).tap();
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
});

test("without scripts the box still opens every result", async ({ browser, page }) => {
  const mine = word();
  const title = `Impresoras ${mine}`;
  await openFolder(page.request, title);
  const context = await browser.newContext({ javaScriptEnabled: false });
  const plain = await context.newPage();
  await plain.goto("/cases");
  await box(plain).fill(mine);
  await box(plain).press("Enter");
  await results(plain, "Casos").getByRole("link", { name: title }).click();
  await expect(plain.getByRole("heading", { level: 1, name: title })).toBeVisible();
});

test("nobody finds a case that they may not open", async ({ page, browser }) => {
  const mine = word();
  const [open, hidden] = [`Asunto visible ${mine}`, `Asunto reservado ${mine}`];
  await openWork(page.request, open);
  const { case_id } = await openWork(page.request, hidden);
  const address = `/v1/lifecycle/cases/${case_id}`;
  const { version } = (await (await page.request.get(address)).json()) as { version: number };
  const restricted = await page.request.post(address, {
    headers: { "Idempotency-Key": `reserva-${case_id}` },
    data: { expected_version: version, access: "restricted", retain_until: null, reason: "Solo lo conoce quien lo abrió." },
  });
  expect(restricted.status(), await restricted.text()).toBe(200);

  for (const someone of [await marta(browser), await person(browser, "usr_ana"), await person(browser, "usr_vera"), page]) {
    if (!someone) continue;
    await someone.goto("/cases");
    await box(someone).fill(mine);
    await expect(option(someone, open)).toBeVisible();
    await expect(list(someone).getByRole("option")).toHaveCount(1);
    await expect(spoken(someone)).toHaveText("1 resultado");
    for (const text of [mine, hidden, case_id]) {
      const words = encodeURIComponent(text);
      expect(await (await someone.request.get(`/search/opciones?q=${words}`)).text()).not.toContain(`/cases/${case_id}`);
      expect(await (await someone.request.get(`/search?q=${words}`)).text()).not.toContain(`/cases/${case_id}`);
      const found = await (await someone.request.get(`/v1/search?query=${words}`)).text();
      expect(found).not.toContain(`"case_id":"${case_id}"`);
      expect(found).not.toContain(`"title":"${hidden}"`);
    }
  }
});

type Group = { kind: string; status: string; limit: number; truncated: boolean; safe_code: string | null; items: Record<string, unknown>[] };
type Search = { schema_version: string; query: string; scope: string; deadline_ms: number; groups: Group[] };

test("another program gets each kind apart, and never a case in the public search", async ({ page }) => {
  const title = `Licitación de uniformes ${word()}`;
  const { case_id, revision } = await openWork(page.request, title);
  const ask = async (path: string, query: string) => {
    const reply = await page.request.get(path, { params: { query } });
    expect(reply.status(), await reply.text()).toBe(200);
    expect(reply.headers()["cache-control"]).toContain("no-store");
    return (await reply.json()) as Search;
  };
  const found = await ask("/v1/search", `  ${title}  `);
  expect(found).toMatchObject({ schema_version: "workspace-search/1", scope: "private", query: title, deadline_ms: 4000 });
  expect(found.groups.map((group) => group.kind)).toEqual(["companies", "territories", "questions", "cases", "sources"]);
  for (const group of found.groups) {
    expect(group.limit).toBe(5);
    expect(group.items.length).toBeLessThanOrEqual(5);
    // A kind without an answer says why. It never looks like a search without matches.
    expect(group.safe_code === null).toBe(group.status === "ok");
    if (group.status !== "ok") expect(group.items).toEqual([]);
  }
  expect(found.groups[3]?.items).toEqual([
    { case_id, title, kind: "relationship", status: "pending", revision, owner: "usr_local", updated_at: expect.any(String) },
  ]);

  const published = await ask("/v1/search/public", title);
  expect(published.scope).toBe("public");
  expect(published.groups.map((group) => group.kind)).toEqual(["companies", "territories", "questions", "sources"]);
  expect(JSON.stringify(published.groups)).not.toContain(case_id);

  const [question] = (await ask("/v1/search", "licitaciones")).groups[2]?.items ?? [];
  expect(question).toMatchObject({ capability_id: "customers.public_buyers", route: "/customers", kind: "workflow" });
  for (const query of ["", "a", " a ", "x".repeat(121)]) {
    expect((await page.request.get("/v1/search", { params: { query } })).status(), query).toBe(422);
  }
  expect((await page.request.get("/v1/search?query=papel&orden=1")).status()).toBe(422);
});

test("an old link to a case still opens it", async ({ page }) => {
  const title = unique("Caso de un enlace viejo");
  const id = await openFolder(page.request, title);
  await page.goto(`/cases?case=${id}`);
  await expect(page).toHaveURL(new RegExp(`/cases/${id}$`));
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
});

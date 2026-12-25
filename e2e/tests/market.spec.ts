/** Who buys what a person sells and when, and who can supply what they need. */
import { expect, test, type Page } from "@playwright/test";
import { answer, figure, fits, listed, press, said, search, short, title, unfold, unique } from "./market.js";

test.describe.configure({ mode: "parallel" });

/** Five years, so the sample contracts stay inside the search for a long time. */
const YEARS = "anios=5";
const contracts = (page: Page) => page.locator("#contratos");

test("every figure about a buyer agrees with the contracts it lists", async ({ page }) => {
  await page.goto("/customers");
  await search(page, "Qué vendes", "papel");
  await expect(title(page)).toHaveText("Quién compra papel");
  const filters = await unfold(page, "Todas las categorías");
  await filters.getByLabel("Contratos firmados").selectOption("5");
  await press(filters, "Aplicar");
  await expect(page).toHaveURL(new RegExp(YEARS));

  const buyers: { name: string; href: string; text: string }[] = [];
  for (const row of await page.getByRole("table").getByRole("row").filter({ has: page.getByRole("link") }).all()) {
    const link = row.getByRole("link").first();
    buyers.push({ name: await link.innerText(), href: (await link.getAttribute("href"))!, text: await row.innerText() });
  }
  expect(buyers.length).toBeGreaterThan(5);
  const summary = await answer(page).innerText();

  let total = 0;
  for (const buyer of buyers) {
    await page.goto(buyer.href);
    await expect(title(page)).toHaveText(buyer.name);
    const found = await listed(contracts(page));
    const value = found.count > found.unknown ? short(found.total) : null;
    expect(buyer.text, buyer.name).toMatch(new RegExp(`\\b${found.count} contratos?\\b`));
    expect(buyer.text, buyer.name).toContain(value ?? "Sin valor publicado");
    await expect(figure(page, "contratos desde")).toHaveText(String(found.count));
    await expect(figure(page, "valor registrado")).toHaveText(value ?? "Sin dato");
    total += found.count;
  }
  expect(summary).toContain(`${buyers.length} entidades firmaron ${total} contratos`);
});

test("the pace of a buyer is the one its contracts show", async ({ page }) => {
  const paces = [
    { buyer: "709000201", pace: "Compra cada 6 meses", next: "febrero de 2027", signed: /feb|ago/ },
    { buyer: "709000202", pace: "Compra una vez al año, hacia abril", next: "abril de 2027", signed: /abr/ },
  ];
  for (const { buyer, pace, next, signed } of paces) {
    await page.goto(`/customers/${buyer}?q=papel&${YEARS}`);
    await expect(answer(page)).toContainText(pace);
    await expect(answer(page)).toContainText(next);
    const days = await contracts(page).locator("tbody td:nth-child(2)").allInnerTexts();
    expect(days.length).toBeGreaterThan(2);
    for (const day of days) expect(day).toMatch(signed);
  }
  // One purchase is not a pace.
  await page.goto(`/customers/709000207?q=papel&${YEARS}`);
  await expect(answer(page)).toContainText("no alcanza para estimar otra compra");
  await expect(figure(page, "siguiente compra")).toHaveCount(0);
});

test("chosen contracts become an opportunity that keeps them", async ({ page }) => {
  const name = unique("Papelería para la alcaldía");
  await page.goto("/customers");
  await search(page, "Qué vendes", "papelería");
  await page.getByRole("link", { name: "Alcaldía de Ejemplo" }).first().click();
  await page.getByRole("link", { name: "Guardar como oportunidad" }).click();
  const boxes = contracts(page).getByRole("checkbox");
  await boxes.first().uncheck();
  await page.getByLabel("Nombre de la oportunidad").fill(name);
  await press(page, "Guardar oportunidad");
  await expect(page.getByRole("alert")).toContainText("Elige al menos un registro");

  const chosen = contracts(page).getByRole("row").filter({ has: page.getByRole("checkbox") }).first();
  await chosen.getByRole("checkbox").check();
  const day = (await chosen.getByRole("cell").nth(1).innerText()).split("\n")[0]!;
  await page.getByLabel("Nota").fill("Compran en febrero y en agosto.");
  await press(page, "Guardar oportunidad");
  await said(page, "Oportunidad guardada");
  await expect(title(page)).toHaveText(name);
  const saved = page.getByRole("row").filter({ hasText: "Alcaldía de Ejemplo" });
  await expect(saved).toHaveCount(1);
  await expect(saved).toContainText(day);
  // It stays among the cases, and what it keeps can be read on a phone.
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/cases");
  await page.getByRole("link", { name }).click();
  await expect(title(page)).toHaveText(name);
  await fits(page);
});

test("an open process and a purchase plan can be saved too", async ({ page }) => {
  test.skip(Date.now() > Date.parse("2027-07-31"), "the sample plans have started by then");
  for (const [tab, order] of [["Procesos abiertos", "Primero los que cierran antes"], ["Planes de compra", "Primero los que empiezan antes"]] as const) {
    const name = unique(tab);
    await page.goto("/customers?q=papel");
    await page.getByRole("link", { name: tab }).first().click();
    const table = page.getByRole("table", { name: order });
    const box = table.getByRole("checkbox").first();
    const text = await table.locator("label").first().innerText();
    await box.check();
    await page.getByLabel("Nombre de la oportunidad").fill(name);
    await press(page, "Guardar oportunidad");
    await said(page, "Oportunidad guardada");
    await expect(title(page)).toHaveText(name);
    await expect(page.locator("main")).toContainText(text);
  }
});

test("someone who does not know the category starts from their own activity", async ({ page }) => {
  await page.goto("/customers");
  const help = await unfold(page, "Buscar por la actividad de tu empresa");
  await search(page, "Actividad de tu empresa", "comercio papelería");
  await expect(help).toHaveCount(0);
  await expect(answer(page)).toContainText("La actividad 4761 es comercio al por menor de libros");
  const looked = page.getByRole("link", { name: /^\d+ empresas activas$/ });
  const count = await looked.innerText();
  await page.getByRole("link", { name: /^Útiles de oficina/ }).click();
  await expect(title(page)).toHaveText("Quién compra útiles de oficina");
  await expect(page.getByRole("link", { name: "Alcaldía de Ejemplo" }).first()).toBeVisible();

  // The companies behind the answer are one step away, and they are the same ones.
  await page.goBack();
  await looked.click();
  await expect(answer(page)).toContainText(`${count} tienen la actividad 4761`);

  await page.goto("/customers");
  await unfold(page, "Buscar por la actividad de tu empresa");
  await search(page, "Actividad de tu empresa", "xyzzy");
  await expect(title(page)).toHaveText("Ninguna actividad tiene esas palabras");
});

test("a search that finds nothing says where it looked and what else to try", async ({ page }) => {
  await page.goto("/customers");
  await search(page, "Qué vendes", "ab");
  await expect(page.locator("main")).toContainText("Escribe algo más preciso");
  await search(page, "Qué vendes", "submarinos nucleares");
  await expect(page.locator("main")).toContainText("Nadie firmó contratos así en SECOP II");
  await page.getByRole("link", { name: "Buscar en los últimos cinco años" }).click();
  await expect(page).toHaveURL(new RegExp(YEARS));
  await page.getByRole("link", { name: "Procesos abiertos" }).first().click();
  await expect(page.locator("main")).toContainText(/No hay procesos abiertos con esas palabras.*Así estaba SECOP II el/s);
  expect((await page.goto("/customers?q=papel&familia=zz"))?.status()).toBe(422);
  await page.goto("/suppliers/999000888");
  await expect(page.locator("main")).toContainText("Traza no encontró nada con ese NIT");
});

test("a company page adds up, year by year, what the State bought from it", async ({ page }) => {
  await page.goto("/suppliers");
  await search(page, "Qué necesitas o qué empresa buscas", "papel");
  await expect(title(page)).toHaveText("Quién vende papel");
  const row = page.getByRole("row").filter({ hasText: "NIT 999.000.101-0" });
  await row.getByRole("link", { name: "Papeles del Llano SAS" }).click();
  await expect(title(page)).toHaveText("Papeles del Llano SAS");
  const found = await listed(contracts(page));
  await expect(answer(page)).toContainText(`Firmó ${found.count} contratos`);
  await expect(figure(page, "contratos con el Estado")).toHaveText(String(found.count));
  await expect(figure(page, "valor registrado, sin contar 1 contrato que no lo trae")).toHaveText(short(found.total));
  expect(found.unknown).toBe(1);

  // Another program that asks the API for one year reads the same as a person who opens it.
  const [known] = (await (await page.request.get("/v1/organizations/discover?query=999000101")).json()).candidates;
  let total = 0;
  for (const chip of await contracts(page).getByRole("link", { name: /^20\d\d \(\d+\)$/ }).allInnerTexts()) {
    const [year, count] = chip.match(/\d+/g)!;
    await contracts(page).getByRole("link", { name: chip }).click();
    await expect(contracts(page).locator("tbody tr")).toHaveCount(Number(count));
    const shown = await listed(contracts(page));
    const reply = await page.request.get(`/v1/organizations/candidates/${known.candidate_id}/procurement?year=${year}`);
    expect(reply.status(), await reply.text()).toBe(200);
    const read = await reply.json();
    expect(read.counts.matched_records).toBe(shown.count);
    if (shown.unknown === 0) expect(Number(read.registered_value.amount)).toBe(shown.total);
    total += shown.count;
  }
  expect(total).toBe(found.count);
});

test("a company is found by its NIT, with and without the check digit", async ({ page }) => {
  await page.goto("/suppliers");
  const field = "Qué necesitas o qué empresa buscas";
  for (const written of ["999000101", "999.000.101-0", "NIT 9990001010"]) {
    await search(page, field, written);
    await expect(page.getByRole("row").filter({ hasText: "NIT 999.000.101-0" })).toContainText("Papeles del Llano SAS");
  }
  await search(page, field, "999000101-9");
  await expect(page.locator("main")).toContainText("El dígito de verificación no corresponde a ese NIT");
  await search(page, field, "999000127");
  await expect(page.locator("main")).toContainText("su dígito de verificación no corresponde al NIT");
});

test("companies with the same name stay apart and each one says why it appears", async ({ page }) => {
  await page.goto("/suppliers?q=papeles+del+llano");
  await expect(answer(page)).toContainText("2 empresas tienen ese nombre o uno que lo contiene. Confirma el NIT antes de elegir.");
  const active = page.getByRole("row").filter({ hasText: "NIT 999.000.101-0" });
  const closed = page.getByRole("row").filter({ hasText: "NIT 999.000.121-8" });
  await expect(active).toContainText("Matrícula activa");
  await expect(active).toContainText("También aparece como PAPELES DEL LLANO LTDA");
  await expect(active).toContainText("Tiene todas las palabras");
  await expect(closed).toContainText("Matrícula cancelada");
  // Contracts of an account that two companies share belong to neither until somebody checks.
  await page.goto("/suppliers/999000110");
  await answer(page).getByRole("link", { name: "1 contrato público" }).click();
  await expect(page).toHaveURL(/#por-aclarar$/);
  await expect(page.locator("#por-aclarar")).toContainText("La cuenta aparece también con el NIT de otra empresa");
});

test("companies chosen in several searches are compared in one case", async ({ page }) => {
  const name = unique("Papel y aseo");
  const field = "Qué necesitas o qué empresa buscas";
  await page.goto("/suppliers");
  await search(page, field, "papelería");
  await page.getByRole("checkbox", { name: "Elegir Papeles del Llano SAS" }).check();
  await press(page, "Comparar las marcadas");
  await expect(page.getByRole("alert")).toContainText("Marca al menos dos empresas para compararlas");
  await press(page, "Buscar más");
  await expect(page.getByRole("group", { name: "Ya elegiste" })).toContainText(/Papeles del Llano SAS/i);
  await search(page, field, "aseo");
  await page.getByRole("checkbox", { name: "Elegir Suministros Andinos de Muestra SAS" }).check();
  await press(page, "Comparar las marcadas");
  await page.getByLabel("Título").fill(name);
  await page.getByLabel("Qué quieres decidir").fill("¿Quién nos vende papel y productos de aseo?");
  await page.getByLabel("Qué necesitas comprar").fill("Resmas y detergente para tres sedes.");
  await press(page, "Abrir el caso");
  await expect(title(page)).toHaveText(name);
  const suppliers = page.locator("main .tabs").getByRole("link", { name: "Proveedores" });
  await suppliers.click();
  await expect(suppliers).toHaveAttribute("aria-current", "page");
  await expect(page.locator("main")).toContainText(/Papeles del Llano SAS/i);
  await expect(page.locator("main")).toContainText(/Suministros Andinos de Muestra SAS/i);
});

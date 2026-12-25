/** Companies whose lists are read again by themselves, and the changes that wait for somebody. */
import { expect, test } from "@playwright/test";
import { accessible, fits } from "./market.js";
import { follow, LIST, listed, person, press, readNow, review, said, section, title, unfold, unique, watched } from "./work.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

test("a company is watched from its case, waits when somebody says so and changes its pace", async ({ page }) => {
  const { path, watch } = await watched(page, unique("Compra de papel"));
  await expect(title(page)).toHaveText("Papeles del Llano SAS");
  await expect(page.locator("main .lead")).toHaveText("Traza lee sus listas cada semana.");
  await expect(page.locator("#vigilancia dl").first()).toContainText("Al día");
  const answers = page.getByRole("region", { name: "Qué dice cada lista" });
  await expect(answers.getByRole("row").filter({ hasText: "Lista OFAC SDN" })).toContainText(/coincidencia/i);
  await expect(section(page, "Cambios encontrados")).toContainText("Ninguno desde que se vigila.");
  await expect(page.getByRole("link", { name: "Sanciones financieras de la Unión Europea" })).toBeVisible();
  await accessible(page);
  await fits(page);

  await press(page, "Pausar");
  await said(page, "En pausa");
  await expect(page.locator("#vigilancia dl").first()).toContainText("En pausa");
  await expect(page.getByRole("button", { name: "Leer ahora" })).toHaveCount(0);
  await press(page, "Reanudar");
  await said(page, "Traza vuelve a leer sus listas");
  const change = await unfold(page, "Cambiar");
  await change.getByLabel("Leer sus listas").selectOption("Cada mes");
  await press(change, "Guardar");
  await said(page, "Guardado");
  await expect(page.locator("main .lead")).toHaveText("Traza lee sus listas cada mes.");

  // The case says how its company is watched, and does not offer to watch it twice.
  await page.goto(`${path}/verificaciones`);
  await expect(page.getByText("Traza vuelve a leer sus listas cada mes.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Vigilar esta empresa" })).toHaveCount(0);
  await page.goto("/work/seguimientos");
  await page.getByRole("searchbox", { name: "Buscar" }).fill("papeles llano");
  const row = page.getByRole("region", { name: "Empresas vigiladas" }).getByRole("row").filter({ has: page.locator(`a[href="${watch}"]`) });
  await expect(row).toContainText("cada mes");
  await expect(row).toContainText("Al día");
  await accessible(page);
  await page.goto("/work/seguimientos?q=nadie+se+llama+as%C3%AD");
  await expect(page.locator("main")).toContainText("Ninguna empresa vigilada coincide.");
});

test("a company that enters a list becomes a change, and somebody looks at it and says what to do", async ({ page }) => {
  const { path, name, enter } = await listed(page);
  const watch = await follow(page, path);
  await expect(page.locator("#vigilancia")).toContainText("Sin coincidencias en una lista");
  // Its rules ask for nothing that a person has to look at by hand.
  await expect(page.getByText("Falta que mires")).toHaveCount(0);
  await enter();
  await readNow(page, watch);
  await expect(section(page, "Cambios encontrados")).toContainText(`Posible coincidencia nueva en ${LIST}`);

  // It waits in the same place for the whole team, and on the first page.
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /^\d+ cambios? por revisar$/ })).toBeVisible();
  await page.goto("/work/cambios");
  await accessible(page);
  await page.goto(watch);
  await section(page, "Cambios encontrados").getByRole("link").first().click();
  await expect(title(page)).toHaveText("Papeles del Llano SAS");
  await expect(page.locator("main .lead")).toHaveText(`Posible coincidencia nueva en ${LIST}.`);
  const compared = section(page, LIST);
  await expect(compared.getByRole("heading", { name: "Antes" })).toBeVisible();
  await expect(compared).toContainText("Mismo NIT");
  await accessible(page);
  await fits(page);

  const address = new URL(page.url()).pathname;
  await page.getByLabel("Qué miraste y qué decidiste").fill("Las entregas tarde fueron en 2024. Seguimos comprando con anticipo menor.");
  await press(page, "Marcar como revisado");
  await said(page, "Cambio revisado");
  await expect(section(page, "Qué se decidió")).toContainText("Seguimos comprando con anticipo menor.");
  await expect(section(page, "Historia").getByRole("listitem")).toHaveCount(2);
  await page.goto("/work/cambios?ver=revisados");
  await expect(page.locator(`a[href="${address}"]`)).toBeVisible();

  // Somebody may want to look at it again, and has to say why.
  await page.goto(address);
  await page.getByLabel("Por qué hay que mirarlo otra vez").fill("Llegó otra entrega tarde.");
  await press(page, "Dejar por revisar");
  await said(page, "Queda por revisar");
  await expect(section(page, "Por qué sigue por revisar")).toContainText("Llegó otra entrega tarde.");
  await page.goto(`${path}/verificaciones`);
  await expect(title(page)).toHaveText(name);
});

test("companies of a review start to be watched together, each one once", async ({ page }) => {
  const lot = await review(page, ["999000105", "999000122"]);
  await page.goto(lot);
  await page.getByRole("link", { name: "Vigilar estas empresas" }).click();
  await page.getByLabel("Leer sus listas").selectOption("Cada día");
  const both = page.getByRole("checkbox", { name: /Café Monte Verde SAS|Llano Papeles y Empaques SAS/ });
  await expect(both).toHaveCount(2);
  await press(page, "Empezar a vigilar");
  await said(page, "Ahora se vigilan 2 empresas");
  await page.goto(`/work/seguimientos/nuevo?lote=${lot.split("/").at(-1)}`);
  await expect(page.locator("main")).toContainText("2 empresas de esta lista ya se vigilan.");
  await expect(page.getByRole("button", { name: "Empezar a vigilar" })).toHaveCount(0);
});

test("whoever only reads sees what is watched and cannot touch it", async ({ page, browser }) => {
  const { watch } = await watched(page, unique("Compra de sobres"));
  const reader = await person(browser, "usr_vera");
  test.skip(!reader, "this server has no person who only reads");
  await reader!.goto(watch);
  await expect(reader!.locator("#vigilancia dl").first()).toContainText("Al día");
  for (const name of ["Leer ahora", "Pausar"]) await expect(reader!.getByRole("button", { name })).toHaveCount(0);
  await expect(reader!.locator("details.more", { hasText: "Cambiar" })).toHaveCount(0);
  await reader!.goto("/work");
  await expect(reader!.getByRole("link", { name: "Revisar empresas" })).toHaveCount(0);
});

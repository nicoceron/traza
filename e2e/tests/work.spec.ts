/** Reviewing many companies at once, and the portfolios where people keep them. */
import { expect, test } from "@playwright/test";
import { sheet, workbook } from "../support/xlsx.js";
import { accessible, figure, fits } from "./market.js";
import { day, download, finished, line, pathOf, person, press, review, said, section, title, unfold, unique, write } from "./work.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

test("a pasted list says what would happen with every company before anything starts", async ({ page }) => {
  await write(page, ["999000101", "999.000.102-1", "Construcciones Río Claro SAS", "999000104", "Empresa que nadie conoce", "Papeles del Llano"]);
  await expect(figure(page, "Se revisan")).toHaveText("2");
  await expect(figure(page, "Repetidas")).toHaveText("1");
  await expect(figure(page, "Por resolver")).toHaveText("3");
  const wrong = page.getByLabel("Escribiste");
  await expect(wrong.first()).toHaveAccessibleDescription(/El dígito de verificación no corresponde a ese NIT/);
  await expect(wrong.nth(1)).toHaveAccessibleDescription(/No aparece en los directorios públicos/);
  await expect(await unfold(page, "1 empresa repetida")).toContainText("999000104 es la misma que Construcciones Río Claro SAS");
  await accessible(page);

  // Two companies share that name, so a person says which one it is.
  await wrong.first().fill("999.000.102-8");
  await page.getByLabel("Cuál es Papeles del Llano").selectOption({ label: "Papeles del Llano Ltda, NIT 999.000.121-8, Cámara de comercio de Villavicencio" });
  await press(page, "Volver a revisar");
  await expect(figure(page, "Se revisan")).toHaveText("4");
  await expect(figure(page, "Por resolver")).toHaveText("1");
  const chosen = page.getByRole("region", { name: "Empresas que se revisan" });
  await expect(chosen).toContainText("Oficina Clara Ltda");
  await expect(chosen.getByRole("row").filter({ hasText: "999.000.121-8" })).toContainText("Escribiste Papeles del Llano");

  // The one that nobody could solve has to be left out on purpose.
  const start = page.getByRole("button", { name: "Revisar 4 empresas" });
  await start.click();
  await expect(title(page)).toHaveText("Revisa antes de empezar");
  await page.getByLabel("Empezar sin la que falta por resolver").check();
  await start.click();
  await finished(page);
  await expect(line(page, "Oficina Clara Ltda")).toContainText("Posible coincidencia en Multas y sanciones en SECOP II");
});

test("a review goes on by itself and answers which companies to look at", async ({ page }) => {
  const name = unique("Proveedores de papelería");
  const address = await review(page, ["999000101", "Tostadores de Ejemplo SAS"], name);
  await expect(page.locator("#lote .big")).toContainText("1 empresa tiene una posible coincidencia. Compara los datos antes de decidir.");
  await expect(line(page, "Papeles del Llano SAS")).toContainText("Posible coincidencia en Lista OFAC SDN");
  await expect(line(page, "Tostadores de Ejemplo SAS")).toContainText(/Sin coincidencias en \d+ listas/i);
  await page.getByRole("link", { name: "Posibles coincidencias (1)" }).click();
  await expect(page.getByRole("region", { name: "Empresas", exact: true }).locator("tbody tr")).toHaveCount(1);
  await accessible(page);
  await fits(page);

  await page.goto("/work/lotes");
  await expect(line(page, name)).toContainText("Terminado");
  await page.goto(address);
  await page.getByText("Descargar", { exact: true }).click();
  const file = await download(page, page.getByRole("link", { name: "Excel, con los resultados" }));
  expect(file.name).toMatch(/\.xlsx$/);
  const inside = sheet(file.bytes).map((row) => row.join("|"));
  expect(inside.find((row) => row.includes("Papeles del Llano SAS"))).toContain("Lista OFAC SDN");

  // The same company keeps its case, however many times it is reviewed.
  await write(page, ["999000126"]);
  await expect(line(page, "Tostadores de Ejemplo SAS").last()).toContainText("Ya tiene uno");
});

test("a file with two columns of companies asks which one to read", async ({ page }) => {
  const rows = [["Comprador", "Vendedor", "Valor"], [999000201, 999000103, 12_000_000], [999000202, 999000105, 9_500_000]];
  await page.goto("/work/lotes/nuevo");
  await page.getByLabel("Archivo de Excel o CSV").setInputFiles({ name: "contratos.xlsx", mimeType: "application/octet-stream", buffer: workbook([{ name: "Hoja1", rows }]) });
  await press(page, "Ver qué pasaría con cada una");
  await expect(title(page)).toHaveText("Qué columna tiene las empresas");
  await page.getByRole("radio", { name: "Vendedor" }).check();
  await press(page, "Seguir con esta columna");
  await expect(title(page)).toHaveText("Revisa antes de empezar");
  await expect(page.locator("main .lead")).toHaveText("contratos.xlsx, 2 empresas");
  const table = page.getByRole("region", { name: "Empresas que se revisan" });
  await expect(table).toContainText("Suministros Andinos de Muestra SAS");
  await expect(table).toContainText("Café Monte Verde SAS");
});

test("mistakes are told beside what somebody wrote, and nothing is lost", async ({ page }) => {
  await page.goto("/work/lotes/nuevo");
  await press(page, "Ver qué pasaría con cada una");
  await expect(page.getByRole("textbox", { name: "Empresas" })).toHaveAccessibleDescription(/Escribe al menos una empresa/);
  await page.getByRole("textbox", { name: "Empresas" }).fill(Array.from({ length: 201 }, (_, at) => `Empresa ${at}`).join("\n"));
  await press(page, "Ver qué pasaría con cada una");
  await expect(page.getByRole("textbox", { name: "Empresas" })).toHaveAccessibleDescription(/200/);
});

test("a portfolio says who looks after each company and when it is time to look again", async ({ page, browser }) => {
  const name = unique("Proveedores de la sede");
  const lot = await review(page, ["999000101", "999000102", "999000103"]);
  await page.goto(lot);
  await page.getByRole("link", { name: "Guardar como portafolio" }).click();
  await page.getByLabel("Nombre").fill(name);
  await page.getByLabel("Qué son para ustedes").fill("Proveedor");
  await press(page, "Crear el portafolio");
  await expect(title(page)).toHaveText(name);
  const table = page.getByRole("region", { name: "Empresas del portafolio" });
  await expect(table.locator("tbody tr")).toHaveCount(3);
  await expect(line(page, "Papeles del Llano SAS")).toContainText("Posible coincidencia en Lista OFAC SDN");
  await accessible(page);
  const portfolio = pathOf(page);

  await line(page, "Oficina Clara Ltda").getByRole("link", { name: "Cambiar" }).click();
  await page.getByLabel("Próxima revisión").fill(day(1));
  await page.getByLabel("Grupos").fill("Críticos, sede norte");
  await press(page, "Guardar");
  await said(page, "Guardado");
  await expect(line(page, "Oficina Clara Ltda")).toContainText("Vence mañana");
  await page.getByRole("link", { name: "Críticos" }).click();
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await page.goto("/work");
  await expect(line(page, "Oficina Clara Ltda")).toContainText(name);

  // Adding by name, once each, and leaving out who is no longer a supplier.
  await page.getByRole("link", { name: "Oficina Clara Ltda" }).first().click();
  await page.getByRole("navigation", { name: "Ruta" }).getByRole("link", { name }).click();
  await press(page, "Agregar empresas");
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("textbox", { name: "Empresas" }).fill("999000101\nEquipos de Oficina Ejemplo SAS");
  await press(dialog, "Agregar");
  await expect(page.getByRole("main")).toContainText("0 empresas agregadas");

  // The one that nobody has reviewed gets its case first.
  await expect(section(page, "Todavía no tienen un caso")).toContainText("Equipos de Oficina Ejemplo SAS");
  await press(page, "Revisar estas empresas");
  await press(page, "Revisar 1 empresa");
  await finished(page);
  await page.goto(portfolio);
  await press(page, "Agregar empresas");
  await dialog.getByRole("textbox", { name: "Empresas" }).fill("Equipos de Oficina Ejemplo SAS");
  await press(dialog, "Agregar");
  await expect(title(page)).toHaveText(name);
  await expect(table.locator("tbody tr")).toHaveCount(4);
  await expect(table).toContainText("Equipos de Oficina Ejemplo SAS");

  const reader = await person(browser, "usr_vera");
  if (!reader) return;
  await reader.goto(new URL(page.url()).pathname);
  await expect(title(reader)).toHaveText(name);
  await expect(reader.getByRole("button", { name: "Agregar empresas" })).toHaveCount(0);
  await expect(reader.getByRole("link", { name: "Cambiar" })).toHaveCount(0);
});

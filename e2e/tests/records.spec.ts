// Papers of a case, as the people who work with them: one member of the team notes what a file
// says and another one checks it.
import { type Page, expect } from "@playwright/test";
import { type Sample, endless, excel, pdf, word } from "./records.files.js";
import { RUN, certificate, fits, follow, openCase, press, row, test, titled, told, upload } from "./records.steps.js";

/** Drags the mouse over a phrase of the page being read, as anybody would. */
async function select(page: Page, phrase: string) {
  const text = page.getByRole("region", { name: "Texto de la página" });
  await expect(text).toContainText(phrase);
  const [from, to] = await text.evaluate((region, phrase) => {
    // Part of the phrase can be marked already, so it may be spread over several elements.
    const start = region.textContent.indexOf(phrase);
    const range = document.createRange();
    const walker = document.createTreeWalker(region, NodeFilter.SHOW_TEXT);
    let read = 0;
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const [first, last] = [start - read, start + phrase.length - read];
      read += node.nodeValue?.length ?? 0;
      if (first >= 0 && start < read) range.setStart(node, first);
      if (last > 0 && start + phrase.length <= read) {
        range.setEnd(node, last);
        break;
      }
    }
    range.startContainer.parentElement?.scrollIntoView({ block: "center", behavior: "instant" });
    const boxes = [...range.getClientRects()];
    const [open, close] = [boxes[0], boxes[boxes.length - 1]];
    return [
      { x: open.left + 1, y: (open.top + open.bottom) / 2 },
      { x: close.right - 1, y: (close.top + close.bottom) / 2 },
    ];
  }, phrase);
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(to.x, to.y, { steps: 5 });
  await page.mouse.up();
}

/** Selects a phrase and keeps what it says as a value of the case. */
async function note(page: Page, phrase: string, label: string, kind = "Texto") {
  await select(page, phrase);
  await press(page, "Anotar este dato");
  const dialog = page.getByRole("dialog", { name: "Anotar un dato" });
  await expect(dialog.getByLabel("La frase")).toHaveValue(phrase);
  await dialog.getByLabel("Qué dato es").fill(label);
  await dialog.getByLabel("Qué dice").fill(phrase);
  await dialog.getByLabel("Tipo de dato").selectOption({ label: kind });
  await press(dialog, "Guardar dato");
  await told(page, "Dato guardado. Falta que otra persona lo revise.");
}

/** The list beside the page. The words of the page itself lead to the same places. */
const noted = (page: Page) => page.getByRole("complementary");

test("una frase de un certificado se vuelve un dato que otra persona confirma", async ({ page, marta }) => {
  const work = await openCase(page, "¿Está al día esta empresa?");
  await page.goto(`${work}/documentos`);
  await expect(page.getByRole("heading", { name: "Todavía no hay archivos" })).toBeVisible();
  await upload(page, work, certificate);
  await fits(page);

  await follow(page, certificate.name);
  await expect(page.getByText("NIT: 999000101-0")).toBeVisible();
  const file = page.waitForEvent("download");
  await follow(page, "Descargar");
  expect((await file).suggestedFilename()).toBe(certificate.name);
  await follow(page, "Seguir a la página 2");
  await note(page, "3 de marzo de 2027", "Fecha de vencimiento");
  await fits(page);

  await follow(noted(page), "3 de marzo de 2027");
  await titled(page, "3 de marzo de 2027");
  await expect(page.getByText("en la página 2 de")).toBeVisible();
  await expect(page.getByText("otra persona tiene que confirmarlo")).toBeVisible();
  await expect(page.getByLabel("Sí, está bien")).toHaveCount(0);
  await fits(page);

  await marta.goto(page.url());
  await expect(marta.locator("mark")).toHaveText("3 de marzo de 2027");
  await marta.getByLabel("Sí, está bien").check();
  await marta.getByLabel("Qué miraste").fill("Abrí la página 2 y dice lo mismo.");
  await press(marta, "Guardar revisión");
  await told(marta, "Revisión guardada");
  await page.reload();
  await expect(page.getByText("Marta Ríos lo confirmó")).toBeVisible();
});

test("un dato mal copiado se corrige y vuelve a revisión", async ({ page, marta }) => {
  const work = await openCase(page, "¿Quién firma por esta empresa?");
  await upload(page, work, certificate);
  await follow(page, certificate.name);
  await note(page, "Papeles del Llano", "Razón social");
  await follow(noted(page), "Papeles del Llano");
  await titled(page, "Papeles del Llano");

  await marta.goto(page.url());
  await marta.getByLabel("No, está mal").check();
  await marta.getByLabel("Qué miraste").fill("Falta la sigla SAS al final del nombre.");
  await press(marta, "Guardar revisión");
  await told(marta, "Revisión guardada");

  await page.reload();
  await expect(page.getByText("Falta la sigla SAS al final del nombre.").first()).toBeVisible();
  await follow(page, "Corregir este dato");
  await select(page, "Papeles del Llano SAS");
  await press(page, "Usar esta frase");
  await expect(page.getByLabel("La frase")).toHaveValue("Papeles del Llano SAS");
  await page.getByLabel("Qué dice").fill("Papeles del Llano SAS");
  await page.getByLabel("Qué estaba mal").fill("Al nombre le faltaba la sigla.");
  await press(page, "Guardar corrección");
  await told(page, "Dato corregido. Otra persona tiene que revisarlo.");
  await titled(page, "Papeles del Llano SAS");
  await expect(page.getByText("Nadie más ha comprobado que el documento diga esto.")).toBeVisible();
  await expect(page.getByText("Marta Ríos lo rechazó")).toBeVisible();
});

test("una hoja de Excel conserva cada precio debajo de su título", async ({ page }) => {
  const work = await openCase(page, "¿Cuánto cuesta la papelería?");
  const prices = excel(`Precios ${RUN}.xlsx`, [
    ["Artículo", "Cantidad", "Valor unitario"],
    ["Resma carta", 400, 18500],
    ["Carpeta", "", 2100.5],
  ]);
  await upload(page, work, prices);
  await follow(page, prices.name);
  const folder = page.getByRole("row").filter({ hasText: "Carpeta" });
  await expect(folder.getByRole("cell").last()).toHaveText("2100,5");
  await note(page, "2100,5", "Precio de la carpeta", "Número");
  await follow(noted(page), "2100,5");
  await titled(page, "2100,5");
  // Next to the value, its document shows the row it came from and what each column is.
  await expect(page.getByRole("row").first()).toContainText("Valor unitario");
  await expect(page.locator("mark")).toHaveText("2100,5");
  await fits(page);
});

test("los dueños que nombra un certificado quedan con su fuente, su fecha y lo que falta saber", async ({ page, marta }) => {
  const work = await openCase(page, "¿De quién es esta empresa?");
  await upload(page, work, certificate);
  await follow(page, "Registrar dueños");
  await page.getByLabel("A qué fecha eran estos los dueños").fill("2026-11-30");
  await page.getByLabel("De dónde sale").selectOption({ label: `Documento, ${certificate.name}` });
  await page.getByLabel("Registro propio").check();
  await page.getByLabel("Nombre").fill("Inversiones El Roble SAS");
  await page.getByLabel("Qué es").selectOption({ label: "Empresa u organización" });
  await page.getByLabel("Participación (%)").fill("60");
  await press(page, "Agregar otro dueño");
  await page.getByLabel("Nombre").last().fill("Mateo Rincón");
  await page.getByLabel("Participación (%)").last().fill("50");
  await press(page, "Guardar dueños");
  await expect(page.getByRole("alert")).toHaveText("Las participaciones de una empresa suman más de 100 %.");
  await fits(page);
  await page.getByLabel("Participación (%)").last().fill("40");
  await press(page, "Guardar dueños");
  await told(page, "Dueños guardados. Falta que otra persona los revise.");
  await expect(page.getByText("No se sabe si están todos los dueños de Inversiones El Roble SAS.")).toBeVisible();

  await page.getByText("Cambiar lo declarado").click();
  await press(page, "Agregar otro dueño");
  await page.getByLabel("Nombre").last().fill("Tomás Arce");
  await page.getByLabel("Participación (%)").last().fill("100");
  await page.getByText("De qué empresa, votos y notas").last().click();
  await page.getByLabel("De qué empresa es dueño").last().fill("Inversiones El Roble SAS");
  await press(page, "Guardar cambios");
  await told(page, "Cambios guardados. Otra persona tiene que revisarlos.");
  await titled(page, "Dueños de Papeles del Llano SAS");
  const people = page.getByRole("region").or(page.locator("section")).filter({ hasText: "Personas al final de la cadena" }).last();
  await expect(people).toContainText("Tomás Arce");
  await expect(people).toContainText("60 %");
  await fits(page);

  await marta.goto(page.url());
  await marta.getByLabel("No, está mal").check();
  await marta.getByLabel("Qué miraste").fill("El certificado no nombra a Tomás Arce.");
  await press(marta, "Guardar revisión");
  await told(marta, "Revisión guardada");
  await page.goto(`${work}/documentos`);
  const declared = page.locator("section", { has: page.getByRole("heading", { name: "Dueños declarados" }) }).last();
  await expect(declared.getByRole("listitem").filter({ hasText: "Papeles del Llano SAS" })).toContainText("Rechazado");
});

test("lo que no se puede recibir dice por qué y no deja nada en el caso", async ({ page }) => {
  const work = await openCase(page, "¿Qué archivos recibe Traza?");
  await page.goto(`${work}/documentos`);
  const plain = (name: string, mimeType: string, text: string): Sample => ({ name, mimeType, buffer: Buffer.from(text) });
  const heavy = Buffer.concat([Buffer.from("%PDF-1.7\n"), Buffer.alloc(10_500_000)]);
  const refused: [Sample, string][] = [
    [plain("factura.pdf", "application/pdf", "<html><script>alert(1)</script></html>"), "está dañado o no es PDF"],
    [plain("logo.svg", "image/svg+xml", '<svg xmlns="http://www.w3.org/2000/svg"/>'), "está dañado o no es PDF"],
    [word("contrato.docx", "Contrato", [["word/vbaProject.bin", "Sub AutoOpen()"]]), "trae macros u otros programas"],
    [word("rutas.docx", "Contrato", [["../../fuera.txt", "x"]]), "rutas que apuntan fuera"],
    [endless("enorme.docx"), "se expande más de lo que Traza puede leer"],
    [{ name: "pesado.pdf", mimeType: "application/pdf", buffer: heavy }, "Pesa más de 10 MB"],
  ];
  await page.getByLabel("Archivo", { exact: true }).setInputFiles(refused.map(([file]) => file));
  await press(page, "Subir");
  for (const [file, why] of refused) {
    const sent = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: file.name }) });
    await expect(sent).toContainText(why, { timeout: 30_000 });
  }
  await page.reload();
  await expect(page.getByRole("heading", { name: "Todavía no hay archivos" })).toBeVisible();

  const scan = pdf(`Escaneado ${RUN}.pdf`, []);
  await upload(page, work, scan);
  await expect(row(page, scan.name)).toContainText("sin texto");
});

test("un archivo responde lo que pide la política cuando otra persona lo acepta", async ({ page, marta }) => {
  const [policy, rule] = [`Soportes de proveedores ${RUN}`, `Certificado vigente ${RUN}`];
  await page.goto("/policies/nueva");
  await page.getByLabel("Nombre").fill(policy);
  await page.getByLabel("Para qué sirve").fill("Saber quién puede firmar antes de contratar.");
  await press(page, "Agregar verificación");
  await page.getByLabel("Qué se verifica").last().fill(rule);
  await page.getByLabel("Fuente").last().selectOption({ label: "Una persona aporta la evidencia" });
  await page.getByLabel("Por qué se pide").last().fill("Muestra quién puede firmar por la empresa.");
  await page.getByLabel("Qué cambia en esta versión").fill("Primera versión");
  await press(page, "Guardar borrador");
  await press(page, "Publicar");
  await press(page.getByRole("dialog"), "Publicar");
  await told(page, "Política publicada");

  const work = await openCase(page, "¿Quién puede firmar?");
  await page.goto(`${work}/verificaciones`);
  await page.getByText("Aplicar una política").last().click();
  const published = page.getByLabel("Política publicada");
  const chosen = published.locator("option", { hasText: policy });
  await published.selectOption(await chosen.getAttribute("value"));
  await press(page, "Aplicar");
  await told(page, "Política aplicada");
  const missing = page.getByText(`Falta evidencia vigente en ${rule}`);
  await page.goto(`${work}/decision`);
  await expect(missing).toBeVisible();

  await upload(page, work, certificate);
  await page.getByLabel("Archivo que lo demuestra").selectOption({ label: certificate.name });
  await page.getByLabel("Dónde mirar").fill("La persona que firma está en la página 2.");
  await press(page, "Proponer archivo");
  await told(page, "Archivo propuesto. Falta que otra persona lo acepte.");
  await expect(page.getByLabel("Sí, sirve")).toHaveCount(0);
  await fits(page);

  await marta.goto(`${work}/documentos#soportes`);
  await expect(marta.getByText("La persona que firma está en la página 2.")).toBeVisible();
  await marta.getByLabel("Sí, sirve").check();
  await marta.getByLabel("Qué miraste").fill("El certificado nombra a Lucía Prada.");
  await press(marta, "Guardar respuesta");
  await told(marta, "Soporte aceptado");
  await page.goto(`${work}/decision`);
  await expect(page.getByRole("heading", { name: "Decisión" }).first()).toBeVisible();
  await expect(missing).toHaveCount(0);
});

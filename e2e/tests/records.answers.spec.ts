// What another company is asked for: it answers with nothing but its link, the team reads what it
// signed, and its papers leave when nothing keeps them.
import { type Page, expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { PHONE, RUN, ask, certificate, fits, follow, openCase, press, publishForm, test, titled, told } from "./records.steps.js";

const nit = (page: Page) => page.getByLabel("NIT", { exact: true });

async function declareOnlyOwner(page: Page) {
  await page.getByLabel("A qué fecha son estos los dueños").fill("2026-12-01");
  await page.getByLabel("Nombre").first().fill("Lucía Prada");
  await page.getByLabel("Participación (%)").first().fill("100");
  await press(page, "Continuar");
}

async function sign(page: Page) {
  await page.getByLabel("Tu nombre completo").fill("Lucía Prada");
  await page.getByLabel("Tu cargo").fill("Representante legal");
  await page.getByRole("checkbox", { name: "Acepto esta declaración" }).check();
  // Whoever is in a hurry presses twice, and still sends one answer.
  await page.getByRole("button", { name: "Firmar y enviar" }).dblclick();
  await titled(page, "Respuesta enviada");
}

test("otra empresa responde desde un teléfono y el equipo recibe lo que firmó", async ({ page, marta, lucia }) => {
  test.slow();
  const form = `Vinculación de proveedores ${RUN}`;
  const work = await openCase(page, "¿Le compramos la papelería de 2027?");
  await publishForm(page, form);
  await fits(page);
  const { door, request } = await ask(page, work, form);
  await fits(page);

  await test.step("ve quién pide, para qué y hasta cuándo", async () => {
    await lucia.goto(door);
    await titled(lucia, form);
    await expect(lucia.getByText("Hola, Lucía Prada.")).toBeVisible();
    await expect(lucia.getByText("Queremos comprarles la papelería de 2027.")).toBeVisible();
    await expect(lucia.getByText("Puedes responder hasta el")).toContainText("hora de Colombia");
    // The secret of the link does not stay in the address or in the history of the browser.
    expect(new URL(lucia.url()).hash).toBe("");
    await expect(lucia.getByRole("link", { name: "Casos" })).toHaveCount(0);
    await fits(lucia);
  });

  await test.step("lo que escribe se guarda solo y sigue ahí al volver", async () => {
    await follow(lucia, "Empezar");
    await fits(lucia);
    await nit(lucia).pressSequentially("999000101");
    await follow(lucia, "Atrás");
    await follow(lucia, "Seguir donde ibas");
    await expect(nit(lucia)).toHaveValue("999000101");
    // Pressing the empty part of the field leaves the cursor after what is written.
    await nit(lucia).click();
    await nit(lucia).pressSequentially("-0");
    await expect(lucia.getByText("Borrador guardado")).toBeVisible();
    await lucia.goto("about:blank");
    await lucia.goto(door);
    await follow(lucia, "Seguir donde ibas");
    await expect(nit(lucia)).toHaveValue("999000101-0");
    await press(lucia, "Continuar");
  });

  await test.step("dice quiénes son los dueños y ve cuánto falta", async () => {
    await lucia.getByLabel("A qué fecha son estos los dueños").fill("2026-12-01");
    await lucia.getByLabel("Nombre").fill("Lucía Prada");
    await lucia.getByLabel("Participación (%)").fill("55,5");
    await press(lucia, "Agregar otro dueño");
    await lucia.getByLabel("Nombre").last().fill("Inversiones El Roble SAS");
    await lucia.getByLabel("Qué es").last().selectOption({ label: "Empresa u organización" });
    await lucia.getByLabel("Participación (%)").last().fill("30");
    await fits(lucia);
    await press(lucia, "Continuar");
    await titled(lucia, "Documentos");
  });

  await test.step("si le falta algo lo sabe antes de firmar", async () => {
    await follow(lucia, "Continuar");
    await expect(lucia.getByRole("heading", { name: "Falta algo antes de enviar" })).toBeVisible();
    await expect(lucia.getByRole("button", { name: "Firmar y enviar" })).toHaveCount(0);
    await fits(lucia);
    await lucia.getByRole("link", { name: "Certificado de existencia y representación legal" }).click();
  });

  await test.step("entrega un documento, que el equipo todavía no puede abrir", async () => {
    await lucia.getByLabel("Archivo").setInputFiles(certificate);
    await expect(lucia.getByText("Recibido")).toBeVisible({ timeout: 30_000 });
    await fits(lucia);
    await page.goto(`${work}/documentos`);
    await expect(page.getByText("La otra empresa ya subió 1 archivo y todavía no ha enviado su respuesta.")).toBeVisible();
    await expect(page.getByRole("link", { name: certificate.name })).toHaveCount(0);
    await follow(lucia, "Continuar");
  });

  await test.step("revisa, firma una sola vez y recibe su comprobante", async () => {
    await expect(lucia.getByText("Falta saber de quién es el 14,5 % de la participación.")).toBeVisible();
    await fits(lucia);
    await sign(lucia);
    await expect(lucia.getByText("55,5 %")).toBeVisible();
    await fits(lucia);
  });
  const receipt = await lucia.locator("code").first().innerText();

  await test.step("el equipo ve las respuestas, el documento y el mismo comprobante", async () => {
    await page.goto(request);
    await expect(page.getByText(receipt)).toBeVisible();
    await expect(page.getByText("999000101-0")).toBeVisible();
    await expect(page.getByRole("link", { name: certificate.name })).toBeVisible();
    await fits(page);
    await press(page, "Cerrar la tarea con el comprobante");
    await told(page, "Tarea cerrada con el comprobante");
    await follow(page, "Guardarla en el caso para revisarla");
    await press(page, "Guardar dueños");
    await told(page, "Dueños guardados. Falta que otra persona los revise.");
  });

  await test.step("otra persona compara los dueños con lo que entregó la empresa", async () => {
    await marta.goto(page.url());
    await expect(marta.getByText("Traza no consulta ningún registro de dueños.")).toBeVisible();
    await marta.getByLabel("Sí, está bien").check();
    await marta.getByLabel("Qué miraste").fill("La lista dice lo mismo que la entrega.");
    await press(marta, "Guardar revisión");
    await told(marta, "Revisión guardada");
    await fits(marta);
  });

  await test.step("cambiar el formulario no cambia lo que ya se respondió", async () => {
    await page.goto("/kyb-templates");
    await follow(page, form);
    await follow(page, "Agregar una pregunta");
    await page.getByLabel("Pregunta", { exact: true }).fill("¿Entregan los sábados?");
    await press(page, "Agregar pregunta");
    await told(page, "Pregunta agregada al borrador");
    await press(page, "Publicar este formulario");
    await told(page, "Formulario publicado");
    await page.goto(request);
    await expect(page.getByText("999000101-0")).toBeVisible();
    await expect(page.getByText("¿Entregan los sábados?")).toHaveCount(0);
  });

  await test.step("el enlace ya no abre, tampoco en otro teléfono", async () => {
    await press(lucia, "Cerrar el comprobante");
    await titled(lucia, "Abre tu formulario");
    await lucia.goto("about:blank");
    await lucia.goto(door);
    await titled(lucia, "No se puede abrir");
    await fits(lucia);
  });
});

test("una pregunta aparece solo en los casos que la necesitan", async ({ page }) => {
  const form = `Registro de aliados ${RUN}`;
  const work = await openCase(page, "¿Qué se le pregunta a cada quien?");
  await page.goto("/kyb-templates/nuevo");
  await page.getByLabel("Nombre del formulario").fill(form);
  await press(page, "Crear borrador");
  await follow(page, "Agregar una pregunta");
  await page.getByLabel("Pregunta", { exact: true }).fill("¿Con qué marca trabajaremos?");
  await page.getByText("Pedirlo solo en algunos casos").click();
  await page.getByLabel("Relación").fill("Aliado");
  await fits(page);
  await press(page, "Agregar pregunta");
  await told(page, "Pregunta agregada al borrador");

  await follow(page, "Probarlo");
  await expect(page.getByLabel("¿Con qué marca trabajaremos?")).toHaveCount(0);
  await page.getByLabel("Relación").fill("aliado");
  await press(page, "Probar con estos datos");
  await expect(page.getByLabel("¿Con qué marca trabajaremos?")).toBeVisible();
  await fits(page);

  await page.getByRole("navigation", { name: "Ruta" }).getByRole("link", { name: form }).click();
  await press(page, "Publicar este formulario");
  await told(page, "Formulario publicado");
  // The case says that the company is a supplier.
  await page.goto(`${work}/documentos/solicitudes/nueva`);
  await follow(page, form);
  await page.getByText("1 cosa que no aplica a este caso").click();
  await expect(page.getByText("¿Con qué marca trabajaremos?")).toBeVisible();
});

test("una solicitud anulada deja de servir de inmediato y se puede pedir otra vez", async ({ page, lucia }) => {
  const form = `Datos bancarios ${RUN}`;
  const work = await openCase(page, "¿A qué cuenta pagamos?");
  await publishForm(page, form);
  const { door } = await ask(page, work, form);
  await lucia.goto(door);
  await follow(lucia, "Empezar");
  await nit(lucia).fill("999000101-0");

  await press(page, "Anular la solicitud");
  const dialog = page.getByRole("dialog", { name: "Anular esta solicitud" });
  await dialog.getByLabel("Por qué la anulas").fill("Se la mandamos a la persona equivocada.");
  await press(dialog, "Anular la solicitud");
  await told(page, "Solicitud anulada");

  await press(lucia, "Continuar");
  await expect(lucia.getByRole("alert")).toBeVisible();
  await lucia.goto("about:blank");
  await lucia.goto(door);
  await titled(lucia, "No se puede abrir");

  await press(page, "Cancelar la tarea");
  await told(page, "Tarea cancelada");
  await follow(page, "Pedirlo otra vez");
  await expect(page.getByLabel("Persona que recibirá el enlace")).toBeVisible();
});

test("un formulario se responde completo aunque los programas de la página no carguen", async ({ page, browser }) => {
  test.slow();
  const form = `Vinculación sin prisa ${RUN}`;
  const work = await openCase(page, "¿Responden desde un equipo viejo?");
  await publishForm(page, form);
  const { door, request } = await ask(page, work, form);
  const context = await browser.newContext({ ...PHONE, javaScriptEnabled: false });
  const lucia = await context.newPage();
  await lucia.goto("/submit");
  await lucia.getByLabel("Enlace que recibiste").fill(`Lucía, este es el enlace: https://ejemplo.invalid${door}`);
  await press(lucia, "Abrir");
  await follow(lucia, "Empezar");
  await nit(lucia).fill("999000101-0");
  await press(lucia, "Continuar");
  await declareOnlyOwner(lucia);
  await lucia.getByLabel("Archivo").setInputFiles(certificate);
  await press(lucia, "Subir archivo");
  await expect(lucia.getByText(certificate.name).first()).toBeVisible();
  await follow(lucia, "Continuar");
  await sign(lucia);
  await context.close();
  await page.goto(request);
  await expect(page.getByText("999000101-0")).toBeVisible();
});

test("un documento de otra empresa se elimina cuando nada obliga a conservarlo", async ({ page, lucia }) => {
  test.slow();
  const paper = "Certificado de existencia y representación legal";
  const form = `Vinculación temporal ${RUN}`;
  const work = await openCase(page, "¿Qué hacemos con sus papeles?");
  await publishForm(page, form);
  const { door, request } = await ask(page, work, form);
  await lucia.goto(door);
  await follow(lucia, "Empezar");
  await nit(lucia).fill("999000101-0");
  await press(lucia, "Continuar");
  await declareOnlyOwner(lucia);
  await lucia.getByLabel("Archivo").setInputFiles(certificate);
  await expect(lucia.getByText("Recibido")).toBeVisible({ timeout: 30_000 });
  await follow(lucia, "Continuar");
  await sign(lucia);

  await page.goto(request);
  await follow(page, certificate.name);
  await titled(page, certificate.name);
  const file = new URL(page.url()).pathname;
  await press(page, "Eliminar documento");
  await follow(page.getByRole("dialog"), "Ver cuándo se puede eliminar");
  await titled(page, paper);
  await expect(page.getByRole("heading", { name: "Todavía no se puede eliminar" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Eliminar este documento" })).toHaveCount(0);
  await fits(page);
  const removal = page.url();

  // The pages that decide how long a case is kept belong to another part of Traza.
  const decide = async (path: string, data: object) => {
    const headers = { "idempotency-key": randomUUID() };
    const reply = await page.request.post(`/v1/lifecycle${work}${path}`, { headers, data });
    expect(reply.ok(), await reply.text()).toBe(true);
    return reply.json();
  };
  const due = { access: "restricted", retain_until: "2026-01-31T05:00:00.000000Z" };
  await decide("", { ...due, reason: "Terminó la relación con la empresa.", expected_version: 0 });
  const order = "Un juez pidió conservar estos papeles.";
  const { holds } = await decide("/holds", { reason: order, expected_version: 1 });
  await page.goto(removal);
  await expect(page.getByText(order)).toBeVisible();
  await expect(page.getByRole("button", { name: "Eliminar este documento" })).toHaveCount(0);

  await decide(`/holds/${holds[0].hold_id}/release`, { reason: "El juez cerró el proceso.", expected_version: 2 });
  await page.goto(removal);
  await expect(page.getByRole("heading", { name: "Qué se borra al eliminarlo" })).toBeVisible();
  await fits(page);
  await page.getByLabel("Por qué se elimina").fill("Terminó el plazo de conservación del caso.");
  await page.getByRole("checkbox", { name: "Entiendo que no se puede deshacer" }).check();
  await press(page, "Eliminar este documento");
  await told(page, "Documento eliminado");
  await expect(page.getByText("Terminó el plazo de conservación del caso.")).toBeVisible();
  await expect(page.getByText("Archivo borrado")).toBeVisible({ timeout: 30_000 });
  expect((await page.request.get(`${file}/archivo`)).ok()).toBe(false);
  await page.goto("/lifecycle/documentos?estado=eliminados");
  await expect(page.getByRole("link", { name: paper }).first()).toBeVisible();
  await fits(page);
});

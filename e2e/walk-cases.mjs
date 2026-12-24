import { chromium } from "@playwright/test";
const [out] = process.argv.slice(2);
const base = "http://localhost:3910";
const A = "company-candidate-c6be612c60d38d61f49f328468b886eda76837447dc8f8dab550ccaea469006f";
const B = "company-candidate-aba9ce036de7ef35fadb837c794e50594c92d613d3ec7973e29282c9cec5b829";
const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, baseURL: base, reducedMotion: "reduce" });
context.setDefaultTimeout(4000);
const page = await context.newPage();
page.on("console", (m) => m.type() === "error" && console.log("  console:", m.text(), page.url()));
page.on("pageerror", (e) => console.log("  pageerror:", e.message));
let n = 0;
const shot = async (name) => page.screenshot({ path: `${out}/${String(++n).padStart(2, "0")}-${name}.png`, fullPage: true });
const step = async (name, work) => {
  try { await work(); console.log("ok  ", name); } catch (error) {
    console.log("FAIL", name, error.message.split("\n").slice(0, 6).join(" | "));
    const alert = await page.locator("[role=alert]").allTextContents().catch(() => []);
    if (alert.length) console.log("     alert:", alert.join(" / "));
    await shot(`fail-${name.replace(/\W+/g, "-")}`);
  }
};
const as = (id) => context.addCookies([{ name: "traza-persona", value: id, url: base }]);
const flash = (text) => page.getByRole("status").filter({ hasText: text }).waitFor();
const press = (name, root = page) => root.getByRole("button", { name, exact: true }).click();
let relationship, shortlist, market;

await step("create a policy", async () => {
  await page.goto("/policies"); await shot("policies-empty");
  await page.getByRole("link", { name: "Crear una política" }).first().click();
  await page.getByLabel("Nombre").fill("Verificación básica de proveedores");
  await page.getByLabel("Para qué sirve").fill("Confirmar identidad y listas antes de contratar.");
  await press("Agregar verificación");
  await page.getByLabel("Qué se verifica").last().fill("Certificado de existencia");
  await page.getByLabel("Fuente").last().selectOption({ label: "Una persona aporta la evidencia" });
  await page.getByLabel("Exigencia").last().selectOption({ label: "Opcional" }).catch(async () => console.log("   options:", await page.getByLabel("Exigencia").last().locator("option").allTextContents()));
  await page.getByLabel("Por qué se pide").last().fill("Confirma quién puede firmar.");
  await page.getByLabel("Qué cambia en esta versión").fill("Primera versión");
  await shot("policy-form");
  await press("Guardar borrador");
  await flash("Borrador guardado");
  await shot("policy-draft");
});
await step("publish it", async () => {
  await press("Publicar");
  await shot("policy-publish-dialog");
  await press("Publicar", page.getByRole("dialog"));
  await flash("Política publicada");
  await shot("policy-published");
});
await step("open a counterparty case", async () => {
  await page.goto(`/cases/nuevo`); await shot("case-kinds");
  await page.goto(`/cases/nuevo?tipo=relationship&empresa=${A}`);
  await page.getByLabel("Qué quieres decidir").fill("¿Podemos contratar a esta empresa para papelería?");
  await page.getByLabel("Qué relación tendrán").fill("Proveedor");
  await page.getByLabel("Para qué actividad").fill("Suministro de papelería");
  await shot("case-new");
  await press("Abrir el caso");
  await flash("Caso abierto");
  relationship = new URL(page.url()).pathname;
  await shot("case-summary");
});

const more = (name, root = page) => root.locator("summary").filter({ hasText: name }).last().click();
await step("write a note", async () => {
  await page.goto(relationship);
  await page.getByLabel("Agregar una nota").fill("Hablamos con la empresa. Envían el certificado el lunes.");
  await press("Guardar nota");
  await flash("Nota guardada");
  await shot("note");
});
await step("apply the policy", async () => {
  await page.goto(relationship + "/verificaciones"); await shot("checks-before");
  await more("Aplicar una política");
  await press("Aplicar");
  await flash("Política aplicada");
  await shot("checks-after");
});
await step("read the official lists", async () => {
  await press("Consultar listas oficiales");
  await flash("Listas consultadas");
  await shot("checks-lists");
});
await step("review one check", async () => {
  const check = page.locator("details.more").filter({ hasText: "Lista OFAC SDN" }).first();
  await check.locator("summary").first().click();
  await more("Revisar", check);
  await check.getByLabel("Es la misma empresa").selectOption({ label: "Confirmada" }).catch(async () => console.log("   identity:", await check.getByLabel("Es la misma empresa").locator("option").allTextContents()));
  await check.getByLabel("Aceptada", { exact: false }).first().check().catch(async () => console.log("   reviews:", await check.locator("fieldset label").allTextContents()));
  await check.getByLabel("Razón").first().fill("El NIT coincide y la lista no trae resultados.");
  await check.getByLabel("Qué lo demuestra").first().fill("Consulta guardada como evidencia del caso.");
  await check.getByLabel("Vigente hasta").first().fill("2027-06-30");
  await shot("check-review-form");
  await press("Guardar revisión", check);
  await flash("Revisión guardada");
  await shot("check-reviewed");
});
await step("ask someone else to review the other one", async () => {
  const check = page.locator("details.more").filter({ hasText: "Consejo de Seguridad" }).first();
  if (!(await check.getAttribute("open")) && (await check.getAttribute("open")) !== "") await check.locator("summary").first().click();
  await more("Pedir a otra persona que la revise", check);
  await press("Pedir la revisión", check);
  await shot("check-escalate-missing");
  await check.getByLabel("Para cuándo").fill("2027-01-15");
  await check.getByLabel("Qué debe mirar").fill("Comparar el nombre parecido con el NIT de la empresa.");
  await press("Pedir la revisión", check);
  await flash("Revisión pedida");
  await shot("check-escalated");
});
await step("tasks", async () => {
  await page.goto(relationship + "/tareas"); await shot("tasks-before");
  await page.getByLabel("Qué hay que hacer").fill("Pedir el certificado de existencia");
  await page.getByLabel("Fecha límite").fill("2027-01-20");
  await press("Agregar tarea");
  await flash("Tarea agregada");
  await more("Cerrar esta tarea");
  await page.getByLabel("Qué lo demuestra").fill("Llegó por correo el 24 de diciembre.");
  await shot("tasks");
  await press("Cerrar tarea");
  await flash("Tarea cerrada");
});
await step("cannot approve my own case", async () => {
  await page.goto(relationship + "/decision"); await shot("decision");
  await page.getByLabel("Aprobada", { exact: true }).check().catch(async () => console.log("   dispositions:", await page.locator("fieldset label").allTextContents()));
  await page.getByLabel("Por qué (opcional)").fill("Todo está en orden.");
  await press("Guardar decisión");
  await page.getByRole("alert").waitFor();
  console.log("     refused with:", await page.getByRole("alert").textContent());
  await shot("decision-refused");
});
await step("the reviewer resolves and approves", async () => {
  await as("usr_marta");
  await page.goto(relationship + "/verificaciones");
  const check = page.locator("details.more").filter({ hasText: "Consejo de Seguridad" }).first();
  if ((await check.getAttribute("open")) === null) await check.locator("summary").first().click();
  await more("Resolver", check);
  await check.getByLabel("Descartada", { exact: false }).first().check().catch(async () => console.log("   conclusions:", await check.locator("fieldset label").allTextContents()));
  await check.getByLabel("Qué lo demuestra").first().fill("El NIT no corresponde a la persona de la lista.");
  await check.getByLabel("Razón").first().fill("Es otra empresa con un nombre parecido.");
  await press("Guardar conclusión", check);
  await flash("Conclusión guardada");
  await shot("check-resolved");
});
await step("evidence, relations, history", async () => {
  for (const tab of ["evidencia", "relaciones", "historial", "historial/1"]) {
    const reply = await page.goto(`${relationship}/${tab}`);
    if (reply.status() !== 200) console.log("   status", tab, reply.status());
    await shot(tab.replace("/", "-"));
  }
});
await step("queue: acknowledge and hand over", async () => {
  await page.goto("/review-queue?de=all"); await shot("queue");
  await page.getByRole("button", { name: "Marcar visto" }).first().click();
  await page.getByRole("dialog").getByLabel("Por qué puede esperar").fill("Esperamos el certificado hasta el lunes.");
  await press("Marcar visto", page.getByRole("dialog"));
  await flash("Marcado como visto");
  await page.goto("/review-queue?de=all&vistos=all");
  await page.getByRole("checkbox", { name: /Marcar/ }).first().check();
  await page.getByLabel("Pasar los marcados a").selectOption({ label: "Marta Ríos" });
  await press("Revisar el cambio");
  await page.getByRole("button", { name: "Pasar los casos" }).waitFor();
  await shot("queue-preview");
  await press("Pasar los casos");
  await flash("asignado");
  await shot("queue-after");
});
await step("compare suppliers", async () => {
  await as("usr_local");
  await page.goto(`/cases/nuevo?tipo=shortlist&empresa=${A}&empresa=${B}`);
  await page.getByLabel("Título").fill("Papelería para la sede");
  await page.getByLabel("Qué quieres decidir").fill("¿Quién nos vende resmas de papel?");
  await page.getByLabel("Qué necesitas comprar").fill("Cien resmas de papel carta de 75 gramos.");
  await press("Abrir el caso");
  await flash("Caso abierto");
  shortlist = new URL(page.url()).pathname;
  await page.goto(shortlist + "/shortlist"); await shot("shortlist-empty");
  let total = 1900000;
  for (const name of ["Papeles del Llano SAS", "Oficina Clara Ltda"]) {
    const block = page.locator("section").filter({ has: page.getByRole("heading", { name, exact: true }) }).last();
    await more("Registrar la cotización", block);
    await block.getByLabel("Total").fill(String(total)); total += 150000;
    await block.getByLabel("Cantidad").fill("100");
    await block.getByLabel("Unidad").fill("Resma");
    await block.getByLabel("Impuestos").fill("IVA incluido");
    await block.getByLabel("Entrega", { exact: true }).fill("Puesto en la sede");
    await block.getByLabel("Término de entrega").fill("Entrega nacional");
    await block.getByLabel("Fecha de la cotización").fill("2026-12-20");
    await block.getByLabel("Vigente hasta").fill("2027-02-20");
    await block.getByLabel("Dónde está la cotización").fill("Correo del 20 de diciembre");
    await press("Guardar cotización", block);
    await flash("Cotización guardada");
  }
  await shot("shortlist-quotes");
});
await step("work on a purchase", async () => {
  await page.goto("/cases");
  await page.getByRole("link", { name: "Papelería para entidades de Bogotá" }).click();
  await shot("purchase-unstarted");
  await page.getByLabel("Qué quieres decidir").fill("¿Presentamos oferta a estas entidades?");
  await press("Empezar el análisis");
  await flash("Análisis empezado");
  await shot("purchase");
  await more("Evaluar con una cita");
  await page.getByLabel("Qué piden").fill("Papelería de oficina");
  await page.getByLabel("Compra", { exact: true }).selectOption({ index: 1 });
  await page.getByLabel("Copia el fragmento que lo dice").fill("Suministro de papelería");
  console.log("   conclusions:", await page.locator("fieldset label").allTextContents());
  await page.locator("fieldset label").first().click();
  await page.getByLabel("Por qué", { exact: true }).last().fill("Vendemos toda la línea que piden.");
  await press("Guardar evaluación");
  await flash("Evaluación guardada");
  await shot("purchase-assessed");
});
await step("list", async () => { await page.goto("/cases"); await shot("cases"); });
console.log(JSON.stringify({ relationship, shortlist }));
await browser.close();

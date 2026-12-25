import { expect, test, type Page } from "@playwright/test";
import {
  applyPolicy,
  choose,
  day,
  decide,
  marta,
  openCounterparty,
  openShortlist,
  person,
  press,
  publishPolicy,
  reviewList,
  said,
  savePurchases,
  section,
  unfold,
  unique,
  verify,
  writeRules,
  type Work,
} from "./cases.js";
import { pdf } from "./records.files.js";
import { follow, note, noted, upload } from "./records.steps.js";

test.describe.configure({ mode: "parallel" });

const refused = (page: Page) => page.getByRole("alert");

test("a counterparty is approved by someone who did not prepare the case", async ({ page, browser }) => {
  const policy = unique("Política de proveedores");
  await publishPolicy(page, policy);
  const title = unique("Verificación para aprobar");
  const path = await openCounterparty(page, title);
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  await expect(section(page, "Lo que sigue")).toContainText("política");
  await applyPolicy(page, path, policy);

  const other = await marta(browser);
  await decide(other, path, "Aprobada", "Entrega a tiempo y con soporte.", day(90));
  await expect(refused(other)).toContainText("Falta evidencia obligatoria");

  await page.goto(`${path}/verificaciones`);
  await press(page, "Consultar listas oficiales");
  await said(page, "Listas consultadas");
  await reviewList(page, "Lista OFAC SDN", "Aceptada");
  await reviewList(page, "Consejo de Seguridad", "Coincidencia descartada");

  // Whoever prepared the case is told who can approve it, and is refused if they insist.
  await page.goto(`${path}/decision`);
  await expect(page.getByRole("radio", { name: "Aprobada", exact: true })).toHaveCount(0);
  await expect(section(page, "Quién puede aprobar")).toContainText("Marta Ríos");
  const insist = await page.request.post(`${path}/decision`, {
    headers: { "x-traza": "form", accept: "application/json" },
    form: {
      _key: unique("insiste").replace(/\s/g, "-"),
      revision: (await page.locator("main input[name=revision]").first().inputValue()),
      disposition: "approved",
      rationale: "Todo está en orden.",
      expires_on: day(90),
    },
  });
  expect(insist.status()).toBe(403);
  expect(((await insist.json()) as { error: { safe_message: string } }).error.safe_message).toContain("Quien preparó el caso no puede aprobarlo");

  await other.goto(`${path}/decision`);
  await expect(section(other, "Antes de aprobar")).toContainText("Todo lo obligatorio está al día");
  await expect(section(other, "Quién puede aprobar")).toContainText("Tú puedes aprobarlo");
  await decide(other, path, "Aprobada", "Entrega a tiempo y con soporte.", day(0));
  await expect(refused(other)).toContainText("La aprobación debe vencer en una fecha futura");
  await other.getByLabel("Vence el").fill(day(90));
  await press(other, "Agregar alternativa");
  await other.getByLabel("Alternativa", { exact: true }).fill("Oficina Clara Ltda");
  await other.getByLabel("Por qué la consideraste").fill("Queda cerca de la sede.");
  await other.getByLabel("Por qué no", { exact: true }).fill("No responde a tiempo.");
  await press(other, "Guardar decisión");
  await said(other, "Decisión guardada");
  await expect(section(other, "Decisión actual")).toContainText("Marta Ríos");
  await expect(section(other, "Decisión actual")).toContainText("Oficina Clara Ltda");
  await expect(other.locator("main")).not.toContainText("Quién puede aprobar");

  await page.goto(path);
  await expect(section(page, "El caso")).toContainText("Aprobada");
  await expect(section(page, "Lo que sigue")).toContainText("La decisión quedó aprobada hasta el");
  await page.goto(`${path}/historial`);
  await expect(page.getByText("de Marta Ríos").first()).toBeVisible();
  await expect(page.locator("main")).toContainText("La decisión quedó «Aprobada» hasta el");
});

test("a person asks another one to review a check, and both see the answer and what changes later", async ({ page, browser }) => {
  const policy = unique("Política con segunda mirada");
  await publishPolicy(page, policy);
  const title = unique("Verificación con segunda mirada");
  const path = await openCounterparty(page, title);
  await applyPolicy(page, path, policy);
  await press(page, "Consultar listas oficiales");
  await said(page, "Listas consultadas");

  const mine = await unfold(page, "Consejo de Seguridad");
  const ask = await unfold(mine, "Pedir a otra persona que la revise");
  await ask.getByLabel("Quién la revisa").selectOption({ label: "Marta Ríos" });
  await ask.getByLabel("Para cuándo").fill(day(5));
  await ask.getByLabel("Qué debe mirar").fill("Compara el nombre parecido con el NIT de la empresa.");
  await press(ask, "Pedir la revisión");
  await said(page, "Revisión pedida");
  await expect(mine).toContainText("La revisa Marta Ríos");
  await expect(mine.getByText("Resolver", { exact: true })).toHaveCount(0);
  await page.goto(path);
  await expect(section(page, "Lo que sigue")).toContainText("Falta que Marta Ríos revise Lista del Consejo de Seguridad");

  // Her list leads to the case, the case says what she was asked, and that leads to the check.
  const other = await marta(browser);
  await other.goto(`/review-queue?de=assigned&q=${encodeURIComponent(title)}`);
  await other.getByRole("link", { name: title }).click();
  await section(other, "Lo que sigue").getByRole("link", { name: /te pidió revisar Lista del Consejo de Seguridad.*vence en 5 días/ }).click();
  await expect(other.getByText("Compara el nombre parecido con el NIT de la empresa.")).toBeInViewport();
  const answer = await unfold(await unfold(other, "Consejo de Seguridad"), "Resolver");
  await answer.getByRole("radio", { name: "Coincidencia descartada" }).check();
  await answer.getByLabel("Es la misma empresa").selectOption({ label: "Confirmada" });
  await answer.getByLabel("Vigente hasta").fill(day(120));
  await answer.getByLabel("Qué lo demuestra").fill("El NIT de la lista es de otra persona.");
  await answer.getByLabel("Razón").fill("Es otra empresa con un nombre parecido.");
  // Traza saves the conclusion, but the answer to the first try never arrives.
  let tries = 0;
  await other.route(`**${path}/escaladas/*`, async (route) => {
    tries += 1;
    if (tries > 1) return route.continue();
    await route.fetch({ maxRedirects: 0 });
    await route.abort("connectionreset");
  });
  await press(answer, "Guardar conclusión");
  await expect(refused(other).first()).toContainText("No hay conexión");
  const revision = async () => ((await (await page.request.get(`/v1/workflows/${path.split("/")[2]}`)).json()) as Work).revision;
  const saved = await revision();
  await press(answer, "Guardar conclusión");
  await said(other, "Conclusión guardada");
  expect(await revision()).toBe(saved);

  // Nothing about that list is missing now, and its reasons can be read.
  await page.goto(path);
  await expect(section(page, "Lo que sigue")).toContainText("Falta revisar Lista OFAC SDN");
  await expect(section(page, "Lo que sigue")).not.toContainText("Consejo de Seguridad");
  await page.goto(`${path}/verificaciones`);
  const answered = await unfold(page, "Consejo de Seguridad");
  await expect(answered).toContainText("Coincidencia descartada");
  await expect(answered).toContainText("Es otra empresa con un nombre parecido.");
  await page.goto(`${path}/tareas`);
  await expect(page.locator("main")).toContainText("Hecha");

  // Changing what she looked at asks her again, and says so before saving.
  await page.goto(`${path}/verificaciones`);
  const change = await unfold(await unfold(page, "Consejo de Seguridad"), "Cambiar lo que se revisó");
  await expect(change).toContainText("Marta Ríos ya respondió esta revisión");
  await expect(change.getByRole("group", { name: "Tu conclusión" })).toHaveCount(0);
  await change.getByLabel("Vigente hasta").fill(day(200));
  await press(change, "Guardar y pedir otra respuesta");
  await said(page, "Quien la revisó tiene que responder otra vez");
  await other.goto(path);
  await section(other, "Lo que sigue").getByRole("link", { name: /te pidió revisar Lista del Consejo de Seguridad/ }).click();
  const theirs = await unfold(other, "Consejo de Seguridad");
  await expect(theirs).toContainText("Algo cambió después de pedirla");
  const again = await unfold(theirs, "Resolver");
  await again.getByRole("radio", { name: "Coincidencia descartada" }).check();
  await again.getByLabel("Qué lo demuestra").fill("El NIT de la lista sigue siendo de otra persona.");
  await again.getByLabel("Razón").fill("Nada cambió sobre quién es la empresa.");
  await press(again, "Guardar conclusión");
  await said(other, "Conclusión guardada");
  await page.goto(path);
  await expect(section(page, "Lo que sigue")).not.toContainText("Consejo de Seguridad");
});

test("a review asked by mistake changes hands and is cancelled", async ({ page, browser }) => {
  const policy = unique("Política con cambio de persona");
  await publishPolicy(page, policy);
  const path = await openCounterparty(page, unique("Verificación con cambio de persona"));
  await applyPolicy(page, path, policy);
  await press(page, "Consultar listas oficiales");
  await said(page, "Listas consultadas");
  const other = await marta(browser);
  await other.goto(`${path}/verificaciones`);
  const check = await unfold(other, "Lista OFAC SDN");
  const ask = await unfold(check, "Pedir a otra persona que la revise");
  await ask.getByLabel("Quién la revisa").selectOption({ index: 1 });
  await ask.getByLabel("Para cuándo").fill(day(3));
  await ask.getByLabel("Qué debe mirar").fill("Confirma que la lista no trae a esta empresa.");
  await press(ask, "Pedir la revisión");
  await said(other, "Revisión pedida");
  const again = await unfold(await unfold(other, "Lista OFAC SDN"), "Cancelar la revisión");
  await again.getByLabel("Razón").fill("Ya no hace falta una segunda mirada.");
  await press(again, "Cancelar revisión");
  await said(other, "Revisión cancelada");
  await expect(await unfold(other, "Lista OFAC SDN")).not.toContainText("La revisa");
});

test("suppliers are compared by their quotes, one is chosen and someone else approves", async ({ page, browser }) => {
  const title = unique("Papel para la sede");
  const path = await openShortlist(page, title);
  await expect(section(page, "Lo que sigue").getByRole("link", { name: /^Falta la cotización de / })).toHaveCount(2);
  await page.goto(`${path}/shortlist`);
  await expect(section(page, "Cotizaciones")).toContainText("Todavía no se pueden comparar");
  const names = await section(page, "Cotizaciones").getByRole("row").getByRole("link").allInnerTexts();
  expect(names).toHaveLength(2);
  for (const [index, name] of names.entries()) {
    const form = await unfold(section(page, name), "Registrar la cotización");
    await form.getByLabel("Total").fill(String(2_100_000 - index * 200_000));
    await form.getByLabel("Cantidad").fill("100");
    await form.getByLabel("Unidad").fill("Resma");
    await form.getByLabel("Impuestos").fill("IVA incluido");
    await form.getByLabel("Entrega", { exact: true }).fill("Puesto en la sede");
    await form.getByLabel("Término de entrega").fill("Entrega nacional");
    await form.getByLabel("Fecha de la cotización").fill(day(-2));
    await form.getByLabel("Vigente hasta").fill(day(60));
    await form.getByLabel("Dónde está la cotización").fill("Correo del proveedor");
    await press(form, "Guardar cotización");
    await said(page, "Cotización guardada");
  }
  const table = section(page, "Cotizaciones");
  await expect(table).toContainText("La primera es la de menor total");
  await expect(table.getByRole("row").nth(1)).toContainText(names[1]!);
  await expect(table.getByRole("row").nth(1)).toContainText("1.900.000");

  await page.goto(path);
  await section(page, "Lo que sigue").getByRole("link", { name: "Elige un proveedor" }).click();
  const known = await unfold(section(page, names[1]!), "Editar lo que se sabe");
  await known.getByLabel("Identidad", { exact: true }).selectOption({ label: "Confirmada" });
  await known.getByLabel("Cómo la confirmaste").fill("Comparamos el NIT con el certificado.");
  await known.getByLabel("Qué puede hacer").fill("Entrega cien resmas en dos días.");
  await known.getByLabel("Qué lo demuestra").fill("Dos entregas del año pasado.");
  await press(known, "Guardar");
  await said(page, "Proveedor actualizado");

  const choice = await unfold(page, "Cambiar la selección");
  await choice.getByLabel("Proveedor elegido").selectOption({ label: names[1]! });
  await press(choice, "Guardar");
  await expect(choice.getByRole("alert")).toContainText("explica por qué");
  await choice.getByLabel("Por qué").fill("Es el menor total con la misma entrega.");
  await press(choice, "Guardar");
  await said(page, "Selección guardada");
  await expect(section(page, "Selección")).toContainText(names[1]!);
  await page.goto(path);
  await expect(section(page, "El caso")).toContainText("Proveedor elegido");
  await expect(section(page, "El caso").getByRole("link", { name: names[1]! })).toBeVisible();
  await expect(section(page, "Últimos cambios")).toContainText(`Se eligió a ${names[1]!}`);

  // Published policies cover counterparties. Here a person writes the rules and what they checked.
  await section(page, "Lo que sigue").getByRole("link", { name: "Registrarla" }).click();
  await section(page, "Antes de aprobar").getByRole("link", { name: "Escribe con qué reglas se decide" }).click();
  await writeRules(page, "Manual de compras");
  await verify(page, "Certificado de existencia vigente", "El certificado es de este mes.");
  await expect(await unfold(page, "Certificado de existencia vigente")).toContainText("Consultada");

  const other = await marta(browser);
  await decide(other, path, "Aprobada", "El proveedor cumple y cobra menos.", day(90));
  await said(other, "Decisión guardada");
  await page.goto(path);
  await expect(section(page, "Lo que sigue")).toContainText("La decisión quedó aprobada hasta el");
  await expect(section(page, "Alcance")).toContainText("Manual de compras");
  await page.goto(`/cases?q=${encodeURIComponent(title)}`);
  await expect(page.getByRole("row").filter({ hasText: title })).toContainText("Lo obligatorio está vigente");
});

test("a purchase is assessed with a quote, qualified and watched until it ends", async ({ page }) => {
  const title = unique("Papel para entidades");
  const { path, rows } = await savePurchases(page.request, title);
  await page.goto(path);
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  await page.getByLabel("Qué quieres decidir").fill("¿Presentamos oferta a estas entidades?");
  await page.getByLabel("Qué ofreces").fill("Papel bond carta de 75 gramos, hasta mil resmas al mes.");
  await press(page, "Empezar el análisis");
  await said(page, "Análisis empezado");

  const early = await unfold(page, "Actualizar el plan");
  await early.getByLabel("Etapa", { exact: true }).selectOption({ label: "En evaluación" });
  await early.getByLabel("Por qué queda en esa etapa").fill("Hay que leer los documentos.");
  await early.getByLabel("Qué sigue").fill("Pedir los estudios previos");
  await early.getByLabel("Para cuándo").fill(day(10));
  await press(early, "Guardar plan");
  await said(page, "Plan guardado");

  const row = rows[0]!;
  const words = row.description.split(/\s+/).slice(0, 4).join(" ");
  const form = await unfold(page, "Evaluar con una cita");
  await form.getByLabel("Compra", { exact: true }).selectOption({ index: 1 });
  await form.getByLabel("Qué piden").fill("Papel bond");
  await form.getByLabel("Copia el fragmento que lo dice").fill("Esto no lo dice nadie");
  await form.getByRole("radio", { name: "Sí, con soporte" }).check();
  await form.getByLabel("Por qué").fill("Vendemos el papel que piden, en la cantidad que piden.");
  await press(form, "Guardar evaluación");
  await expect(refused(page).first()).toContainText("Ese fragmento no está");
  await form.getByLabel("Copia el fragmento que lo dice").fill(words);
  await press(form, "Guardar evaluación");
  await said(page, "Evaluación guardada");
  await expect(section(page, "Lo que piden y lo que ofreces")).toContainText(words);

  const plan = await unfold(page, "Actualizar el plan");
  await plan.getByLabel("Etapa", { exact: true }).selectOption({ label: "Calificada" });
  await plan.getByLabel("Por qué encaja con lo que ofreces").fill("Vendemos toda la línea.");
  await press(plan, "Guardar plan");
  await said(page, "Plan guardado");
  await expect(section(page, "Plan")).toContainText("Calificada");

  const look = await unfold(page, "Revisar si un contrato está por terminar");
  await look.getByLabel("Contrato", { exact: true }).selectOption({ index: 1 });
  await look.getByLabel("Durante cuántos días").fill("365");
  await press(look, "Consultar el contrato");
  await expect(page.getByRole("heading", { name: "Lo que dice hoy la fuente" })).toBeVisible();
  await page.getByLabel("Qué harás con esto").fill("Preparar la oferta dos meses antes.");
  await press(page, "Guardar en el caso");
  await said(page, "Revisión guardada");
  await expect(section(page, "Contratos que terminan")).toContainText("Preparar la oferta dos meses antes.");
});

test("relationships are proposed, accepted, rejected and withdrawn", async ({ page, browser }) => {
  const path = await openCounterparty(page, unique("Relaciones de la empresa"));
  const other = await marta(browser);
  const guide = pdf(`${unique("Guía")}.pdf`, ["Despachado desde Bodega Fontibón", "Cliente: Oficina Clara Ltda"]);
  await upload(page, path, guide);
  await follow(page, guide.name);
  const reading = page.url();
  for (const [phrase, label] of [["Bodega Fontibón", "Bodega"], ["Oficina Clara Ltda", "Cliente"]] as const) {
    await note(page, phrase, label);
    // A relationship only stands on what somebody else already checked in the document.
    await other.goto(reading);
    await follow(noted(other), phrase);
    await other.getByLabel("Sí, está bien").check();
    await other.getByLabel("Qué miraste").fill("Abrí la guía y dice lo mismo.");
    await press(other, "Guardar revisión");
    await said(other, "Revisión guardada");
  }

  await page.goto(`${path}/relaciones`);
  const record = async (relation: string, phrase: string, why: string) => {
    const form = section(page, "Registrar una relación");
    await form.getByRole("radio", { name: relation }).check();
    await choose(form.getByLabel("Con quién o dónde"), phrase);
    await form.getByRole("group", { name: "Qué lo demuestra" }).getByRole("checkbox", { name: phrase }).check();
    await form.getByLabel("Por qué lo afirmas").fill(why);
    await press(form, "Registrar relación");
    await said(page, "Relación registrada");
  };
  await record("Opera en", "Bodega Fontibón", "La guía de despacho nombra esa bodega.");
  await record("Le vende a", "Oficina Clara Ltda", "El documento lo nombra como cliente.");
  const site = page.getByRole("article").filter({ hasText: "opera en" });
  const client = page.getByRole("article").filter({ hasText: "le vende a" });
  await expect(site).toContainText("Por revisar");

  const own = await unfold(site, "Revisar esta relación");
  await expect(own).toContainText("aceptarla le toca a otra persona");
  await expect(own.getByRole("radio", { name: "Aceptada" })).toHaveCount(0);

  await other.goto(`${path}/relaciones`);
  const judge = async (which: string, conclusion: string, why: string) => {
    const item = other.getByRole("article").filter({ hasText: which });
    const form = await unfold(item, "Revisar esta relación");
    await form.getByRole("radio", { name: conclusion }).check();
    await form.getByLabel("Razón").fill(why);
    await press(form, "Guardar revisión");
    await said(other, "Revisión guardada");
    await expect(item).toContainText(conclusion);
  };
  await judge("opera en", "Aceptada", "El documento nombra la bodega con claridad.");
  await judge("le vende a", "Rechazada", "El documento es anterior a la fecha del caso.");

  await page.goto(`${path}/relaciones`);
  const names = await site.getByRole("heading").innerText();
  const leave = await unfold(site, "Retirar esta relación");
  await leave.getByLabel("Por qué la retiras").fill("La empresa ya no despacha desde allí.");
  await press(leave, "Retirar");
  await said(page, "Relación retirada");
  await expect(site).toContainText("Retirada");
  await expect(site.getByRole("heading")).toHaveText(names);
  await expect(client).toContainText("Rechazada");
});

test("a policy goes from draft to published and is replaced by a newer one", async ({ page }) => {
  const name = unique("Política que cambia");
  const address = await publishPolicy(page, name);
  await expect(page.locator("main")).toContainText("Publicada");
  const path = await openCounterparty(page, unique("Caso con política que cambia"));
  await applyPolicy(page, path, name);

  await page.goto(address);
  await page.getByRole("link", { name: "Editar", exact: true }).click();
  await press(page, "Agregar verificación");
  await page.getByLabel("Qué se verifica").last().fill("Certificado de existencia");
  await page.getByLabel("Fuente").last().selectOption({ label: "Una persona aporta la evidencia" });
  await page.getByLabel("Exigencia").last().selectOption({ label: "Opcional" });
  await page.getByLabel("Por qué se pide").last().fill("Dice quién puede firmar.");
  await page.getByLabel("Qué cambia en esta versión").fill("Pedimos el certificado de existencia");
  await press(page, "Guardar borrador");
  await said(page, "Borrador guardado");
  await expect(page.locator("main")).toContainText("Certificado de existencia");

  // While the draft waits, cases keep using what is published.
  await page.goto(`${path}/verificaciones`);
  await expect(section(page, "Política")).toContainText("versión 2");
  await page.goto(address);
  await press(page, "Publicar");
  await press(page.getByRole("dialog"), "Publicar");
  await said(page, "Política publicada");
  await page.goto(`${path}/verificaciones`);
  await expect(section(page, "Política")).toContainText("versión 2");
  const form = await unfold(page, "Aplicar otra versión");
  await choose(form.getByLabel("Política publicada"), name);
  await press(form, "Aplicar");
  await said(page, "Política aplicada");
  await expect(page.locator("main")).toContainText("Certificado de existencia");
  await page.goto(address);
  await page.getByRole("link", { name: "Versión 1", exact: true }).click();
  await expect(page.locator("main")).toContainText("Esta es una versión anterior");
});

test("several cases go to another person at once and one is set aside", async ({ page }) => {
  const batch = unique("Entrega de turno");
  await openCounterparty(page, `${batch} uno`);
  await openCounterparty(page, `${batch} dos`, "Oficina Clara");
  await page.goto("/review-queue");
  await page.getByLabel("Buscar por título").fill(batch);
  const listed = page.locator("#cola").getByRole("listitem").filter({ has: page.getByRole("checkbox") });
  await expect(listed).toHaveCount(2);

  await listed.filter({ hasText: "dos" }).getByRole("button", { name: "Marcar visto" }).click();
  await page.getByRole("dialog").getByLabel("Por qué puede esperar").fill("Esperamos el certificado hasta el lunes.");
  await press(page.getByRole("dialog"), "Marcar visto");
  await said(page, "Marcado como visto");
  await expect(page.getByLabel("Buscar por título")).toHaveValue(batch);
  await expect(listed).toHaveCount(1);

  const filters = await unfold(page, "Más filtros");
  await filters.getByLabel("Vistos").selectOption({ label: "Vistos y sin ver" });
  await expect(listed).toHaveCount(2);
  await page.getByRole("checkbox", { name: `Marcar ${batch} uno` }).check();
  await page.getByRole("checkbox", { name: `Marcar ${batch} dos` }).check();
  await page.getByLabel("Pasar los marcados a").selectOption({ label: "Marta Ríos" });
  await press(page, "Revisar el cambio");
  await expect(page.getByRole("heading", { name: "2 casos pasan a Marta Ríos" })).toBeVisible();
  await press(page, "Pasar los casos");
  await said(page, "2 casos asignados");
  await page.goto(`/review-queue?de=all&vistos=all&q=${encodeURIComponent(batch)}`);
  await expect(listed.filter({ hasText: "Marta Ríos" })).toHaveCount(2);
});

test("an approval that reached its date is no longer an approval", async ({ page }) => {
  await page.goto(`/cases?q=${encodeURIComponent("Proveedor de café para la sede")}`);
  const sample = page.getByRole("link", { name: "Proveedor de café para la sede" }).first();
  test.skip(!(await sample.isVisible()), "this server has no approval from before");
  await sample.click();
  const path = new URL(page.url()).pathname;
  await expect(async () => {
    await page.goto(path);
    await expect(section(page, "El caso")).toContainText("Vencida", { timeout: 1_000 });
  }).toPass({ timeout: 20_000 });
  await page.goto(`${path}/tareas`);
  await expect(page.locator("main")).toContainText("Registrar una nueva decisión");
  await page.goto(`${path}/historial`);
  await expect(page.locator("main")).toContainText("llegó a su fecha de vencimiento");
  await expect(page.locator("main")).not.toContainText("La decisión volvió a quedar pendiente");
});

test("two people who edit the same case never lose each other's change", async ({ page, browser }) => {
  const path = await openCounterparty(page, unique("Caso entre dos"));
  const other = await marta(browser);
  await other.goto(path);
  await page.goto(path);
  await press(page, "Editar el alcance");
  await page.getByRole("dialog").getByLabel("Para qué actividad").fill("Papelería para dos sedes");
  await press(page.getByRole("dialog"), "Guardar alcance");
  await said(page, "Alcance guardado");

  await press(other, "Editar el alcance");
  await other.getByRole("dialog").getByLabel("Pregunta").fill("¿Les compramos también tinta?");
  await press(other.getByRole("dialog"), "Guardar alcance");
  await expect(refused(other).first()).toContainText("Otra persona cambió esto");
  await expect(other.getByRole("dialog").getByLabel("Pregunta")).toHaveValue("¿Les compramos también tinta?");
  await other.goto(path);
  await expect(section(other, "Alcance")).toContainText("Papelería para dos sedes");
});

test("a repeated click or a lost answer saves a thing once", async ({ page }) => {
  const path = await openCounterparty(page, unique("Caso con mala señal"));
  // The answer to the first try never arrives, although Traza saved the note.
  let lost = 0;
  await page.route(`**${path}/notas`, async (route) => {
    lost += 1;
    if (lost > 1) return route.continue();
    await route.fetch({ maxRedirects: 0 });
    await route.abort("connectionreset");
  });
  await page.getByLabel("Agregar una nota").fill("Llamamos y confirmaron el NIT.");
  await press(page, "Guardar nota");
  await expect(refused(page).first()).toBeVisible();
  await expect(page.getByLabel("Agregar una nota")).toHaveValue("Llamamos y confirmaron el NIT.");
  await press(page, "Guardar nota");
  await said(page, "Nota guardada");
  await expect(section(page, "Notas").getByText("Llamamos y confirmaron el NIT.")).toHaveCount(1);

  await page.goto(`${path}/tareas`);
  await page.getByLabel("Qué hay que hacer").fill("Pedir el certificado de existencia");
  await page.getByLabel("Fecha límite").fill(day(7));
  await page.getByRole("button", { name: "Agregar tarea" }).dblclick();
  await said(page, "Tarea agregada");
  await page.goto(`${path}/tareas`);
  await expect(page.locator("main").getByRole("heading", { name: "Pedir el certificado de existencia" })).toHaveCount(1);
});

test("a half-written form survives moving around the page", async ({ page }) => {
  const path = await openShortlist(page, unique("Comparación a medias"));
  await page.goto(`${path}/shortlist`);
  const form = await unfold(page, "Cambiar la selección");
  await form.getByLabel("Por qué").fill("Falta que contesten los dos proveedores.");
  await section(page, "Cotizaciones").getByRole("row").getByRole("link").first().click();
  await expect(page).toHaveURL(/#/);
  await expect(form.getByLabel("Por qué")).toHaveValue("Falta que contesten los dos proveedores.");
  await page.goBack();
  await expect(page).not.toHaveURL(/#/);
  await expect(form.getByLabel("Por qué")).toHaveValue("Falta que contesten los dos proveedores.");
});

test("a folder without companies or purchases keeps notes", async ({ page }) => {
  const title = unique("Ideas para el próximo año");
  const reply = await page.request.post("/v1/cases", {
    headers: { "Idempotency-Key": title.replace(/[^A-Za-z0-9]/g, "") },
    data: { title, description: "Lo que se nos ocurre en las reuniones.", purpose_code: "supplier_due_diligence" },
  });
  expect(reply.status(), await reply.text()).toBe(201);
  const { case_id } = (await reply.json()) as { case_id: string };
  await page.goto(`/cases/${case_id}`);
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  await expect(section(page, "Para decidir")).toContainText("solo guarda notas");
  await page.getByLabel("Agregar una nota").fill("Comparar el precio del papel reciclado.");
  await press(page, "Guardar nota");
  await said(page, "Nota guardada");
  await expect(section(page, "Notas")).toContainText("Comparar el precio del papel reciclado.");
});

test("a task and the folder follow the case, and only the reader's role limits what can be done", async ({ page, browser }) => {
  const title = unique("Caso con tareas");
  const path = await openCounterparty(page, title);
  await page.goto(`${path}/tareas`);
  await page.getByLabel("Qué hay que hacer").fill("Pedir referencias");
  await page.getByLabel("Responsable").selectOption({ label: "Marta Ríos" });
  await page.getByLabel("Fecha límite").fill(day(4));
  await press(page, "Agregar tarea");
  await said(page, "Tarea agregada");
  const close = await unfold(page, "Cerrar esta tarea");
  await close.getByLabel("Qué lo demuestra").fill("Llegaron dos cartas de clientes.");
  await press(close, "Cerrar tarea");
  await said(page, "Tarea cerrada");

  await page.goto(path);
  await press(page, "Cambiar carpeta");
  await page.getByRole("dialog").getByRole("radio", { name: "En pausa" }).check();
  await press(page.getByRole("dialog"), "Guardar");
  await said(page, "Carpeta actualizada");
  await expect(section(page, "El caso")).toContainText("En pausa");
  await press(page, "Cambiar responsable");
  await page.getByRole("dialog").getByLabel("Nueva persona a cargo").selectOption({ label: "Marta Ríos" });
  await press(page.getByRole("dialog"), "Cambiar");
  await said(page, "Responsable cambiado");
  await page.goto(`${path}/historial`);
  await expect(page.locator("main")).toContainText("a Marta Ríos");
  await expect(page.locator("main")).toContainText("Nueva tarea «Pedir referencias»");

  const vera = await person(browser, "usr_vera");
  test.skip(!vera, "this server has nobody who only reads");
  await vera!.goto(path);
  await expect(vera!.getByRole("heading", { level: 1, name: title })).toBeVisible();
  await expect(vera!.getByLabel("Agregar una nota")).toHaveCount(0);
  await expect(vera!.getByRole("button", { name: "Cambiar responsable" })).toHaveCount(0);
  const denied = await vera!.request.post(`${path}/notas`, { form: { _key: "vera-intenta-escribir", body: "No debería quedar" } });
  expect(denied.status()).toBe(403);
});

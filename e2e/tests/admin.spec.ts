/** Whether Traza works, how somebody asks for help and what happens with reports and suggestions. */
import { expect, test, type APIRequestContext, type Browser, type Locator, type Page } from "@playwright/test";
import {
  account,
  capability,
  colleague,
  key,
  layer,
  look,
  newCase,
  press,
  refusal,
  reopen,
  said,
  section,
  someone,
  unfold,
  unique,
  visitor,
  type Source,
} from "./operations.js";

/** Someone who uses Traza and does not run it. */
async function customer(browser: Browser, role: Parameters<typeof someone>[1]): Promise<Page> {
  const page = await someone(browser, role);
  test.skip(!page, "this server only knows the people who run it");
  return page!;
}

const lead = (page: Page) => page.locator("main p.lead");
const footLink = (page: Page, name: string | RegExp) => page.getByRole("contentinfo").getByRole("link", { name });

/** Answers without reading, as the foot of every page counts them. */
async function unread(page: Page): Promise<number> {
  const text = await footLink(page, /^Ayuda/).textContent();
  return Number(/(\d+) respuesta/.exec(text ?? "")?.[1] ?? 0);
}

/** Goes through a list until something is in it, as whoever looks for an old request does. */
async function reach(page: Page, name: string): Promise<Locator> {
  const link = page.locator("main").getByRole("link", { name });
  const more = page.getByRole("link", { name: "Ver más" });
  while (!(await link.count()) && (await more.count())) {
    const before = page.url();
    await more.click();
    await expect(page).not.toHaveURL(before);
  }
  return link;
}

/** Asks for help from the page of help and returns the address of the request. */
async function ask(page: Page, summary: string, about = "Otra cosa"): Promise<string> {
  await page.goto("/support/nueva");
  await page.getByLabel("Qué pasa, en una frase").fill(summary);
  await page.getByLabel("Cuéntalo con más detalle").fill("Lo intenté dos veces hoy y pasó lo mismo.");
  await page.getByLabel("Sobre qué es").selectOption(about);
  await press(page, "Enviar la solicitud");
  await said(page, "Enviamos tu solicitud");
  return page.url();
}

/** Answers a request as whoever runs Traza. */
async function answer(page: Page, state: string, text: string) {
  await page.getByRole("radio", { name: state }).check();
  await page.getByLabel("Tu respuesta").fill(text);
  await press(page, "Enviar la respuesta");
  await said(page, "Enviamos la respuesta");
}

type Message = { revision: number; status: string; sha256: string; previous_sha256: string | null };

test("a person asks for help from a case and follows the answer until it is solved", async ({ page, browser, request }) => {
  const person = await customer(browser, "Análisis");
  const id = await newCase(request, unique("Compra de papel para el archivo"));
  const summary = unique("No encuentro el informe que guardé ayer");

  await person.goto(`/cases/${id}/evidencia`);
  const before = await unread(person);
  await footLink(person, /^Ayuda/).click();
  await person.getByRole("link", { name: "Pedir ayuda con este caso" }).click();
  await expect(person.getByLabel("Con qué caso tiene que ver")).toHaveValue(id);
  await press(person, "Enviar la solicitud");
  await expect(person.getByLabel("Qué pasa, en una frase")).toBeFocused();
  await look(person);
  await person.getByLabel("Qué pasa, en una frase").fill(summary);
  await person.getByLabel("Cuéntalo con más detalle").fill("Lo guardé desde el caso y hoy la lista de informes sale vacía.");
  await person.getByLabel("Sobre qué es").selectOption("Algo falló en Traza");
  await person.getByRole("button", { name: "Enviar la solicitud" }).dblclick();
  await said(person, "Enviamos tu solicitud");
  await expect(lead(person)).toHaveText("Todavía nadie la ha respondido.");
  const address = person.url();
  await person.goto("/support/solicitudes");
  await expect(person.getByRole("link", { name: summary })).toHaveCount(1);

  // Whoever runs Traza has the request open in two windows at the same time.
  const other = await colleague(browser);
  await other.goto(address);
  await page.goto("/support/solicitudes");
  await (await reach(page, summary)).click();
  await expect(section(page, "Sobre esta solicitud")).toContainText(await account(person));
  await look(page);
  const question = unique("¿Con qué nombre lo guardaste?");
  await answer(page, "Falta información", question);
  await other.getByRole("radio", { name: "Cerrada" }).check();
  await other.getByLabel("Tu respuesta").fill("No hay ningún problema con los informes.");
  await press(other, "Enviar la respuesta");
  await expect(other.getByRole("alert").first()).toContainText("Alguien escribió en esta solicitud mientras la leías");

  // The answer finds its reader on any page, and stays there while something is owed.
  await person.goto(`/cases/${id}`);
  expect(await unread(person)).toBe(before + 1);
  await footLink(person, /^Ayuda/).click();
  await look(person);
  await section(person, "Te respondieron y falta un dato tuyo").getByRole("link", { name: summary }).click();
  await expect(lead(person)).toHaveText("Falta un dato tuyo para seguir.");
  await expect(section(person, "Conversación").getByRole("listitem").last()).toContainText(question);
  expect(await unread(person)).toBe(before);
  await look(person);
  await person.getByLabel("Tu respuesta").fill("Se llamaba Informe para la junta.");
  await press(person, "Enviar la respuesta");
  await said(person, "Enviamos tu mensaje");
  await expect(lead(person)).toHaveText("Tu último mensaje espera una respuesta.");

  await page.reload();
  await answer(page, "Resuelta", "Estaba en la versión anterior del caso. Ya lo ves en la lista de informes.");
  await person.reload();
  await expect(lead(person)).toHaveText(/^Se resolvió el /);
  await section(person, "Si sigue pasando").getByLabel("Qué pasa ahora").fill("Lo veo, pero no abre.");
  await press(person, "Abrir de nuevo");
  await said(person, "Enviamos tu mensaje");
  await expect(lead(person)).toHaveText("Tu último mensaje espera una respuesta.");

  await page.reload();
  await answer(page, "Cerrada", "Quedó abierto para todos los que ven el caso.");
  await person.reload();
  await expect(person.locator("main")).toContainText("En una solicitud cerrada ya no se puede escribir.");
  await expect(person.getByRole("textbox", { name: /respuesta|saber|pasa/ })).toHaveCount(0);
  await person.getByRole("link", { name: "Pedir ayuda de nuevo" }).click();
  await expect(person.getByLabel("Con qué caso tiene que ver")).toHaveValue(id);

  const history = await person.request.get(`/v1/support/requests/${address.split("/").pop()}/history`);
  const { items } = (await history.json()) as { items: Message[] };
  expect(items.map((one) => one.status)).toEqual(["closed", "open", "resolved", "open", "waiting_on_customer", "open"]);
  for (const [at, message] of items.entries()) {
    expect(message.revision).toBe(items.length - at);
    expect(message.previous_sha256).toBe(items[at + 1]?.sha256 ?? null);
  }
});

test("asking about a failure needs only what Traza does not know", async ({ page, browser }) => {
  const person = await customer(browser, "Análisis");
  const broken = await person.goto("/muestra/falla?como=interna");
  test.skip(broken?.status() !== 500, "nothing fails on purpose in this server");
  await person.getByRole("link", { name: "Pedir ayuda con este error" }).click();
  await expect(section(person, "Lo que Traza ya sabe")).toContainText("Traza tuvo un error");
  await expect(person.getByLabel("Qué pasa, en una frase")).toHaveValue("No se pudo abrir una página");
  await expect(person.getByLabel("Sobre qué es").locator("option:checked")).toHaveText("Algo falló en Traza");
  await look(person);
  const detail = unique("Entré desde un caso y la página no cargó");
  await person.getByLabel("Cuéntalo con más detalle").fill(detail);
  await press(person, "Enviar la solicitud");
  await said(person, "Enviamos tu solicitud");
  const address = person.url();

  // Nobody asks twice about the same failure without knowing it.
  await person.goto("/support/fallas");
  await look(person);
  await person.getByRole("row").nth(1).getByRole("link", { name: "Ver la solicitud" }).click();
  await expect(person).toHaveURL(address);

  await page.goto("/support/fallas");
  const row = page.getByRole("row").nth(1);
  await expect(row).toContainText(await account(person));
  await row.getByRole("link", { name: "No se pudo abrir una página" }).click();
  await expect(section(page, "Datos técnicos")).toContainText("GET /muestra/falla");
  await look(page);
  await page.getByRole("link", { name: "Ver la solicitud" }).click();
  await expect(section(page, "Conversación")).toContainText(detail);
  await expect(await unfold(page, "Datos técnicos")).toContainText("GET /muestra/falla");
  await look(page);
});

test("a check that did not finish appears once, with its reason and its case", async ({ browser, request }) => {
  const person = await customer(browser, "Análisis");
  const title = unique("Compra de sobres");
  const id = await newCase(request, title);
  const check = (outcome: string) => person.request.post("/muestra/consulta", { data: { unit: unique(outcome), case_id: id, outcome } });
  const failed = await check("failed");
  test.skip(failed.status() === 404, "nothing fails on purpose in this server");
  expect(failed.status()).toBe(503);
  expect((await check("partial")).ok()).toBe(true);

  await person.goto("/support/fallas");
  const rows = person.getByRole("row");
  await expect(rows.nth(1)).toContainText("La consulta de las listas de un caso quedó incompleta");
  await expect(rows.nth(1)).toContainText("Alguna fuente no respondió");
  await expect(rows.nth(2)).toContainText("La consulta de las listas de un caso falló");
  // What the person pressed and the check that it started are one failure.
  await expect(rows.filter({ hasText: "completar una acción" })).toHaveCount(0);
  await look(person);
  await rows.nth(2).getByRole("link", { name: "Pedir ayuda" }).click();
  await expect(section(person, "Lo que Traza ya sabe")).toContainText("La fuente no respondió");
  await expect(person.getByLabel("Con qué caso tiene que ver").locator("option:checked")).toHaveText(title);
  await look(person);
});

test("a wrong piece of evidence is reported and answered without changing its case", async ({ browser, request }) => {
  const person = await customer(browser, "Análisis");
  const reviewer = await customer(browser, "Revisión");
  const title = unique("Compra de cartón");
  const id = await newCase(request, title);
  const seal = async () => ((await (await request.get(`/v1/workflows/${id}`)).json()) as { sha256: string }).sha256;
  const before = await seal();
  expect(before).toBeTruthy();

  await person.goto(`/cases/${id}/evidencia`);
  await person.getByRole("link", { name: "Ver o reportar un problema con esta evidencia" }).first().click();
  await press(person, "Enviar el reporte");
  await expect(person.locator("main .error").first()).toBeVisible();
  await person.getByRole("radio", { name: "Es de otra empresa o entidad" }).check();
  const wrong = unique("El NIT es de una empresa que se llama casi igual");
  await person.getByLabel("Qué está mal").fill(wrong);
  await person.getByLabel("Qué esperabas encontrar").fill("La papelería que queda en el Llano.");
  await look(person);
  await press(person, "Enviar el reporte");
  await said(person, "Enviamos el reporte");
  await expect(section(person, "Qué se decidió")).toContainText("Todavía nadie lo ha revisado.");
  const address = person.url();

  // Whoever reviews data learns about it on the page of help.
  await reviewer.goto("/support");
  await reviewer.getByRole("link", { name: "Ver los problemas reportados" }).click();
  const waiting = section(reviewer, "Problemas con evidencia por revisar").getByRole("listitem").filter({ hasText: wrong });
  await expect(waiting).toContainText(title);
  await waiting.getByRole("link").first().click();
  await expect(reviewer).toHaveURL(address);
  await look(reviewer);
  await reviewer.getByRole("radio", { name: "Atendido" }).check();
  const reason = unique("Tienes razón, son dos empresas distintas");
  await reviewer.getByLabel("Por qué").fill(reason);
  await press(reviewer, "Guardar la decisión");
  await said(reviewer, "Guardamos la decisión");

  await person.reload();
  await expect(section(person, "Qué se decidió")).toContainText(reason);
  await expect(section(person, "Sobre este reporte")).toContainText("Atendido");
  expect(await seal()).toBe(before);

  // The report travels with the question, so nobody tells it again.
  await person.getByRole("link", { name: "Pedir ayuda con esto" }).click();
  await expect(section(person, "Lo que Traza ya sabe")).toContainText(wrong);
  await person.getByLabel("Cuéntalo con más detalle").fill("¿Cómo cambio la empresa del caso por la correcta?");
  await press(person, "Enviar la solicitud");
  await said(person, "Enviamos tu solicitud");
  await section(person, "Sobre esta solicitud").getByRole("link", { name: "Ver el reporte" }).click();
  await expect(person).toHaveURL(address);
});

test("a suggestion starts on the page it is about and its author reads what was decided", async ({ page, browser, request }) => {
  const person = await customer(browser, "Lectura");
  const id = await newCase(request, unique("Compra de resmas"));
  await person.goto(`/cases/${id}/evidencia`);
  const before = await unread(person);
  await footLink(person, "Sugerir un cambio").click();
  await expect(section(person, "Hacer una sugerencia")).toContainText("Es sobre la evidencia de un caso");
  await look(person);
  const idea = unique("Quiero descargar toda la evidencia de una vez");
  await person.getByLabel("Qué cambiarías y para qué te serviría").fill(idea);
  await press(person, "Enviar la sugerencia");
  await said(person, "Enviamos tu sugerencia");
  await expect(lead(person)).toHaveText("Todavía nadie ha decidido sobre ella.");

  await page.goto("/sugerencias");
  await expect(section(page, "Sugerencias de todos")).toBeVisible();
  await look(page);
  await (await reach(page, idea)).click();
  await page.getByRole("radio", { name: "No la haremos" }).check();
  const reason = unique("El informe del caso ya trae toda la evidencia");
  await page.getByLabel("Qué le dices a quien la hizo").fill(reason);
  await press(page, "Guardar la decisión");
  await said(page, "Guardamos la decisión");

  await person.goto("/cases");
  expect(await unread(person)).toBe(before + 1);
  await footLink(person, /^Ayuda/).click();
  await section(person, /respuestas? sin leer$/).getByRole("link", { name: idea }).click();
  await expect(section(person, "Qué se decidió")).toContainText(reason);
  await expect(lead(person)).toHaveText(/^No se va a hacer\./);
  expect(await unread(person)).toBe(before);
  await look(person);
});

/** Closes a source as whoever runs Traza does. */
async function pause(request: APIRequestContext, source: Source, message: string) {
  const reply = await request.post(`${capability(source.binding.capability_id)}/decisions`, {
    headers: { "Idempotency-Key": key() },
    data: {
      action: "quarantine",
      expected_revision: source.serving.decision_revision,
      reason: "Las zonas no coinciden con el plano oficial.",
      customer_message: message,
    },
  });
  expect(reply.status(), await reply.text()).toBe(200);
}

test("while a source is paused, whoever needs it reads why and sees what waits for it", async ({ browser, request }) => {
  const source = await layer(request, ["geo:bogota-land-use-2026", "geo:bogota-hazard-torrential"]);
  test.skip(!source, "this server has no city layer that is safe to close");
  const { capability_id: id, label } = source!.binding;
  const person = await customer(browser, "Lectura");
  const message = unique("Estamos comparando esta capa con el plano oficial. Vuelve mañana");
  try {
    await pause(request, source!, message);
    await person.goto("/support");
    await expect(lead(person)).toHaveText(/^Traza funciona, pero \d+ fuentes? no responden?\.$/);
    await expect(section(person, "Cómo está Traza ahora")).toContainText(message);
    await look(person);
    await section(person, "Cómo está Traza ahora").getByRole("link", { name: label }).click();
    await expect(section(person, /^En pausa desde el /)).toContainText(message);
    await expect(section(person, "Dónde aparece en Traza")).toContainText("Mapa");
    await section(person, "Qué está afectado").getByRole("link", { name: /^Seguimientos/ }).click();
    await expect(person).toHaveURL(/tipo=/);
    await look(person);
  } finally {
    await reopen(request, id);
  }
  await person.goto(`/support/afectado/${id}`);
  await expect(person.locator("main")).toContainText("Esta fuente está en servicio.");

  // Work saved with a source can be found before anything happens to it.
  const title = unique("Compra de sobres");
  await newCase(request, title);
  await person.goto("/support/afectado/company_directory");
  await (await reach(person, title)).click();
  await expect(person.getByRole("heading", { level: 1 })).toHaveText(title);
});

test("a damaged copy stops its own source, and the page of help says so and keeps working", async ({ browser, request }) => {
  const damage = (stays: boolean) => request.post("/muestra/dano", { form: { queda: String(stays) } });
  test.skip((await damage(true)).status() === 404, "only the sample server damages its copies");
  const person = await customer(browser, "Lectura");
  try {
    await person.goto("/support");
    await expect(lead(person)).toHaveText(/^Traza funciona, pero \d+ fuentes? no responden?\.$/);
    const now = section(person, "Cómo está Traza ahora");
    await expect(now).toContainText("Traza no puede abrir la copia que guarda de estos datos");
    await look(person);
    await now.getByRole("link", { name: "Directorio de empresas" }).click();
    await expect(section(person, "No responde")).toContainText("Lo que ya guardaste sigue disponible");
    await look(person);
  } finally {
    await damage(false);
  }
  await person.reload();
  await expect(person.locator("main")).toContainText("Esta fuente está en servicio.");
});

test("nobody opens what somebody else asked, and only whoever runs Traza answers", async ({ browser, request }) => {
  const person = await customer(browser, "Lectura");
  const address = await ask(person, unique("No sé a quién pedirle acceso a un caso"), "Acceso o permisos");
  const id = address.split("/").pop();
  const other = await customer(browser, "Análisis");
  expect((await other.goto(address))?.status()).toBe(404);
  await expect(lead(other)).toHaveText("Esa solicitud de ayuda no existe.");
  expect(await refusal(await other.request.get(`/v1/support/requests/${id}`))).toEqual([404, "SUPPORT_REQUEST_NOT_FOUND"]);
  const reply = await person.request.post(`/v1/support/requests/${id}/respond`, {
    headers: { "Idempotency-Key": key() },
    data: { expected_revision: 1, status: "resolved", message: "Me respondo sin ayuda de nadie." },
  });
  expect(await refusal(reply)).toEqual([403, "PERMISSION_DENIED"]);

  // Whoever only reads sees the reports of a case and why there is no form.
  const work = await newCase(request, unique("Compra de carpetas"));
  await person.goto(`/cases/${work}/evidencia`);
  await person.getByRole("link", { name: "Ver o reportar un problema con esta evidencia" }).first().click();
  await expect(person.locator("main")).toContainText("Tu rol permite leer los reportes de este caso, pero no hacer uno nuevo.");
  await expect(person.getByRole("button", { name: "Enviar el reporte" })).toHaveCount(0);
});

test("the search box finds the pages of help and one's own requests without a mouse", async ({ browser }) => {
  const person = await customer(browser, "Lectura");
  const summary = unique("Falta el logotipo en mis informes");
  const address = await ask(person, summary);
  await person.goto("/support");
  await person.keyboard.press("/");
  const found = person.getByRole("listbox", { name: "Sugerencias" }).locator("a");
  await person.keyboard.type("soporte");
  await expect(found.filter({ hasText: "Pedir ayuda" })).toBeVisible();
  await person.keyboard.press("ControlOrMeta+a");
  await person.keyboard.type(summary);
  await expect(found.filter({ hasText: summary })).toContainText("espera respuesta");
  for (let step = 0; step < (await found.count()); step += 1) {
    await person.keyboard.press("ArrowDown");
    if ((await found.nth(step).textContent())?.includes(summary)) break;
  }
  await person.keyboard.press("Enter");
  await expect(person).toHaveURL(address);
});

test("somebody who cannot get in reads how to ask for help", async ({ browser }) => {
  const page = await visitor(browser);
  test.skip(!page, "this server lets everybody in");
  expect((await page!.goto("/support"))?.status()).toBe(200);
  await expect(section(page!, "Si no puedes entrar")).toContainText("Escribe al correo");
  await expect(page!.locator("main").getByRole("link", { name: "Entrar" })).toHaveAttribute("href", "/entrar?volver=/support");
  await look(page!);
});

test("an integration that repeats a request for help gets the same one", async ({ request }) => {
  const case_id = await newCase(request, unique("Compra que hace otro programa"));
  const once = key();
  const send = (data: object, headers: Record<string, string> = { "Idempotency-Key": once }) =>
    request.post("/v1/support/requests", { headers, data });
  const body = {
    category: "data_question",
    summary: "El valor no coincide con el contrato",
    description: "El contrato publicado dice otra cifra.",
    case_id,
  };
  const first = await send(body);
  expect(first.status(), await first.text()).toBe(201);
  expect(await (await send(body)).json()).toEqual(await first.json());
  expect(await refusal(await send({ ...body, summary: "Es otra pregunta" }))).toEqual([409, "SUPPORT_OPERATION_MISMATCH"]);
  expect(await refusal(await send(body, {}))).toEqual([400, "IDEMPOTENCY_KEY_REQUIRED"]);
  const { case_id: _, ...loose } = body;
  expect((await refusal(await send(loose, { "Idempotency-Key": key() })))[0]).toBe(422);
  expect(await refusal(await send({ ...body, case_id: "case-que-no-existe" }, { "Idempotency-Key": key() }))).toEqual([404, "CASE_NOT_FOUND"]);
});

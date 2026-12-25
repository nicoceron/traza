/** Workspaces of other organizations: opening one, paying for it, inviting people and what each one may do. */
import { expect, type Page } from "@playwright/test";
import { day } from "../support/clock.js";
import {
  accept, ask, confirm, email, enter, hosting, inside, invite, lapse, linkOf, mate, nothingWritten,
  openSpace, outside, paidSpace, pay, payments, secrets, test, traza,
} from "./access.hosting.js";
import { BEFORE } from "./access.payments.js";
import { button, createKey, heading, look, note, openPerson, person, role, takeAway, unique } from "./access.steps.js";

hosting();

/** Something small that is saved only while the workspace has a plan. */
async function rename(page: Page, name: string) {
  await page.goto("/team");
  await page.getByText("Cambiar el nombre").click();
  await page.getByLabel("Nombre del espacio").fill(name);
  await button(page, "Guardar el nombre").click();
}

test("alguien prueba Traza, la paga y cancela sin dejar de consultar", async ({ visitor, playwright }) => {
  const ana = await visitor();
  await ana.goto("/suscripcion");
  await expect(heading(ana, "Un precio por empresa")).toBeVisible();
  await expect(ana.getByText("US$ 99", { exact: true })).toBeVisible();
  await look(ana);
  await ana.getByRole("main").getByRole("link", { name: "Probar 14 días" }).click();
  await expect(heading(ana, "Prueba Traza 14 días")).toBeVisible();
  await look(ana);
  await button(ana, "Crear un espacio con Prueba").click();
  await expect(heading(ana, "Tu cuenta de prueba")).toBeVisible();
  await confirm(ana, email("ana"), "Ana Gómez");
  await expect(heading(ana, "Ponle nombre a tu espacio")).toBeVisible();
  await expect(ana.getByText("Empiezas con 14 días del plan Equipo. No pedimos tarjeta.")).toBeVisible();
  await expect(ana.getByLabel("Tu nombre")).toHaveValue("Ana Gómez");
  await look(ana);
  await ana.getByLabel("Nombre del espacio").fill("Papeles del Llano");
  await button(ana, "Crear el espacio").click();
  await expect(ana.getByText("Marca esta casilla para continuar.")).toBeVisible();
  await ana.getByRole("checkbox").check();
  await button(ana, "Crear el espacio").click();
  await expect(note(ana, "Tienes 14 días del plan Equipo para probar.")).toBeVisible();
  await inside(ana);

  // Everything works without a card.
  const luis = await visitor();
  await mate(ana, luis, "Luis Páez", "Análisis");
  const key = await createKey(ana, "Contabilidad", ["Crear casos"]);
  secrets.add(key);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("En prueba")).toBeVisible();
  await expect(ana.getByText("Prueban el plan Equipo hasta el")).toBeVisible();
  await look(ana);

  // The days end. Everything saved is still there and nothing else can be saved.
  traza.pass(15);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("Sin plan", { exact: true })).toBeVisible();
  await expect(ana.getByText("La prueba terminó el")).toBeVisible();
  await look(ana);
  await ana.goto("/team/invitar");
  await expect(note(ana, "Este espacio no tiene un plan activo.")).toBeVisible();
  await ana.getByLabel("Correo").fill("rosa@papeles.example");
  await button(ana, "Crear la invitación").click();
  await expect(ana.getByRole("alert")).toHaveText("Este espacio no tiene un plan activo. Elige uno para guardar cambios.");

  await pay(ana);
  await expect(ana.getByText("Equipo por US$ 99 al mes. Se renueva el")).toBeVisible();
  await look(ana);
  await ana.goto("/team");
  await expect(note(ana, "no tiene un plan activo")).toBeHidden();

  await ana.goto("/suscripcion");
  await button(ana, "Pagos y recibos").click();
  await button(ana, "Cancelar la suscripción").click();
  await expect(ana.getByText("Ya no se renueva y pueden guardar trabajo hasta el")).toBeVisible();
  await button(ana, "Renovar de nuevo").click();
  await expect(ana.getByText("Se renueva el")).toBeVisible();
  await button(ana, "Pagos y recibos").click();
  await button(ana, "Cancelar la suscripción").click();
  await expect(ana.getByText("Ya no se renueva")).toBeVisible();
  payments.pass(31);
  traza.pass(31);
  expect(await payments.tell()).toBe(200);
  await ana.reload();
  await expect(ana.getByText("El plan terminó el")).toBeVisible();

  // Reading goes on, saving does not, and taking access away never waits for a payment.
  const headers = { authorization: `Bearer ${key}`, "idempotency-key": unique() };
  const program = await playwright.request.newContext({ baseURL: traza.origin, extraHTTPHeaders: headers });
  expect((await program.get("/v1/me")).status()).toBe(200);
  const refused = await program.post("/v1/cases", { data: {} });
  expect([refused.status(), (await refused.json()).error.code]).toEqual([403, "SUBSCRIPTION_REQUIRED"]);
  await program.dispose();
  await ana.goto("/team");
  await ana.getByText("Cambiar el nombre").click();
  await ana.getByLabel("Nombre del espacio").fill("Otro nombre");
  await button(ana, "Guardar el nombre").click();
  await expect(ana.getByRole("alert")).toContainText("no tiene un plan activo");
  await openPerson(ana, "Luis Páez");
  await takeAway(ana, "Luis Páez");
  await expect(ana.getByText("Luis Páez ya no tiene acceso")).toBeVisible();
  await outside(luis);
});

test("un pago que falla deja siete días para arreglarlo", async ({ visitor }) => {
  const [ana, luis] = [await visitor(), await visitor()];
  await paidSpace(ana);
  await mate(ana, luis, "Luis Páez", "Análisis");
  payments.answers(false);
  expect(await payments.tell()).toBe(200);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("No se pudo consultar")).toBeVisible();
  // Whoever paid goes on working while the payment service is down.
  await rename(ana, "Papeles sin pausa");
  await expect(ana.getByText("Nombre del espacio guardado")).toBeVisible();

  payments.answers(true);
  payments.stop("past_due");
  expect(await payments.tell()).toBe(200);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("Pago pendiente")).toBeVisible();
  await expect(ana.getByText("El último pago de Equipo por US$ 99 al mes no pasó.")).toBeVisible();
  await expect(button(ana, "Pagar Equipo")).toBeHidden();
  await look(ana);
  // Every page says it to whoever pays, and to nobody else.
  await ana.goto("/team");
  await expect(note(ana, "El último pago no pasó.")).toBeVisible();
  await luis.goto("/team");
  await expect(heading(luis, "Equipo")).toBeVisible();
  await expect(note(luis, "El último pago no pasó.")).toBeHidden();
  await rename(ana, "Papeles con paciencia");
  await expect(ana.getByText("Nombre del espacio guardado")).toBeVisible();

  traza.pass(8);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("Hay un pago pendiente. Actualiza la tarjeta para volver a guardar trabajo.")).toBeVisible();
  await rename(ana, "Papeles sin pagar");
  await expect(ana.getByRole("alert")).toContainText("no tiene un plan activo");

  payments.resume();
  expect(await payments.tell()).toBe(200);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("Activa", { exact: true })).toBeVisible();
  await rename(ana, "Papeles al día");
  await expect(ana.getByText("Nombre del espacio guardado")).toBeVisible();
});

test("el plan se cambia desde la cuenta y se cobra lo que se dijo", async ({ visitor }) => {
  const ana = await visitor();
  await openSpace(ana);
  await pay(ana, "Persona");
  await expect(ana.getByText("Persona por US$ 29 al mes. Se renueva el")).toBeVisible();

  // A larger plan starts today, if the bank accepts the difference.
  const change = async (link: string, name: string) => {
    await ana.getByRole("link", { name: link }).click();
    await expect(heading(ana, `Pasar a ${name}`)).toBeVisible();
  };
  await change("Cambiar a Equipo", "Equipo");
  await expect(ana.getByText("El cambio es hoy. Se cobra a la misma tarjeta la diferencia")).toBeVisible();
  await look(ana);
  payments.pays(false);
  await button(ana, "Pasar a Equipo").click();
  await expect(ana.getByRole("alert")).toContainText("El pago no pasó y el plan sigue igual.");
  payments.pays(true);
  await button(ana, "Pasar a Equipo").click();
  await expect(note(ana, "Listo. Ya tienen el plan Equipo.")).toBeVisible();
  await expect(ana.getByText("Equipo por US$ 99 al mes. Se renueva el")).toBeVisible();

  // A year starts today too.
  await ana.getByRole("link", { name: "Por año" }).click();
  await expect(ana.getByText("US$ 990")).toBeVisible();
  await change("Pagar por año", "Equipo");
  await button(ana, "Pasar a Equipo").click();
  await expect(ana.getByText("Equipo por US$ 990 al año. Se renueva el")).toBeVisible();

  // A smaller one waits for what was already paid, and can be undone.
  await change("Cambiar a Persona", "Persona");
  await expect(ana.getByText("que ya está pago. Desde ese día pasan a Persona por US$ 29 al mes.")).toBeVisible();
  await button(ana, "Pasar a Persona").click();
  await expect(note(ana, "pasan al plan Persona.")).toBeVisible();
  await expect(ana.getByText("pasan a Persona por US$ 29 al mes.")).toBeVisible();
  await look(ana);
  await button(ana, "Seguir con Equipo").click();
  await expect(note(ana, "Listo. El plan sigue como estaba.")).toBeVisible();
  await expect(ana.getByText("pasan a Persona")).toBeHidden();
  await change("Cambiar a Persona", "Persona");
  await button(ana, "Pasar a Persona").click();
  // The page of the change says the same, so only the message tells that it was saved.
  await expect(note(ana, "pasan al plan Persona.")).toBeVisible();
  payments.pass(366);
  traza.pass(366);
  expect(await payments.tell()).toBe(200);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("Persona por US$ 29 al mes. Se renueva el")).toBeVisible();
});

test("quien ya pagaba antes de los planes conserva su precio y no tiene límites", async ({ visitor }) => {
  const ana = await visitor();
  const { workspace } = await openSpace(ana);
  expect(await payments.subscribe(traza.customer(workspace), BEFORE)).toBe(200);
  await expect(async () => {
    await ana.goto("/suscripcion");
    await expect(ana.getByText("Integración por US$ 99 al mes. Se renueva el")).toBeVisible({ timeout: 1_000 });
  }).toPass();
  await expect(ana.getByText("Es el precio de antes de los planes. Incluye todo y no tiene límites.")).toBeVisible();
  await expect(heading(ana, "Lo que incluye tu plan")).toBeHidden();
  await look(ana);
  await ana.getByRole("link", { name: "Cambiar a Equipo" }).click();
  await expect(ana.getByText("Pierden el precio de antes")).toBeVisible();
  await look(ana);
  await ana.getByRole("link", { name: "Dejarlo como está" }).click();
  await expect(ana.getByText("Integración por US$ 99 al mes.")).toBeVisible();
});

test("cada persona prueba una sola vez y nadie paga dos veces", async ({ visitor }) => {
  const [ana, eva] = [await visitor(), await visitor()];
  const { account } = await openSpace(ana);
  // Another workspace of the same person starts without days of trial.
  await enter(eva, account);
  await inside(eva);
  await eva.goto("/suscripcion");
  await expect(button(eva, "Probar Equipo 14 días")).toBeHidden();

  // Two payments of one workspace: the open one changes its plan, and a finished one stops both.
  await ana.goto("/suscripcion");
  await eva.goto("/suscripcion");
  await button(ana, "Pagar Persona").click();
  await expect(ana.getByText("Persona, US$ 29 al mes").first()).toBeVisible();
  await button(eva, "Pagar Equipo").click();
  await expect(eva.getByText("Equipo, US$ 99 al mes").first()).toBeVisible();
  expect(new URL(eva.url()).pathname).toBe(new URL(ana.url()).pathname);
  // On the page of the payment someone can still take another plan.
  await eva.getByLabel("Plan").selectOption({ label: "Integración, US$ 299 al mes" });
  await button(eva, "Pagar").click();
  await expect(heading(eva, "Confirmando el pago")).toBeVisible();
  await expect(button(eva, "Pagar Equipo")).toBeHidden();
  await ana.goto("/suscripcion");
  await button(ana, "Pagar Equipo").click();
  await expect(ana.getByRole("alert")).toContainText("Ya hay un pago en curso.");
  expect(await payments.approve()).toBe(200);
  await expect(eva.getByText("Integración por US$ 299 al mes. Se renueva el")).toBeVisible({ timeout: 20_000 });

  // A plan for fewer people than the workspace has would leave someone outside.
  const luis = await visitor();
  await mate(ana, luis, "Luis Páez", "Lectura");
  await ana.goto("/suscripcion/cambiar?plan=persona");
  await button(ana, "Pasar a Persona").click();
  await expect(ana.getByRole("alert")).toContainText("El plan Persona es para 1 persona y este espacio ya cuenta 2");
  // Paying is a matter of whoever opened the workspace.
  await luis.goto("/suscripcion");
  await expect(luis.getByText(`Los pagos los gestiona ${account}.`)).toBeVisible();
  await expect(luis.getByRole("link", { name: "Cambiar a Equipo" })).toBeHidden();
  expect((await luis.goto("/suscripcion/cambiar?plan=equipo"))?.status()).toBe(403);
});

test("quien opera el servicio enciende un plan que se pagó con factura", async ({ visitor }) => {
  const [host, ana] = [await operator(visitor), await visitor()];
  const { workspace, account } = await openSpace(ana);
  await lapse(ana);
  await host.goto("/ajustes");
  await host.getByRole("link", { name: "Clientes" }).click();
  await expect(host.getByRole("region", { name: "Clientes" })).toContainText(account);
  await look(host);
  await host.getByRole("link", { name: workspace }).click();
  await expect(host.getByText("Solo lee")).toBeVisible();
  await host.getByLabel("Plan").selectOption({ label: "Persona" });
  await host.getByLabel("Último día").fill("2020-01-01");
  await host.getByLabel("Número de la factura o motivo").fill("Factura 1042");
  await button(host, "Encender el plan").click();
  await expect(host.getByText("Elige una fecha desde hoy.")).toBeVisible();
  const last = day(90);
  await host.getByLabel("Último día").fill(last);
  await button(host, "Encender el plan").click();
  await expect(note(host, "Listo. El plan ya está encendido.")).toBeVisible();
  await expect(host.getByText("Con factura", { exact: true })).toBeVisible();
  await expect(host.getByText("Factura 1042")).toBeVisible();
  await look(host);

  await ana.goto("/suscripcion");
  await expect(ana.getByText("pagado con factura.")).toBeVisible();
  await expect(button(ana, "Pagar Equipo")).toBeHidden();
  await rename(ana, "Papeles con factura");
  await expect(ana.getByText("Nombre del espacio guardado")).toBeVisible();
  // The plan is for one person.
  await ana.goto("/team/invitar");
  await ana.getByLabel("Correo").fill(email("rosa"));
  await button(ana, "Crear la invitación").click();
  await expect(ana.getByText("El plan Persona es para 1 persona. Cambia de plan para sumar a alguien más.")).toBeVisible();

  await host.reload();
  await button(host, "Quitar el plan").click();
  await expect(note(host, "Listo. El plan se quitó.")).toBeVisible();
  await rename(ana, "Papeles sin factura");
  await expect(ana.getByRole("alert")).toContainText("no tiene un plan activo");
  // Nobody else sees who the customers are.
  expect((await ana.goto("/ajustes/clientes"))?.status()).toBe(403);
  await ana.goto("/ajustes");
  await expect(ana.getByRole("link", { name: "Clientes" })).toBeHidden();
});

test("un aviso de pago falso, viejo o repetido no cambia nada", async ({ visitor }) => {
  const ana = await visitor();
  await openSpace(ana);
  await lapse(ana);
  expect(await payments.tell({ password: Buffer.from("la clave de otro") })).toBe(403);
  expect(await payments.tell({ away: -600 })).toBe(403);
  expect(await payments.tell({ away: 600 })).toBe(403);
  expect(await payments.tell({ version: "2020-01" })).toBe(403);
  // Opening the address of someone who paid is not paying.
  await ana.goto("/suscripcion?retorno=1");
  await expect(heading(ana, "Confirmando el pago")).toBeVisible();
  await ana.goto("/suscripcion");
  await expect(ana.getByText("Sin plan", { exact: true })).toBeVisible();

  await pay(ana);
  const id = `aviso-${unique()}`;
  expect(await payments.tell({ id })).toBe(200);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("Activa", { exact: true })).toBeVisible();
  payments.stop();
  expect(await payments.tell({ id })).toBe(200);
  await ana.reload();
  await expect(ana.getByText("Activa", { exact: true })).toBeVisible();
  expect(await payments.tell()).toBe(200);
  await ana.reload();
  await expect(ana.getByText("Sin plan", { exact: true })).toBeVisible();
});

test("una invitación sirve una sola vez y solo para su correo", async ({ visitor }) => {
  const ana = await visitor();
  const { workspace } = await paidSpace(ana);
  const account = email("luis");
  const link = await invite(ana, account, "Revisión");
  await look(ana);
  expect((await ask(ana, "POST", "/v1/identity/invites", { email: account.toUpperCase() })).code).toBe("INVITATION_ALREADY_PENDING");
  await ana.goto("/team");
  await expect(person(ana, account)).toContainText("Revisión.");
  await look(ana);

  const eva = await visitor();
  await accept(eva, link, email("eva"));
  await expect(eva.getByText("La invitación es para otro correo.")).toBeVisible();
  await outside(eva);

  const luis = await visitor();
  await luis.goto(link);
  await expect(heading(luis, `Te invitaron a ${workspace}`)).toBeVisible();
  await expect(luis.getByText("Ana Gómez quiere que trabajes en este espacio de Traza.")).toBeVisible();
  await look(luis);
  await accept(luis, link, account.toUpperCase(), "Luis Páez");
  await inside(luis);
  await luis.goto("/team");
  await expect(person(luis, "Luis Páez")).toContainText("Revisa el trabajo de otras personas");
  await expect(luis.getByRole("link", { name: "Invitar a alguien" })).toBeHidden();
  expect((await luis.goto("/team/invitar"))?.status()).toBe(403);

  await eva.goto(link);
  await expect(eva.getByText("La invitación venció, ya se usó o la retiraron.")).toBeVisible();
  await eva.getByText("Tengo el enlace de una invitación").click();
  await eva.getByLabel("Enlace de tu invitación").fill("mi invitación");
  await button(eva, "Ver la invitación").click();
  await expect(eva.getByText("Eso no es un enlace de Traza.")).toBeVisible();
});

test("una invitación reemplazada, retirada o vencida no abre nada", async ({ visitor }) => {
  const ana = await visitor();
  await paidSpace(ana);
  const account = email("luis");
  const closed = async (page: Page, link: string) => {
    await page.goto(link);
    await expect(page.getByText("La invitación venció, ya se usó o la retiraron.")).toBeVisible();
  };
  const luis = await visitor();
  const first = await invite(ana, account, "Lectura");
  await ana.goto("/team");
  await person(ana, account).getByRole("button", { name: "Nuevo enlace" }).click();
  await ana.getByRole("dialog").getByRole("button", { name: "Crear un enlace nuevo" }).click();
  const second = await linkOf(ana);
  await closed(luis, first);

  // It is withdrawn while the person is with the provider.
  await luis.goto(second);
  await button(luis, "Aceptar con Prueba").click();
  await ana.goto("/team");
  await person(ana, account).getByRole("button", { name: "Retirar" }).click();
  await ana.getByRole("dialog").getByRole("button", { name: "Retirar la invitación" }).click();
  await expect(ana.getByText(`Retiraste la invitación de ${account}`)).toBeVisible();
  await confirm(luis, account);
  await expect(luis.getByText("La invitación venció, ya se usó o la retiraron.")).toBeVisible();
  await outside(luis);

  const third = await invite(ana, account, "Lectura");
  traza.expire("identity_invite");
  await closed(luis, third);
  await ana.goto("/team");
  await expect(heading(ana, "Invitaciones sin usar")).toBeHidden();
});

test("cambiar el rol o quitar el acceso cierra la sesión en ese momento", async ({ visitor }) => {
  const ana = await visitor();
  await paidSpace(ana);
  const luis = await visitor();
  const account = await mate(ana, luis, "Luis Páez", "Análisis");
  await openPerson(ana, "Luis Páez");
  await expect(ana.getByText(account)).toBeVisible();
  await role(ana, "Lectura").check();
  await button(ana, "Guardar el rol").click();
  await expect(ana.getByText("Luis Páez tiene ahora el rol Lectura")).toBeVisible();
  await outside(luis);
  await enter(luis, account);
  await inside(luis);
  await luis.goto("/team");
  await expect(person(luis, "Luis Páez")).toContainText("Lectura.");

  await openPerson(ana, "Luis Páez");
  await takeAway(ana, "Luis Páez");
  await expect(ana.getByText("Luis Páez ya no tiene acceso")).toBeVisible();
  await outside(luis);
  await enter(luis, account);
  await expect(heading(luis, "Ponle nombre a tu espacio")).toBeVisible();
  await outside(luis);

  await openPerson(ana, "Luis Páez");
  await expect(ana.getByText("Quedó sin acceso")).toBeVisible();
  await button(ana, "Devolver el acceso").click();
  await expect(ana.getByText("Luis Páez vuelve a tener acceso")).toBeVisible();
  await look(ana);
  await enter(luis, account);
  await inside(luis);
});

test("quien deja de administrar no guarda una invitación para volver", async ({ visitor }) => {
  const [ana, sol, eva] = [await visitor(), await visitor(), await visitor()];
  await paidSpace(ana);
  const account = await mate(ana, sol, "Sol Arias", "Administración");
  const other = email("luis");
  await invite(ana, other, "Lectura");
  const useless = async (link: string, sent: string) => {
    await ana.goto("/team");
    await expect(person(ana, other)).toBeVisible();
    await expect(person(ana, sent)).toBeHidden();
    await eva.goto(link);
    await expect(eva.getByText("La invitación venció, ya se usó o la retiraron.")).toBeVisible();
  };

  const [one, two] = [email("sol"), email("sol")];
  const first = await invite(sol, one, "Administración");
  await openPerson(ana, "Sol Arias");
  await expect(ana.getByText("Si deja de administrar, dejan de funcionar las claves y las invitaciones que creó.")).toBeVisible();
  await role(ana, "Análisis").check();
  await button(ana, "Guardar el rol").click();
  await expect(ana.getByText("Sol Arias tiene ahora el rol Análisis")).toBeVisible();
  await useless(first, one);

  await openPerson(ana, "Sol Arias");
  await role(ana, "Administración").check();
  await button(ana, "Guardar el rol").click();
  await expect(ana.getByText("Sol Arias tiene ahora el rol Administración")).toBeVisible();
  await enter(sol, account);
  await inside(sol);
  const second = await invite(sol, two, "Administración");
  await openPerson(ana, "Sol Arias");
  await takeAway(ana, "Sol Arias");
  await expect(ana.getByText("Sol Arias ya no tiene acceso")).toBeVisible();
  await useless(second, two);
});

/** Whoever runs the installation, inside its own workspace. */
async function operator(visitor: () => Promise<Page>): Promise<Page> {
  const page = await visitor();
  await page.goto(await traza.link());
  await page.getByRole("button", { name: /^Entrar como/ }).click();
  await inside(page);
  return page;
}

/** Asks for a workspace for another organization. */
async function prepare(page: Page, id: string, account: string) {
  await page.goto("/team");
  await page.getByRole("link", { name: "Preparar un espacio" }).click();
  await page.getByLabel("Identificador de la organización").fill(id);
  await page.getByLabel("Correo de quien la va a administrar").fill(account);
  await button(page, "Preparar el espacio").click();
}

test("quien opera la instalación prepara un espacio y no puede mirar dentro", async ({ visitor }) => {
  const [host, clara] = [await operator(visitor), await visitor()];
  const [id, account] = [`oficina-${unique()}`, email("clara")];
  await prepare(host, id, account);
  const lost = await linkOf(host);
  await look(host);

  // The link got lost before anyone used it.
  await prepare(host, id, account);
  await expect(host.getByRole("alert")).toContainText("Ya existe una organización con ese identificador.");
  await host.getByLabel("Ya le mandé una invitación y se perdió").check();
  await button(host, "Preparar el espacio").click();
  const link = await linkOf(host);
  await clara.goto(lost);
  await expect(clara.getByText("La invitación venció, ya se usó o la retiraron.")).toBeVisible();

  await accept(clara, link, account, "Clara Mejía");
  await inside(clara);
  await clara.goto("/suscripcion");
  await expect(clara.getByText("Acceso completo")).toBeVisible();
  await expect(clara.getByText("US$ 99")).toBeHidden();
  await look(clara);
  await openPerson(clara, "Clara Mejía");
  const page = await host.goto(new URL(clara.url()).pathname);
  expect(page?.status()).toBe(404);
  await host.goto("/team");
  await expect(host.getByText("Clara Mejía")).toBeHidden();
  // It is one of the workspaces of the service, and has no plan that somebody could change.
  await host.goto("/ajustes/clientes");
  const row = host.getByRole("region", { name: "Clientes" }).getByRole("row").filter({ hasText: account });
  await expect(row).toContainText("Sin cobro");
  await row.getByRole("link").click();
  await expect(heading(host, "Borrar el espacio")).toBeVisible();
  await expect(heading(host, "Encender un plan con factura")).toHaveCount(0);
  await look(host);
  // Once someone works there, the first invitation cannot be sent again.
  await prepare(host, id, account);
  await host.getByLabel("Ya le mandé una invitación y se perdió").check();
  await button(host, "Preparar el espacio").click();
  await expect(host.getByRole("alert")).toContainText("No hay una primera invitación pendiente para ese correo.");
});

test("siempre queda alguien que administre", async ({ visitor }) => {
  const [host, clara, sol, paula] = [await operator(visitor), await visitor(), await visitor(), await visitor()];
  const account = email("clara");
  await prepare(host, `oficina-${unique()}`, account);
  await accept(clara, await linkOf(host), account, "Clara Mejía");
  await inside(clara);
  await openPerson(clara, "Clara Mejía");
  await role(clara, "Lectura").check();
  await button(clara, "Guardar el rol").click();
  await expect(clara.getByRole("alert")).toContainText("Es la última persona que administra el espacio.");
  await takeAway(clara, "Clara Mejía");
  await expect(clara.getByRole("dialog").getByRole("alert")).toContainText("Es la última persona que administra el espacio.");

  await mate(clara, sol, "Sol Arias", "Administración");
  await openPerson(clara, "Clara Mejía");
  await role(clara, "Lectura").check();
  await button(clara, "Guardar el rol").click();
  await expect(heading(clara, "Entrar a Traza")).toBeVisible();
  await outside(clara);
  await openPerson(sol, "Clara Mejía");
  await expect(sol.getByText("Quedó con acceso y rol Lectura")).toBeVisible();

  // The workspace of the installation always has its owner, so anyone else can leave it.
  await mate(host, paula, "Paula Soto", "Administración");
  await openPerson(host, "Paula Soto");
  await takeAway(host, "Paula Soto");
  await expect(host.getByText("Paula Soto ya no tiene acceso")).toBeVisible();
  await outside(paula);
});

test("nadie se da más permisos ni le quita el control a quien paga", async ({ visitor }) => {
  const ana = await visitor();
  await paidSpace(ana);
  const [luis, sol] = [await visitor(), await visitor()];
  await mate(ana, luis, "Luis Páez", "Revisión");
  await mate(ana, sol, "Sol Arias", "Administración");
  await openPerson(sol, "Ana Gómez");
  await expect(sol.getByText("Paga la suscripción, así que conserva el rol de administración")).toBeVisible();
  await expect(button(sol, "Quitar el acceso")).toBeHidden();

  const { answer } = await ask(sol, "GET", "/v1/identity/members");
  const members = answer as { principal_id: string; email: string; version: number }[];
  const of = (name: string) => members.find((member) => member.email.startsWith(name))!;
  const change = (who: string, to: string, active = true) => ({
    role: to, active, expected_version: of(who).version,
  });
  const place = (who: string) => `/v1/identity/members/${of(who).principal_id}`;
  expect((await ask(sol, "POST", place("ana"), change("ana", "viewer"))).code).toBe("BILLING_OWNER_REQUIRED");
  expect((await ask(sol, "POST", place("ana"), change("ana", "workspace_admin", false))).code).toBe("BILLING_OWNER_REQUIRED");
  for (const [method, path, body] of [
    ["POST", place("luis"), change("luis", "workspace_admin")],
    ["GET", "/v1/identity/members", undefined],
    ["POST", "/v1/identity/invites", { email: "otra@papeles.example", role: "workspace_admin" }],
    ["GET", "/v1/service-accounts", undefined],
    ["POST", "/v1/service-accounts", { display_name: "Mi clave", scopes: ["case:read"], reason: "La necesito para algo" }],
  ] as const) {
    expect((await ask(luis, method, path, body)).status, path).toBe(403);
  }
  // Administering a space does not make anyone an operator of the installation.
  expect((await ask(sol, "POST", place("luis"), change("luis", "platform_admin"))).status).toBe(422);
  expect((await ask(sol, "POST", "/v1/identity/invites", { email: email("x"), role: "platform_admin" })).status).toBe(422);
  const order = { tenant_id: `otra-${unique()}`, administrator: { email: email("x"), role: "workspace_admin" } };
  expect((await ask(sol, "POST", "/v1/identity/organizations", order)).status).toBe(403);
});

test("nadie aparece con el nombre de otra persona", async ({ visitor }) => {
  const [ana, luis, eva] = [await visitor(), await visitor(), await visitor()];
  const { account } = await paidSpace(ana);
  await mate(ana, luis, "Luis Páez", "Análisis");
  await openPerson(luis, "Luis Páez");
  for (const name of ["ana  gomez", account]) {
    await luis.getByLabel("Cómo aparece en Traza").fill(name);
    await button(luis, "Guardar el nombre").click();
    await expect(luis.getByText("Ya hay alguien con ese nombre.")).toBeVisible();
    await luis.reload();
  }
  // Anyone can call their account whatever they like, so this one goes by its email.
  const other = await mate(ana, eva, "Ana Gómez", "Lectura");
  await eva.goto("/team");
  await expect(person(eva, other)).toContainText("Eres tú");
  await openPerson(eva, other);
  await eva.getByLabel("Cómo aparece en Traza").fill("Ana Gómez Ruiz");
  await button(eva, "Guardar el nombre").click();
  await expect(heading(eva, "Ana Gómez Ruiz")).toBeVisible();
});

test("cada espacio ve solo lo suyo", async ({ visitor, playwright }) => {
  const [ana, bea] = [await visitor(), await visitor()];
  await paidSpace(ana);
  await paidSpace(bea, "Bea Ríos");
  await invite(ana, email("luis"), "Lectura");
  const key = await createKey(ana, "Contabilidad", ["Leer los casos"]);
  secrets.add(key);
  const own = {
    member: (await ask(ana, "GET", "/v1/me")).answer.principal_id,
    space: (await ask(ana, "GET", "/v1/me")).answer.tenant_id,
    invite: (await ask(ana, "GET", "/v1/identity/invites")).answer[0].invite_id,
    key: (await ask(ana, "GET", "/v1/service-accounts")).answer[0].api_client_id,
  };
  expect((await bea.goto(`/team/personas/${own.member}`))?.status()).toBe(404);
  expect((await ask(bea, "GET", "/v1/identity/members")).answer).toHaveLength(1);
  expect((await ask(bea, "GET", "/v1/identity/invites")).answer).toEqual([]);
  expect((await ask(bea, "GET", "/v1/service-accounts")).answer).toEqual([]);
  expect((await ask(bea, "GET", `/v1/service-accounts/${own.key}`)).status).toBe(404);
  expect((await ask(bea, "POST", `/v1/service-accounts/${own.key}/revoke`, { reason: "Quiero dañarla" })).status).toBe(404);
  expect((await ask(bea, "POST", `/v1/identity/invites/${own.invite}/revoke`)).status).toBe(404);
  const change = { role: "viewer", active: false, expected_version: 1 };
  expect((await ask(bea, "POST", `/v1/identity/members/${own.member}`, change)).status).toBe(404);

  const extraHTTPHeaders = { authorization: `Bearer ${key}` };
  const program = await playwright.request.newContext({ baseURL: traza.origin, extraHTTPHeaders });
  expect((await (await program.get("/v1/me")).json()).tenant_id).toBe(own.space);
  await program.dispose();
});

test("quien trabaja en varios espacios elige y cambia", async ({ visitor }) => {
  const [ana, bea, luis] = [await visitor(), await visitor(), await visitor()];
  const { workspace: papers } = await paidSpace(ana);
  const { workspace: rivers } = await paidSpace(bea, "Bea Ríos");
  const strange = (await ask(bea, "GET", "/v1/me")).answer.tenant_id as string;
  const { account, workspace: home } = await openSpace(luis, "Luis Páez");
  await accept(luis, await invite(ana, account, "Lectura"), account);
  await inside(luis);
  await luis.goto("/team");
  await expect(person(luis, "Ana Gómez")).toBeVisible();
  await button(luis, `Pasar a ${home}`).click();
  await inside(luis);
  await luis.goto("/team");
  await expect(person(luis, "Ana Gómez")).toBeHidden();

  await luis.goto("/salir");
  await look(luis);
  await button(luis, "Cerrar sesión en este navegador").click();
  await expect(luis.getByText("Cerraste la sesión")).toBeVisible();
  await enter(luis, account);
  await expect(heading(luis, "¿A cuál espacio entras?")).toBeVisible();
  await expect(luis.getByText(rivers)).toBeHidden();
  await look(luis);
  // The page only offers what the server already allows.
  const place = luis.getByRole("listitem").filter({ hasText: papers });
  const field = place.locator("input[name=espacio]");
  const real = await field.inputValue();
  await field.evaluate((input: HTMLInputElement, other) => (input.value = other), strange);
  await place.getByRole("button", { name: `Entrar a ${papers}` }).click();
  await expect(luis.getByRole("alert")).toHaveText("Tu cuenta no tiene acceso a ese espacio.");
  await field.evaluate((input: HTMLInputElement, other) => (input.value = other), real);
  await place.getByRole("button", { name: `Entrar a ${papers}` }).click();
  await inside(luis);
});

test("ningún secreto queda escrito en el registro ni en la base de datos", nothingWritten);

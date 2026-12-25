/** Traza for other organizations: entering with an own account, inviting, paying, and what nobody may do. */
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { expect, test as base, type BrowserContext, type Page } from "@playwright/test";
import { CLIENT, paymentService, SELLER, signInService, type Lie } from "./access.providers.js";
import { installation, type Installation } from "./access.servers.js";
import { button, createKey, heading, look, note, openPerson, person, role, takeAway, unique } from "./access.steps.js";

let signIn: Awaited<ReturnType<typeof signInService>>;
let payments: Awaited<ReturnType<typeof paymentService>>;
let traza: Installation;
/** Everything that opens a door. None of it may end in a log or in the database. */
const secrets = new Set([CLIENT.secret, SELLER.token, SELLER.webhook, SELLER.webhook.slice(6)]);

let visits = 0;
const test = base.extend<{ visitor: () => Promise<Page> }>({
  /** Someone else, on another computer and with another browser. */
  visitor: async ({ browser }, use) => {
    const contexts: BrowserContext[] = [];
    await use(async () => {
      const extraHTTPHeaders = { "x-forwarded-for": `203.0.113.${++visits % 250}` };
      const context = await browser.newContext({ baseURL: traza.origin, extraHTTPHeaders });
      contexts.push(context);
      return context.newPage();
    });
    for (const context of contexts) {
      for (const { value } of await context.cookies(traza.origin)) if (value.length > 30) secrets.add(value);
      await context.close();
    }
  },
});

test.beforeAll(async () => {
  test.setTimeout(300_000);
  signIn = await signInService();
  payments = await paymentService(() => `${traza.origin}/v1/billing/webhook`);
  traza = await installation({
    TRAZA_OIDC_ISSUER: signIn.origin,
    TRAZA_OIDC_CLIENT_ID: CLIENT.id,
    TRAZA_OIDC_CLIENT_SECRET: CLIENT.secret,
    TRAZA_OIDC_NAME: "Prueba",
    TRAZA_POLAR_ENVIRONMENT: "sandbox",
    TRAZA_POLAR_URL: `${payments.origin}/v1/`,
    TRAZA_POLAR_ORGANIZATION: SELLER.organization,
    TRAZA_POLAR_PRODUCT: SELLER.product,
    TRAZA_POLAR_TOKEN: SELLER.token,
    TRAZA_POLAR_WEBHOOK: SELLER.webhook,
  });
});

test.afterAll(async () => {
  await traza?.stop();
  await Promise.all([signIn?.close(), payments?.close()]);
});

test.beforeEach(() => test.slow());
test.afterEach(() => {
  signIn.honest();
  signIn.answers(true);
  payments.answers(true);
});

const email = (name: string) => `${name}.${unique()}@papeles.example`;
const inside = (page: Page) => expect(page).toHaveURL(`${traza.origin}/`);
const session = async (page: Page) =>
  (await page.context().cookies(traza.origin)).find(({ name }) => name === "traza-session");

async function outside(page: Page) {
  await page.goto("/team");
  await expect(page).toHaveURL(`${traza.origin}/entrar?volver=%2Fteam`);
}

/** Answers the page of the provider. */
async function confirm(page: Page, account: string, name = "") {
  await page.getByLabel("Correo de la cuenta").fill(account);
  if (name) await page.getByLabel("Nombre de la cuenta").fill(name);
  await button(page, "Seguir").click();
}

async function enter(page: Page, account: string) {
  await page.goto("/entrar");
  await button(page, "Entrar con Prueba").click();
  await confirm(page, account);
}

/** Opens a workspace that has not paid and leaves its owner inside. */
async function openSpace(page: Page, name = "Ana Gómez") {
  const account = email("ana");
  const workspace = `Papeles ${unique()}`;
  await page.goto("/entrar");
  await button(page, "Crear un espacio").click();
  await confirm(page, account, name);
  await page.getByLabel("Nombre del espacio").fill(workspace);
  await page.getByRole("checkbox").check();
  await button(page, "Crear el espacio").click();
  await expect(heading(page, workspace)).toBeVisible();
  return { account, workspace };
}

async function pay(page: Page) {
  await page.goto("/suscripcion");
  await button(page, "Suscribir este espacio").click();
  await expect(heading(page, "Pagar Traza")).toBeVisible();
  await button(page, "Pagar").click();
  await expect(heading(page, "Confirmando el pago")).toBeVisible();
  expect(await payments.approve()).toBe(200);
  await expect(page.getByText("Activa", { exact: true })).toBeVisible({ timeout: 20_000 });
}

async function paidSpace(page: Page, name = "Ana Gómez") {
  const space = await openSpace(page, name);
  await pay(page);
  return space;
}

/** Reads the link of an invitation, which is on the page only this time. */
async function linkOf(page: Page): Promise<string> {
  await expect(heading(page, "Invitación creada")).toBeVisible();
  const link = await page.getByLabel("Enlace de la invitación").inputValue();
  secrets.add(new URL(link).searchParams.get("invitacion") ?? "");
  return link;
}

async function invite(page: Page, account: string, can: string): Promise<string> {
  await page.goto("/team/invitar");
  await page.getByLabel("Correo").fill(account);
  await role(page, can).check();
  await button(page, "Crear la invitación").click();
  return linkOf(page);
}

async function accept(page: Page, link: string, account: string, name = "") {
  await page.goto(link);
  await button(page, "Aceptar con Prueba").click();
  await confirm(page, account, name);
}

/** Someone invited to the workspace of `host`, already inside. */
async function mate(host: Page, guest: Page, name: string, can: string): Promise<string> {
  const account = email(name.split(" ")[0].toLowerCase());
  await accept(guest, await invite(host, account, can), account, name);
  await inside(guest);
  return account;
}

/** What a script of the page could ask, with the session of the person and its token. */
async function ask(page: Page, method: string, path: string, body?: unknown, signed = true) {
  return page.evaluate(
    async ([method, path, body, signed]) => {
      const headers: Record<string, string> = { "content-type": "application/json", "idempotency-key": crypto.randomUUID() };
      if (signed) headers["x-csrf-token"] = (await (await fetch("/v1/auth/session")).json()).csrf_token;
      const reply = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
      const answer = await reply.json();
      return { status: reply.status, code: answer.error?.code as string | undefined, answer };
    },
    [method, path, body, signed] as const,
  );
}

test("alguien abre un espacio, lo paga y cancela sin dejar de consultar", async ({ visitor, playwright }) => {
  const ana = await visitor();
  await ana.goto("/suscripcion");
  await expect(ana.getByText("US$ 99")).toBeVisible();
  await look(ana);
  await button(ana, "Crear un espacio").click();
  await expect(heading(ana, "Tu cuenta de prueba")).toBeVisible();
  await confirm(ana, email("ana"), "Ana Gómez");
  await expect(heading(ana, "Ponle nombre a tu espacio")).toBeVisible();
  await expect(ana.getByLabel("Tu nombre")).toHaveValue("Ana Gómez");
  await look(ana);
  await ana.getByLabel("Nombre del espacio").fill("Papeles del Llano");
  await button(ana, "Crear el espacio").click();
  await expect(ana.getByText("Marca esta casilla para continuar.")).toBeVisible();
  await ana.getByRole("checkbox").check();
  await button(ana, "Crear el espacio").click();
  await expect(heading(ana, "Papeles del Llano")).toBeVisible();
  await expect(ana.getByText("Sin suscripción")).toBeVisible();
  await look(ana);

  await ana.goto("/team/invitar");
  await expect(note(ana, "Este espacio no tiene una suscripción activa.")).toBeVisible();
  await ana.getByLabel("Correo").fill("luis@papeles.example");
  await button(ana, "Crear la invitación").click();
  await expect(ana.getByRole("alert")).toHaveText("Este espacio necesita una suscripción activa para guardar cambios.");

  await pay(ana);
  await look(ana);
  const luis = await visitor();
  await mate(ana, luis, "Luis Páez", "Análisis");
  const key = await createKey(ana, "Contabilidad", ["Crear casos"]);
  secrets.add(key);
  await expect(note(ana, "no tiene una suscripción activa")).toBeHidden();

  await ana.goto("/suscripcion");
  await button(ana, "Pagos, recibos y cancelación").click();
  await button(ana, "Cancelar la suscripción").click();
  await expect(ana.getByText("Ya no se renueva.")).toBeVisible();
  payments.stop();
  expect(await payments.tell()).toBe(200);
  await ana.reload();
  await expect(ana.getByText("Sin suscripción")).toBeVisible();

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
  await expect(ana.getByRole("alert")).toContainText("necesita una suscripción activa");
  await openPerson(ana, "Luis Páez");
  await takeAway(ana, "Luis Páez");
  await expect(ana.getByText("Luis Páez ya no tiene acceso")).toBeVisible();
  await outside(luis);
});

test("un pago que falla o un servicio de pagos caído no se confunden", async ({ visitor }) => {
  const ana = await visitor();
  await paidSpace(ana);
  payments.answers(false);
  expect(await payments.tell()).toBe(200);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("No se pudo consultar")).toBeVisible();
  // Whoever had just paid goes on working.
  await ana.goto("/team");
  await ana.getByText("Cambiar el nombre").click();
  await ana.getByLabel("Nombre del espacio").fill("Papeles sin pausa");
  await button(ana, "Guardar el nombre").click();
  await expect(ana.getByText("Nombre del espacio guardado")).toBeVisible();

  payments.answers(true);
  payments.stop("past_due");
  expect(await payments.tell()).toBe(200);
  await ana.goto("/suscripcion");
  await expect(ana.getByText("Pago pendiente")).toBeVisible();
  await expect(button(ana, "Suscribir este espacio")).toBeHidden();
  payments.resume();
  expect(await payments.tell()).toBe(200);
  await ana.reload();
  await expect(ana.getByText("Activa", { exact: true })).toBeVisible();
});

test("un aviso de pago falso, viejo o repetido no cambia nada", async ({ visitor }) => {
  const ana = await visitor();
  await openSpace(ana);
  expect(await payments.tell({ password: Buffer.from("la clave de otro") })).toBe(403);
  expect(await payments.tell({ away: -600 })).toBe(403);
  expect(await payments.tell({ away: 600 })).toBe(403);
  expect(await payments.tell({ version: "2020-01" })).toBe(403);
  // Opening the address of someone who paid is not paying.
  await ana.goto("/suscripcion?retorno=1");
  await expect(heading(ana, "Confirmando el pago")).toBeVisible();
  await ana.goto("/suscripcion");
  await expect(ana.getByText("Sin suscripción")).toBeVisible();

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
  await expect(ana.getByText("Sin suscripción")).toBeVisible();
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

test("siempre queda alguien que administre", async ({ visitor }) => {
  const operator = await visitor();
  await operator.goto(await traza.link());
  await operator.getByRole("button", { name: /^Entrar como/ }).click();
  await inside(operator);
  await operator.goto("/team");
  await operator.getByRole("link", { name: "Preparar un espacio" }).click();
  const id = `oficina-${unique()}`;
  const account = email("clara");
  await operator.getByLabel("Identificador de la organización").fill(id);
  await operator.getByLabel("Correo de quien la va a administrar").fill(account);
  await button(operator, "Preparar el espacio").click();
  const link = await linkOf(operator);

  const clara = await visitor();
  await accept(clara, link, account, "Clara Mejía");
  await inside(clara);
  await clara.goto("/suscripcion");
  await expect(clara.getByText("Acceso completo")).toBeVisible();
  await expect(clara.getByText("US$ 99")).toBeHidden();
  await look(clara);
  await openPerson(clara, "Clara Mejía");
  await role(clara, "Lectura").check();
  await button(clara, "Guardar el rol").click();
  await expect(clara.getByRole("alert")).toContainText("Es la última persona que administra el espacio.");
  await takeAway(clara, "Clara Mejía");
  await expect(clara.getByRole("dialog").getByRole("alert")).toContainText("Es la última persona que administra el espacio.");

  const sol = await visitor();
  await mate(clara, sol, "Sol Arias", "Administración");
  await openPerson(clara, "Clara Mejía");
  await role(clara, "Lectura").check();
  await button(clara, "Guardar el rol").click();
  await outside(clara);
  await openPerson(sol, "Clara Mejía");
  await expect(sol.getByText("Quedó con acceso y rol Lectura")).toBeVisible();

  // Who prepared the space cannot look into it.
  const page = await operator.goto(new URL(sol.url()).pathname);
  expect(page?.status()).toBe(404);
  await operator.goto("/team");
  await expect(operator.getByText("Clara Mejía")).toBeHidden();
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

const now = () => Math.floor(Date.now() / 1000);
const UNKNOWN = "No se pudo confirmar quién eres.";
const UNCONFIRMED = "Tu cuenta tiene un correo sin confirmar.";
const ANOTHER = "El intento de entrar venció o ya se usó.";
/** What a provider that lies, or someone in the middle, could answer. */
const LIES: [string, () => Lie, string][] = [
  ["answers another attempt", () => ({ claims: { nonce: "otro" } }), UNKNOWN],
  ["does not say which attempt it answers", () => ({ claims: { nonce: undefined } }), UNKNOWN],
  ["was written for another application", () => ({ claims: { aud: "otra" } }), UNKNOWN],
  ["was written for several applications", () => ({ claims: { aud: [CLIENT.id, "otra"], azp: CLIENT.id } }), UNKNOWN],
  ["was handed to another application", () => ({ claims: { azp: "otra" } }), UNKNOWN],
  ["was written by another provider", () => ({ claims: { iss: "https://cuentas.example" } }), UNKNOWN],
  ["expired", () => ({ claims: { iat: now() - 7200, exp: now() - 3600 } }), UNKNOWN],
  ["never expires", () => ({ claims: { exp: undefined } }), UNKNOWN],
  ["comes from the future", () => ({ claims: { iat: now() + 3600, exp: now() + 7200 } }), UNKNOWN],
  ["asks not to be signed", () => ({ header: { alg: "none" }, signer: "nobody" }), UNKNOWN],
  ["is not signed", () => ({ signer: "nobody" }), UNKNOWN],
  ["uses the public key as a password", () => ({ header: { alg: "HS256" }, signer: "public key as password" }), UNKNOWN],
  ["is signed with another key", () => ({ signer: "another key" }), UNKNOWN],
  ["changed after it was signed", () => ({ after: { email: "otra@papeles.example" } }), UNKNOWN],
  ["does not say who it is about", () => ({ claims: { sub: undefined } }), UNKNOWN],
  ["has an email that nobody confirmed", () => ({ claims: { email_verified: false } }), UNCONFIRMED],
  ["is vague about the email", () => ({ claims: { email_verified: "true" } }), UNCONFIRMED],
  ["has no email", () => ({ claims: { email: undefined } }), UNCONFIRMED],
  ["comes back from another provider", () => ({ back: ({ searchParams }) => searchParams.set("iss", "https://cuentas.example") }), UNKNOWN],
  ["hides which provider it comes from", () => ({ back: ({ searchParams }) => searchParams.delete("iss") }), UNKNOWN],
  ["brings another code", () => ({ back: ({ searchParams }) => searchParams.set("code", "otro") }), UNKNOWN],
  ["brings another state", () => ({ back: ({ searchParams }) => searchParams.set("state", "otro") }), ANOTHER],
  ["brings no state", () => ({ back: ({ searchParams }) => searchParams.delete("state") }), ANOTHER],
];

test("una respuesta falsa del proveedor no deja entrar", async ({ visitor }) => {
  const ana = await visitor();
  const { account } = await openSpace(ana);
  const eva = await visitor();
  for (const [what, lie, message] of LIES) {
    await test.step(what, async () => {
      signIn.lie(lie());
      await enter(eva, account);
      await expect(eva.getByText(message), what).toBeVisible();
      expect(await session(eva), what).toBeUndefined();
    });
  }
  await outside(eva);
  signIn.honest();
  await enter(eva, account);
  await inside(eva);
});

test("el regreso del proveedor no se presta ni se repite", async ({ visitor }) => {
  const [ana, eva] = [await visitor(), await visitor()];
  const { account } = await openSpace(ana);
  // Eva keeps the address that would sign her in and sends it to Ana, who would work as Eva.
  let kept = "";
  signIn.lie({
    back: (address) => {
      kept = address.href;
      address.href = `${traza.origin}/privacidad`;
    },
  });
  await enter(eva, account);
  await expect(eva).toHaveURL(`${traza.origin}/privacidad`);
  const other = await visitor();
  await other.goto(kept);
  await expect(other.getByText(ANOTHER)).toBeVisible();
  await outside(other);
  // In the browser that started it the address works, once.
  await eva.goto(kept);
  await inside(eva);
  await eva.context().clearCookies({ name: "traza-session" });
  await eva.goto(kept);
  await expect(eva.getByText(ANOTHER)).toBeVisible();
  await outside(eva);
});

test("quien se arrepiente o encuentra el proveedor caído puede volver a intentar", async ({ visitor }) => {
  const ana = await visitor();
  const { account } = await openSpace(ana);
  const again = await visitor();
  await again.goto("/entrar");
  await look(again);
  await button(again, "Entrar con Prueba").click();
  await button(again, "Cancelar").click();
  await expect(again.getByText("No terminaste de entrar.")).toBeVisible();

  // It stops answering right after someone confirmed who they are.
  signIn.lie({ back: () => signIn.answers(false) });
  await enter(again, account);
  await expect(again.getByText("El servicio que confirma quién eres no respondió.")).toBeVisible();
  signIn.honest();
  signIn.answers(true);

  // Someone leaves the page of the provider open for too long.
  await button(again, "Entrar con Prueba").click();
  await expect(heading(again, "Tu cuenta de prueba")).toBeVisible();
  traza.expire("identity_sign_in");
  await confirm(again, account);
  await expect(again.getByText(ANOTHER)).toBeVisible();

  // The provider changes its keys, and whoever comes next still gets in.
  signIn.changeKey();
  await expect(async () => {
    await enter(again, account);
    await expect(again).toHaveURL(`${traza.origin}/`, { timeout: 3_000 });
  }).toPass({ timeout: 60_000 });
});

test("después de entrar se abre la página pedida y nunca otro sitio", async ({ visitor }) => {
  const ana = await visitor();
  const { account } = await openSpace(ana);
  const elsewhere = [
    "https://malo.example", "//malo.example", "/\\malo.example", "\\\\malo.example", "/.//malo.example",
    "/x/..//malo.example", "/\t/malo.example", " //malo.example", "http:malo.example", "javascript:alert(1)",
    "data:text/html,malo", "/entrar", "/salir", "/v1/auth/callback?code=x",
  ];
  for (const address of elsewhere) {
    await ana.goto(`/entrar?${new URLSearchParams({ volver: address })}`);
    await expect(ana, address).toHaveURL(`${traza.origin}/`);
  }
  const signInAsking = async (page: Page, back: string) => {
    await page.goto(`/entrar?${new URLSearchParams({ volver: back })}`);
    await button(page, "Entrar con Prueba").click();
    await confirm(page, account);
  };
  const again = await visitor();
  await signInAsking(again, "//malo.example");
  await inside(again);
  const third = await visitor();
  await signInAsking(third, "/team?pagina=1");
  await expect(third).toHaveURL(`${traza.origin}/team?pagina=1`);
});

test("otra página no puede cambiar nada en nombre de quien está adentro", async ({ visitor }) => {
  const ana = await visitor();
  const { workspace } = await paidSpace(ana);
  // Another program on the same computer counts as the same site, so the browser sends the session.
  const trap = createServer((_, response) => {
    const fields = `<input type="hidden" name="name" value="Robado"><button>Ver las fotos</button>`;
    const form = `<form method="post" action="${traza.origin}/team/espacio">${fields}</form>`;
    response.writeHead(200, { "content-type": "text/html" }).end(`<!doctype html><title>Fotos</title>${form}`);
  }).listen(0, "127.0.0.1");
  await new Promise((ready) => trap.once("listening", ready));
  const { port } = trap.address() as AddressInfo;
  for (const site of ["localhost", "127.0.0.1"]) {
    await ana.goto(`http://${site}:${port}/`);
    await button(ana, "Ver las fotos").click();
    await expect(ana.getByText("Esta acción solo se puede hacer desde Traza.")).toBeVisible();
  }
  trap.close();
  await ana.goto("/team");
  await expect(ana.getByText(workspace, { exact: true })).toBeVisible();

  // Programs that use the session of the browser prove that they can read its page.
  const body = { display_name: "Tablero", scopes: ["case:read"], reason: "Mostrar los casos en la pared" };
  expect((await ask(ana, "POST", "/v1/service-accounts", body, false)).code).toBe("SESSION_CSRF_INVALID");
  const made = await ask(ana, "POST", "/v1/service-accounts", body);
  expect(made.status).toBe(201);
  secrets.add(made.answer.bearer_token);
});

test("una sesión es nueva cada vez, vence y se puede cerrar en todas partes", async ({ visitor }) => {
  const first = await visitor();
  // Someone left a session of their own choosing in this browser before its owner signed in.
  const planted = "a".repeat(43);
  await first.context().addCookies([{ name: "traza-session", value: planted, url: traza.origin }]);
  const { account } = await openSpace(first);
  const opened = await session(first);
  expect(opened?.value).not.toBe(planted);
  expect([opened?.httpOnly, opened?.sameSite]).toEqual([true, "Lax"]);

  const others: Page[] = [];
  for (let count = 0; count < 5; count++) {
    const page = await visitor();
    await enter(page, account);
    await inside(page);
    others.push(page);
  }
  // Five at most. The oldest one closes.
  await outside(first);
  const [second, , , , last] = others;
  await second.goto("/team");
  await expect(heading(second, "Equipo")).toBeVisible();

  await last.goto("/salir");
  await button(last, "Cerrar todas mis sesiones").click();
  await expect(last.getByText("Cerraste todas tus sesiones")).toBeVisible();
  for (const page of others) await outside(page);

  await enter(first, account);
  await inside(first);
  const old = await session(first);
  traza.expire("identity_customer_session");
  await outside(first);
  await enter(first, account);
  await inside(first);
  expect((await session(first))?.value).not.toBe(old?.value);
});

test("ningún secreto queda escrito en el registro ni en la base de datos", async () => {
  const written = await traza.written();
  expect(written[0].length).toBeGreaterThan(1000);
  for (const secret of secrets) {
    expect(written.some((part) => part.includes(secret)), `a secret of ${secret.length} letters`).toBe(false);
  }
  expect(traza.log()).not.toMatch(/[?&](code|state|invitacion|enlace)=/);
});

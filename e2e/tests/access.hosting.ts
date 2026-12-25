/**
 * Traza behind a public address, with stand-ins for the services it depends on, and what people do
 * in it. Each spec calls `hosting()` and gets an installation of its own.
 */
import { expect, test as base, type BrowserContext, type Page } from "@playwright/test";
import { paymentService, SELLER, selling } from "./access.payments.js";
import { CLIENT, signInService } from "./access.providers.js";
import { installation, type Installation } from "./access.servers.js";
import { button, heading, note, role, unique } from "./access.steps.js";

export let signIn: Awaited<ReturnType<typeof signInService>>;
export let payments: Awaited<ReturnType<typeof paymentService>>;
export let traza: Installation;
/** Everything that opens a door. None of it may end in a log or in the database. */
export const secrets = new Set([CLIENT.secret, SELLER.token, SELLER.webhook, SELLER.webhook.slice(6)]);

let visits = 0;
export const test = base.extend<{ visitor: () => Promise<Page> }>({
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

/** Starts the installation of a spec, with what it adds to the usual one, and stops it at the end. */
export function hosting(more: { settings?: Record<string, string>; samples?: boolean } = {}) {
  test.beforeAll(async () => {
    test.setTimeout(300_000);
    signIn = await signInService();
    payments = await paymentService(() => `${traza.origin}/v1/billing/webhook`);
    traza = await installation({
      TRAZA_OIDC_ISSUER: signIn.origin,
      TRAZA_OIDC_CLIENT_ID: CLIENT.id,
      TRAZA_OIDC_CLIENT_SECRET: CLIENT.secret,
      TRAZA_OIDC_NAME: "Prueba",
      ...selling(payments.origin),
      ...more.settings,
    });
    if (more.samples) await traza.supply("ejemplo");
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
    payments.pays(true);
  });
}

export const email = (name: string) => `${name}.${unique()}@papeles.example`;
export const inside = (page: Page) => expect(page).toHaveURL(`${traza.origin}/`);
export const session = async (page: Page) =>
  (await page.context().cookies(traza.origin)).find(({ name }) => name === "traza-session");

export async function outside(page: Page) {
  await page.goto("/team");
  await expect(page).toHaveURL(`${traza.origin}/entrar?volver=%2Fteam`);
}

/** Answers the page of the provider. */
export async function confirm(page: Page, account: string, name = "") {
  await page.getByLabel("Correo de la cuenta").fill(account);
  if (name) await page.getByLabel("Nombre de la cuenta").fill(name);
  await button(page, "Seguir").click();
}

export async function enter(page: Page, account: string) {
  await page.goto("/entrar");
  await button(page, "Entrar con Prueba").click();
  await confirm(page, account);
}

/** Opens a workspace with its days of trial and leaves its owner inside. */
export async function openSpace(page: Page, name = "Ana Gómez") {
  const account = email("ana");
  const workspace = `Papeles ${unique()}`;
  await page.goto("/entrar");
  await button(page, "Crear un espacio").click();
  await confirm(page, account, name);
  await page.getByLabel("Nombre del espacio").fill(workspace);
  await page.getByRole("checkbox").check();
  await button(page, "Crear el espacio").click();
  await expect(note(page, "Tienes 14 días del plan Equipo para probar.")).toBeVisible();
  return { account, workspace };
}

/** Pays for a plan and waits until Traza knows. */
export async function pay(page: Page, plan = "Equipo", every = "Por mes") {
  await page.goto("/suscripcion");
  if (every !== "Por mes") await page.getByRole("link", { name: every }).click();
  await button(page, `Pagar ${plan}`).click();
  await expect(heading(page, "Pagar Traza")).toBeVisible();
  await button(page, "Pagar").click();
  await expect(heading(page, "Confirmando el pago")).toBeVisible();
  expect(await payments.approve()).toBe(200);
  await expect(page.getByText("Activa", { exact: true })).toBeVisible({ timeout: 20_000 });
}

/** The trial and what was paid ended long ago, and nobody paid again. */
export async function lapse(page: Page) {
  payments.stop();
  traza.pass(60);
  expect(await payments.tell()).toBe(200);
  await page.goto("/suscripcion");
  await expect(page.getByText("Sin plan", { exact: true })).toBeVisible();
}

export async function paidSpace(page: Page, name = "Ana Gómez") {
  const space = await openSpace(page, name);
  await pay(page);
  return space;
}

/** Reads the link of an invitation, which is on the page only this time. */
export async function linkOf(page: Page): Promise<string> {
  await expect(heading(page, "Invitación creada")).toBeVisible();
  const link = await page.getByLabel("Enlace de la invitación").inputValue();
  secrets.add(new URL(link).searchParams.get("invitacion") ?? "");
  return link;
}

export async function invite(page: Page, account: string, can: string): Promise<string> {
  await page.goto("/team/invitar");
  await page.getByLabel("Correo").fill(account);
  await role(page, can).check();
  await button(page, "Crear la invitación").click();
  return linkOf(page);
}

export async function accept(page: Page, link: string, account: string, name = "") {
  await page.goto(link);
  await button(page, "Aceptar con Prueba").click();
  await confirm(page, account, name);
}

/** Someone invited to the workspace of `host`, already inside. */
export async function mate(host: Page, guest: Page, name: string, can: string): Promise<string> {
  const account = email(name.split(" ")[0].toLowerCase());
  await accept(guest, await invite(host, account, can), account, name);
  await inside(guest);
  return account;
}

/** What a script of the page could ask, with the session of the person and its token. */
export async function ask(page: Page, method: string, path: string, body?: unknown, signed = true) {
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

/** Checks, once the journeys of a spec ended, that none of their secrets was written. */
export async function nothingWritten() {
  const written = await traza.written();
  expect(written[0].length).toBeGreaterThan(1000);
  for (const secret of secrets) {
    expect(written.some((part) => part.includes(secret)), `a secret of ${secret.length} letters`).toBe(false);
  }
  expect(traza.log()).not.toMatch(/[?&](code|state|invitacion|enlace)=/);
}

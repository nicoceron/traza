/** Entering with an own account, and everything that someone could try to enter as another person. */
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { expect, type Page } from "@playwright/test";
import { now as moment } from "../support/clock.js";
import { CLIENT, type Lie } from "./access.providers.js";
import {
  ask, confirm, email, enter, hosting, inside, nothingWritten, openSpace, outside, paidSpace,
  secrets, session, signIn, test, traza,
} from "./access.hosting.js";
import { button, heading, look } from "./access.steps.js";

hosting();

const now = () => Math.floor(moment().getTime() / 1000);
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

test("ningún secreto queda escrito en el registro ni en la base de datos", nothingWritten);

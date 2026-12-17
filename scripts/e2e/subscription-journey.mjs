// Full browser journey against local Traza, Dex (HTTPS) and Polar sandbox.
// Three fresh, isolated local accounts. The only submitted card is Polar's test number.
import { chromium } from "playwright";
import assert from "node:assert/strict";
import { readFile, stat } from "node:fs/promises";
const path = process.env.TRAZA_QA_LOGINS;
assert(path && process.env.TRAZA_QA_CERT_SPKI);
assert.equal((await stat(path)).mode & 0o077, 0);
const { password, emails } = JSON.parse(await readFile(path, "utf8"));
assert.equal(new Set(emails).size, 3);
const base = "https://localhost:9443";
const btn = (p, name) => p.getByRole("button", { name }).first();
async function login(p, i, invite) {
  await p.goto(invite || base + "/suscripcion", { waitUntil: "networkidle" });
  if (!invite) {
    await p.getByText("Pruebas de Polar", { exact: false }).waitFor();
    await p.getByRole("checkbox").first().check();
    await btn(p, /Crear mi espacio/).click();
  } else await btn(p, /Continuar con mi cuenta/).click();
  await p.waitForURL("https://localhost:9444/**");
  await p.locator("input[name=login]").fill(emails[i]);
  await p.locator("input[name=password]").fill(password);
  await p.locator("button[type=submit]").first().click();
  await p.waitForURL(base + "/**");
  await p.waitForLoadState("networkidle");
}
const browser = await chromium.launch({
  channel: "chrome",
  args: [
    "--ignore-certificate-errors-spki-list=" + process.env.TRAZA_QA_CERT_SPKI,
  ],
});
const [p, b, c] = await Promise.all([0, 1, 2].map(() => browser.newPage()));
async function sandboxPortal() {
  await p.goto(base + "/suscripcion", { waitUntil: "networkidle" });
  await btn(p, /Pagos, facturas/).click();
  await p.waitForURL("https://sandbox.polar.sh/**");
  await p
    .getByText("Manage subscription", { exact: true })
    .filter({ visible: true })
    .first()
    .waitFor();
}
const secondOwner = process.argv.includes("--prepare-second");
const restore = process.argv.includes("--restore");
const paired = process.argv.includes("--paired");
const title = "Prueba de separación Traza";
async function verifyLibraries(member, other) {
  await Promise.all(
    [member, other].map((t) => t.goto(base + "/cases", { waitUntil: "networkidle" })),
  );
  const link = member.locator(".library-table").getByRole("link", { name: title });
  await link.waitFor();
  await other.getByText("Tu espacio aún no tiene casos", { exact: true }).waitFor();
  assert(!(await other.locator("body").innerText()).includes(title));
  await link.click();
  await member.getByRole("heading", { name: title }).first().waitFor();
  await other.goto(member.url(), { waitUntil: "networkidle" });
  await other.getByText("Caso no disponible", { exact: true }).waitFor();
  assert(!(await other.locator("body").innerText()).includes(title));
  console.log("Verified library and private case link separation");
}
let paid = false;
async function journey() {
  if (process.argv.includes("--after-refund")) {
    await login(p, 0);
    await p.getByText(/Espacio de solo lectura/).first().waitFor();
    await login(b, 1);
    await b.getByText(/Renovación cancelada/).waitFor();
    await verifyLibraries(p, b);
    await p.goto(base + "/customers", { waitUntil: "networkidle" });
    assert(await p.getByLabel("Especificación PRIVADA").isDisabled());
    console.log("Verified revoked plan is read-only and saved evidence remains visible");
    return;
  }
  if (restore) {
    await login(p, 0);
    await login(b, 1);
    for (const owner of [p, b]) await owner.getByText(/Renovación cancelada/).waitFor();
    await verifyLibraries(p, b);
    await login(c, 2, base + "/cases");
    assert(c.url().includes("login=failed"));
    console.log("Restored both subscriptions, case and revoked membership");
    return;
  }
  await login(p, secondOwner ? 1 : 0);
  // Resume a sandbox run if the operator finished hosted checkout after an interruption.
  const subscribe = btn(p, /Suscribirme/);
  const active = p.getByText(/Suscripción activa/);
  await subscribe.or(active).first().waitFor();
  if (await subscribe.isVisible()) {
    await btn(p, /Suscribirme/).click();
    await p.waitForURL("https://sandbox.polar.sh/**");
    await p.locator("[name=customer_name]").waitFor();
    await p.waitForLoadState("load");
    await p.locator("input[name=customer_email]").waitFor();
    assert.equal(new URL(p.url()).host, "sandbox.polar.sh");
    assert((await p.locator("body").innerText()).includes("$99"));
    await p.locator("[name=customer_name]").fill("Traza Sandbox");
    await p.locator("select").first().selectOption("CO");
    await p.locator('iframe[src^="https://js.stripe.com/"]').first().waitFor();
    let card;
    // Stripe attaches its payment iframe after the wallet and link frames.
    for (let i = 0; i < 100 && !card; i++) {
      for (const f of p.frames()) {
        if (
          f.url().startsWith("https://js.stripe.com/") &&
          (await f.locator("input[name=number]").isVisible())
        ) {
          card = f;
          break;
        }
      }
      if (!card) await p.waitForTimeout(250);
    }
    assert(card, "Stripe sandbox payment form unavailable");
    await card.locator("input[name=number]").fill("4242424242424242");
    await card.locator("input[name=expiry]").fill("1234");
    await card.locator("input[name=cvc]").fill("123");
    assert.equal(new URL(p.url()).host, "sandbox.polar.sh");
    await card.locator("input[name=cvc]").blur();
    await p.waitForFunction(
      () =>
        !document
          .querySelector("input[name=customer_name]")
          ?.matches(":invalid"),
    );
    await btn(p, /Subscribe now/).click();
    await p.waitForURL(base + "/suscripcion?retorno=1", { timeout: 90000 })
      .catch(() => { throw new Error("Expected a clean return from Polar"); });
    console.log("Verified clean checkout return");
  }
  await p.getByText(/Suscripción activa/).waitFor({ timeout: 45000 });
  paid = true;
  if (secondOwner) {
    console.log("Second organization subscribed in sandbox");
    return;
  }
  await p.goto(base + "/team", { waitUntil: "networkidle" });
  await p.getByLabel("Correo de la persona invitada").fill(emails[2]);
  await p.locator("form.case-search select").first().selectOption("analyst");
  await btn(p, /Crear invitación/).click();
  const invite = await p.getByLabel("Enlace de invitación").inputValue();
  assert(invite.startsWith(base + "/cases#invite="));
  await login(b, 1, invite);
  assert(b.url().includes("login=failed"));
  console.log("Different account declined");
  await login(c, 2, invite);
  await c.getByText("Biblioteca de casos", { exact: true }).first().waitFor();
  await login(b, 1);
  await b
    .getByText(paired ? /Renovación cancelada/ : /Espacio de solo lectura/)
    .first()
    .waitFor();
  await p.goto(base + "/customers", { waitUntil: "networkidle" });
  for (const [label, value] of [
    ["Tipo de oferta", "goods"],
    ["Canal del comprador", "public_institutions"],
    ["Industria del comprador", "unknown"],
    ["Etapa de la fuente", "processes"],
    ["Año explícito", "2026"],
    ["Ubicación del comprador", "national"],
  ])
    await p.getByLabel(label).first().selectOption(value);
  await p.getByLabel("Frase pública").fill("computadores");
  await btn(p, /Consultar fuente pública/).click();
  await p.locator(".buyer-list input").first().check({ timeout: 58000 });
  await p
    .getByLabel("Título del caso privado")
    .fill("Prueba de separación Traza");
  await p.getByLabel("Especificación PRIVADA").fill("Equipos de oficina");
  await btn(p, /Guardar selección y verificar persistencia/).click();
  await btn(p, /Selección guardada y verificada/).waitFor();
  console.log("Paid case saved");
  await verifyLibraries(c, b);
  await p.goto(base + "/team", { waitUntil: "networkidle" });
  await p.locator("li select").first().selectOption("viewer");
  await btn(p, /Guardar rol/).click();
  await btn(p, /Guardar rol/).waitFor();
  await p
    .getByRole("status")
    .filter({ hasText: /Cargando miembros/ })
    .waitFor({ state: "hidden" });
  await p.waitForLoadState("networkidle");
  await c.reload({ waitUntil: "networkidle" });
  await btn(c, /Continuar con mi cuenta/).waitFor();
  console.log("Role change signed out member");
  await login(c, 2, base + "/cases");
  await c.locator(".library-table").getByText(title).first().waitFor();
  await btn(p, /Revocar acceso/).click();
  await btn(p, /Restaurar acceso/).waitFor();
  await c.reload({ waitUntil: "networkidle" });
  await btn(c, /Continuar con mi cuenta/).waitFor();
  await login(c, 2, base + "/cases");
  assert(c.url().includes("login=failed"));
  console.log("Revocation blocked re-entry");
}
try {
  await journey();
} finally {
  try {
    if (paid) {
      await sandboxPortal();
      assert(new URL(p.url()).host === "sandbox.polar.sh");
      await p
        .getByText("Manage subscription", { exact: true })
        .filter({ visible: true })
        .first()
        .click();
      await p
        .getByText("Cancel subscription", { exact: true })
        .filter({ visible: true })
        .first()
        .click();
      await p.getByText("Other", { exact: true }).last().click();
      if (await p.locator("textarea:visible").count())
        await p
          .locator("textarea:visible")
          .last()
          .fill("Sandbox checkout completed");
      await btn(p.getByRole("dialog").last(), /^Cancel subscription$/).click();
      await p.getByText("Canceling", { exact: true }).first().waitFor();
      console.log("Sandbox auto-renewal canceled");
      await p.goto(base + "/suscripcion", { waitUntil: "networkidle" });
      await p.getByText(/Renovación cancelada/).waitFor({ timeout: 75000 });
    }
  } finally {
    await browser.close();
  }
}

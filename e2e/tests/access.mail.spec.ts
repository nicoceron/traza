/** Entering, inviting and being told by email, with a mail service that keeps every letter. */
import { expect, type Page } from "@playwright/test";
import { link } from "../support/mail.js";
import {
  email, enter, follow, hosting, inside, linkOf, mail, mate, nothingWritten, openSpace, outside,
  paidSpace, payments, send, test, traza,
} from "./access.hosting.js";
import { button, heading, look, note, person } from "./access.steps.js";

hosting({ mail: true, settings: { TRAZA_PACE: "2" } });

const DOOR = "Tu enlace para entrar a Traza";

/** Asks for a link and opens the letter that brings it. */
async function comes(page: Page, account: string, count = 1) {
  await page.goto("/entrar");
  await page.getByLabel("Tu correo").fill(account);
  await button(page, "Mandarme un enlace").click();
  await expect(heading(page, "Revisa tu correo")).toBeVisible();
  await expect(page.getByText(`Te mandamos un enlace a ${account}.`)).toBeVisible();
  return follow(page, account, DOOR, "Entrar a Traza", count);
}

test("alguien prueba Traza solo con su correo y vuelve a entrar igual", async ({ visitor }) => {
  const ana = await visitor();
  const account = email("ana");
  await ana.goto("/planes");
  await ana.getByRole("main").getByRole("link", { name: "Probar 14 días" }).click();
  await expect(heading(ana, "Prueba Traza 14 días")).toBeVisible();
  await look(ana);
  await ana.getByLabel("Tu correo de trabajo").fill("ana@papeles");
  await button(ana, "Mandarme un enlace").click();
  await expect(ana.getByText("Escribe un correo")).toBeVisible();
  await ana.getByLabel("Tu correo de trabajo").fill(account.toUpperCase());
  await button(ana, "Mandarme un enlace").click();
  await expect(heading(ana, "Revisa tu correo")).toBeVisible();
  await look(ana);
  const first = await follow(ana, account, DOOR, "Entrar a Traza");
  await expect(ana.getByText(`Vas a entrar como ${account}.`)).toBeVisible();
  await look(ana);
  await button(ana, "Entrar").click();
  await expect(heading(ana, "Ponle nombre a tu espacio")).toBeVisible();
  await ana.getByLabel("Nombre del espacio").fill("Papeles del Llano");
  await ana.getByLabel("Tu nombre").fill("Ana Gómez");
  await ana.getByRole("checkbox").check();
  await button(ana, "Crear el espacio").click();
  await expect(note(ana, "Tienes 14 días del plan Equipo para probar.")).toBeVisible();

  // A link that was used opens nothing, on this computer or on another one.
  const eva = await visitor();
  await eva.goto(first);
  await expect(eva.getByText("El enlace venció o ya se usó.")).toBeVisible();
  await outside(eva);
  // The same mailbox opens the same workspace from another computer.
  await comes(eva, account, 2);
  await button(eva, "Entrar").click();
  await inside(eva);
  await eva.goto("/team");
  await expect(person(eva, "Ana Gómez")).toContainText("Eres tú");
});

test("un enlace vencido no abre y se puede pedir otro ahí mismo", async ({ visitor }) => {
  const ana = await visitor();
  const { account } = await openSpace(ana);
  const eva = await visitor();
  const old = await comes(eva, account);
  traza.expire("identity_mailed_link");
  await button(eva, "Entrar").click();
  await expect(eva.getByText("El enlace venció o ya se usó.")).toBeVisible();
  await eva.goto(old);
  await expect(eva.getByText("El enlace venció o ya se usó.")).toBeVisible();
  await eva.goto("/entrar?correo=cualquier-cosa");
  await expect(eva.getByText("Eso no es un enlace de Traza.")).toBeVisible();
  await comes(eva, account, 2);
  await button(eva, "Entrar").click();
  await inside(eva);
});

test("quien entró con su cuenta entra también con el correo, y la prueba se usa una vez", async ({ visitor }) => {
  const [ana, eva] = [await visitor(), await visitor()];
  const { account } = await openSpace(ana);
  await comes(eva, account);
  await button(eva, "Entrar").click();
  await inside(eva);
  await eva.goto("/team");
  await expect(person(eva, "Ana Gómez")).toContainText("Eres tú");
  // Another name of the same mailbox does not get more days.
  const luis = await visitor();
  const other = account.replace("@", "+otra@");
  await luis.goto("/entrar?crear=1");
  await luis.getByLabel("Tu correo de trabajo").fill(other);
  await button(luis, "Mandarme un enlace").click();
  await follow(luis, other, DOOR, "Entrar a Traza");
  await button(luis, "Entrar").click();
  await expect(luis.getByText("Ya usaste los días de prueba con esta cuenta.")).toBeVisible();
});

test("una invitación por correo se acepta con el nombre y nada más", async ({ visitor }) => {
  const ana = await visitor();
  const { workspace } = await paidSpace(ana);
  const account = email("luis");
  await send(ana, account, "Análisis");
  const first = await mail.read(account, `Ana Gómez te invitó a ${workspace} en Traza`);
  await ana.goto("/team");
  await expect(person(ana, account)).toContainText("El correo salió el");
  await look(ana);

  // Sending it again leaves only the last one.
  await person(ana, account).getByRole("button", { name: "Mandar otra vez" }).click();
  await expect(note(ana, `Le mandamos la invitación a ${account}`)).toBeVisible();
  const luis = await visitor();
  await follow(luis, account, "te invitó", "Aceptar la invitación", 2);
  const second = luis.url();
  await luis.goto(link(first, "Aceptar la invitación"));
  await expect(luis.getByText("La invitación venció, ya se usó o la retiraron.")).toBeVisible();
  await luis.goto(second);
  await expect(heading(luis, `Te invitaron a ${workspace}`)).toBeVisible();
  await look(luis);
  await luis.getByLabel("Tu nombre").fill("Luis Páez");
  await button(luis, "Aceptar y entrar").click();
  await inside(luis);
  await luis.goto("/team");
  await expect(person(luis, "Luis Páez")).toContainText("Eres tú");
  await expect(person(luis, "Luis Páez")).toContainText("Análisis.");
  await ana.goto("/team");
  await expect(heading(ana, "Invitaciones sin usar")).toBeHidden();
  await luis.goto(second);
  await expect(luis.getByText("La invitación venció, ya se usó o la retiraron.")).toBeVisible();
});

test("un enlace que se manda por otro lado pide confirmar el correo", async ({ visitor }) => {
  const ana = await visitor();
  await paidSpace(ana);
  const account = email("luis");
  await send(ana, account, "Lectura");
  await mail.read(account, "te invitó");
  await ana.goto("/team");
  await person(ana, account).getByRole("button", { name: "Nuevo enlace" }).click();
  await ana.getByRole("dialog").getByRole("button", { name: "Crear un enlace nuevo" }).click();
  const passed = await linkOf(ana);

  // Whoever finds the link cannot use it without the mailbox.
  const eva = await visitor();
  await eva.goto(passed);
  await expect(eva.getByLabel("Tu nombre")).toBeHidden();
  const token = new URL(passed).searchParams.get("invitacion");
  await eva.evaluate((token) => {
    const form = Object.assign(document.createElement("form"), { method: "post", action: "/entrar/aceptar" });
    for (const [name, value] of Object.entries({ invitacion: token!, name: "Eva" })) {
      form.append(Object.assign(document.createElement("input"), { name, value }));
    }
    document.body.append(form);
    form.submit();
  }, token);
  await expect(eva.getByText("Para usar esta invitación, confirma primero que el correo es tuyo.")).toBeVisible();
  await outside(eva);

  const luis = await visitor();
  await luis.goto(passed);
  await look(luis);
  await button(luis, "Mandarme el enlace").click();
  await expect(luis.getByText(`Te mandamos un enlace a ${account}.`)).toBeVisible();
  await follow(luis, account, DOOR, "Entrar a Traza");
  await luis.getByLabel("Tu nombre").fill("Luis Páez");
  await button(luis, "Entrar").click();
  await inside(luis);

  // An account of the provider that only says it has that address does not open what the mailbox did.
  const rosa = await visitor();
  await enter(rosa, account);
  await expect(heading(rosa, "Ponle nombre a tu espacio")).toBeVisible();
});

test("nadie llena el correo de otra persona", async ({ visitor }) => {
  const eva = await visitor();
  const victim = email("victima");
  await eva.goto("/entrar");
  await eva.getByLabel("Tu correo").fill(victim);
  await button(eva, "Mandarme un enlace").click();
  for (let count = 2; count <= 6; count++) {
    await button(eva, "Mandar otro enlace").click();
    await mail.read(victim, DOOR, count);
  }
  await button(eva, "Mandar otro enlace").click();
  await expect(eva.getByText("Ya pediste varios enlaces.")).toBeVisible();
  expect(mail.sent(victim)).toHaveLength(6);
  // Opening the letter without pressing the button, as some programs do, leaves the link alone.
  const address = link(mail.sent(victim)[5], "Entrar a Traza");
  expect((await eva.request.get(address)).status()).toBe(200);
  await eva.goto(address);
  await button(eva, "Entrar").click();
  await expect(heading(eva, "Ponle nombre a tu espacio")).toBeVisible();
});

test("la prueba y los pagos se avisan por correo a quien le toca", async ({ visitor }) => {
  const [ana, sol] = [await visitor(), await visitor()];
  const { account, workspace } = await openSpace(ana);
  const admin = await mate(ana, sol, "Sol Arias", "Administración");

  traza.pass(12);
  const soon = /^La prueba de Traza termina el/;
  for (const to of [account, admin]) {
    const letter = await mail.read(to, soon);
    expect(letter.text).toContain(`Hasta ese día ${workspace} tiene completo el plan Equipo.`);
    expect(letter.headers.get("list-unsubscribe-post")).toBe("List-Unsubscribe=One-Click");
  }
  // One tap in the mail program stops them, without coming in.
  const stop = /<(.+)>/.exec(mail.sent(admin, soon)[0].headers.get("list-unsubscribe")!)![1];
  const reply = await fetch(stop, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded", "x-forwarded-for": "203.0.113.251" },
    body: "List-Unsubscribe=One-Click",
  });
  expect(reply.status).toBe(200);
  await sol.goto("/ajustes/correos");
  await expect(sol.getByLabel(/^Lo que pasa con el plan/)).not.toBeChecked();
  traza.pass(3);
  await mail.read(account, "Terminó la prueba de Traza");
  expect(mail.sent(admin, "Terminó la prueba")).toHaveLength(0);

  // Whoever pays always knows about a payment that failed.
  await ana.goto("/ajustes/correos");
  await look(ana);
  await ana.getByLabel(/^Lo que pasa con el plan/).uncheck();
  await button(ana, "Guardar").click();
  await expect(note(ana, "Guardado")).toBeVisible();
  await expect(ana.getByLabel(/^Lo que pasa con el plan/)).not.toBeChecked();
  await payFor(ana);
  payments.stop("past_due");
  expect(await payments.tell()).toBe(200);
  const failed = await mail.read(account, "El pago de Traza no pasó");
  expect(failed.headers.has("list-unsubscribe")).toBe(false);
  traza.pass(6);
  await mail.read(account, `${workspace} queda en modo de lectura el`);
  expect(mail.sent(account, "El pago de Traza no pasó")).toHaveLength(1);
  expect(mail.sent(admin)).toHaveLength(2);
});

async function payFor(page: Page) {
  await page.goto("/suscripcion");
  await button(page, "Pagar Equipo").click();
  await button(page, "Pagar").click();
  expect(await payments.approve()).toBe(200);
  await expect(page.getByText("Activa", { exact: true })).toBeVisible({ timeout: 20_000 });
}

test("dejar de recibir correos desde el correo pide un toque y se puede volver", async ({ visitor }) => {
  const ana = await visitor();
  const { account, workspace } = await openSpace(ana);
  traza.pass(12);
  const letter = await mail.read(account, "La prueba de Traza termina el");
  const eva = await visitor();
  await eva.goto(link(letter, "Dejar de recibir estos correos"));
  await expect(eva.getByText(`Ya no te llegarán los avisos sobre el plan en ${workspace}.`)).toBeVisible();
  await look(eva);
  await ana.goto("/ajustes/correos");
  await expect(ana.getByLabel(/^Lo que pasa con el plan/)).toBeChecked();
  await button(eva, "Dejar de recibirlos").click();
  await expect(heading(eva, "No te escribimos más sobre esto")).toBeVisible();
  await ana.reload();
  await expect(ana.getByLabel(/^Lo que pasa con el plan/)).not.toBeChecked();
  await eva.goto("/correos/parar?de=otro&que=cuenta");
  await expect(heading(eva, "Ese enlace ya no sirve")).toBeVisible();
});

test("un correo que no sale se intenta otra vez y se ve en el equipo", async ({ visitor }) => {
  const ana = await visitor();
  await paidSpace(ana);
  const account = email("luis");
  try {
    mail.refusal = "451 4.7.1 Daily limit reached";
    await send(ana, account, "Lectura");
    await expect(async () => {
      await ana.goto("/team");
      await expect(person(ana, account)).toContainText("El correo no ha salido. El servicio de correo pidió esperar.", { timeout: 1_000 });
    }).toPass();
    const other = email("rosa");
    mail.refusal = "550 5.1.1 No such mailbox";
    await send(ana, other, "Lectura");
    await expect(async () => {
      await ana.goto("/team");
      await expect(person(ana, other)).toContainText("El correo no salió. El servicio de correo rechazó el mensaje o la dirección.", { timeout: 1_000 });
    }).toPass();
    await look(ana);
  } finally {
    mail.refusal = "";
  }
  expect(mail.sent(account)).toHaveLength(0);
});

test("ningún enlace de un correo queda escrito", nothingWritten);

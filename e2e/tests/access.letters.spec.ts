/** A mail service and nothing else: the server of a team, somebody alone on their computer and the terminal. */
import { expect, type Page } from "@playwright/test";
import { link, Mail } from "../support/mail.js";
import { folder, open, run } from "../support/program.js";
import { email, follow, hosting, inside, join, mail, mate, nothingWritten, outside, test, traza } from "./access.hosting.js";
import { button, heading, look, note, person, unique } from "./access.steps.js";

hosting({ mail: true, own: true });

const DOOR = "Tu enlace para entrar a Traza";
const SAMPLE = "Traza ya puede enviar correos";

/** Whoever runs the server, with the link that it prints. */
async function operator(page: Page) {
  await page.goto(await traza.link());
  await page.getByRole("button", { name: /^Entrar como/ }).click();
  await inside(page);
}

/** Asks for a link where nobody says who works. */
async function asks(page: Page, account: string) {
  await page.goto("/entrar");
  await page.getByLabel("Tu correo").fill(account);
  await button(page, "Mandarme un enlace").click();
  await expect(page.getByText(`Si ${account} tiene acceso a Traza, le llega un enlace en un momento.`)).toBeVisible();
}

test("en el servidor de un equipo entra quien fue invitado y nadie más", async ({ visitor }) => {
  const [host, luis, eva] = [await visitor(), await visitor(), await visitor()];
  await operator(host);
  const stranger = email("eva");
  await eva.goto("/entrar");
  await look(eva);
  await asks(eva, stranger);
  await look(eva);

  const account = await mate(host, luis, "Luis Páez", "Análisis");
  const phone = await visitor();
  await asks(phone, account);
  await follow(phone, account, DOOR, "Entrar a Traza");
  await button(phone, "Entrar").click();
  await inside(phone);
  await phone.goto("/team");
  await expect(person(phone, "Luis Páez")).toContainText("Eres tú");

  // Nobody opens a workspace of their own here, and who asked in vain is still outside.
  await eva.goto("/entrar?crear=1");
  await expect(heading(eva, "Entrar a Traza")).toBeVisible();
  await expect(eva.getByText("Crear un espacio")).toBeHidden();
  expect(mail.sent(stranger)).toHaveLength(0);
  await outside(eva);
});

test("quien opera el servidor prepara el espacio de otra organización y la invitación sale sola", async ({ visitor }) => {
  const [host, clara] = [await visitor(), await visitor()];
  await operator(host);
  const account = email("clara");
  await host.goto("/team/organizaciones");
  await host.getByLabel("Identificador de la organización").fill(`oficina-${unique()}`);
  await host.getByLabel("Correo de quien la va a administrar").fill(account);
  await button(host, "Preparar el espacio").click();
  await expect(note(host, `Le mandamos la invitación a ${account}`)).toBeVisible();
  await join(clara, account, "Clara Mejía");
  await clara.goto("/team");
  await expect(person(clara, "Clara Mejía")).toContainText("Administración");
  await host.goto("/team");
  await expect(host.getByText("Clara Mejía")).toBeHidden();
});

test("en el computador de una persona los avisos llegan al correo que confirma", async ({ browser }) => {
  const [place, own] = [await folder(), await Mail.open()];
  const alone = await open(place.path, ["--puerto", "0"], own.settings);
  const context = await browser.newContext({ baseURL: alone.origin });
  try {
    const page = await context.newPage();
    await page.goto("/ajustes");
    await page.getByRole("link", { name: "Correos" }).click();
    await expect(page.getByText("Di a qué correo te escribimos y qué quieres recibir.")).toBeVisible();
    await expect(page.getByLabel(/^Lo que cambia en lo que sigo/)).toBeHidden();
    const account = "ana@papeles.example";
    await page.getByLabel("Correo").fill(account);
    await button(page, "Confirmar este correo").click();
    await expect(note(page, `Te mandamos un correo a ${account}`)).toBeVisible();
    await look(page);

    const letter = await own.read(account, "Confirma que quieres recibir correos de Traza");
    const address = link(letter, "Confirmar este correo");
    await page.goto(address);
    await expect(page.getByText(`Los avisos de Traza van a llegar a ${account}.`)).toBeVisible();
    await button(page, "Confirmar este correo").click();
    await expect(heading(page, "Listo, ese correo es el tuyo")).toBeVisible();
    await page.goto(address);
    await expect(heading(page, "Ese enlace ya no sirve")).toBeVisible();

    await page.getByRole("link", { name: "Ir a mis correos" }).click();
    await expect(page.getByText(`Te escribimos a ${account}.`)).toBeVisible();
    await page.getByLabel("Desde qué hora").selectOption({ label: "6 de la tarde" });
    await page.getByLabel(/^Lo que revisamos en la semana/).uncheck();
    await button(page, "Guardar").click();
    await expect(note(page, "Guardado")).toBeVisible();
    await expect(page.getByLabel("Desde qué hora")).toHaveValue("18");
    await expect(page.getByLabel(/^Lo que revisamos en la semana/)).not.toBeChecked();
    await expect(page.getByLabel(/^Lo que cambia en lo que sigo/)).toBeChecked();
    await look(page);

    const trial = async (count: number) => {
      await button(page, "Mandarme uno de prueba").click();
      await expect(note(page, `Mandamos un correo de prueba a ${account}`)).toBeVisible();
      await expect.poll(() => own.sent(account, SAMPLE).length).toBe(count);
    };
    await trial(1);
    await page.reload();
    await expect(page.getByText(/^El último salió el/)).toBeVisible();
    own.refusal = "451 4.7.1 Daily limit reached";
    await trial(1);
    await expect(async () => {
      await page.reload();
      await expect(page.getByText(/no salió. El servicio de correo pidió esperar/)).toBeVisible({ timeout: 500 });
    }).toPass();
    await look(page);
  } finally {
    await context.close();
    await alone.stop();
    await Promise.all([own.close(), place.remove()]);
  }
});

test("sin servicio de correo la página dice cómo encenderlo", async ({ browser }) => {
  const place = await folder();
  const alone = await open(place.path, ["--puerto", "0"]);
  const context = await browser.newContext({ baseURL: alone.origin });
  try {
    const page = await context.newPage();
    await page.goto("/ajustes/correos");
    await expect(page.getByText("Esta instalación no envía correos.")).toBeVisible();
    await expect(heading(page, "Cómo encenderlos")).toBeVisible();
    await look(page);
  } finally {
    await context.close();
    await alone.stop();
    await place.remove();
  }
});

test("la terminal manda un correo de prueba y dice qué pasó", async () => {
  const [place, own] = [await folder(), await Mail.open()];
  const to = "ana@papeles.example";
  const send = (more: Record<string, string> = {}) => run(place.path, ["correo", to], { ...own.settings, ...more });
  try {
    expect(await send()).toMatchObject({ code: 0, out: `El correo salió para ${to} desde Traza <avisos@traza.example>. Mira que haya llegado.` });
    const letter = await own.read(to, SAMPLE);
    expect(letter.text).toContain("Este es un correo de prueba.");

    own.login = ["traza", "una-clave-larga"];
    const refused = { code: 1, err: "El servicio de correo no aceptó el usuario o la clave." };
    expect(await send()).toMatchObject(refused);
    expect(await send({ TRAZA_SMTP_USER: "traza", TRAZA_SMTP_PASSWORD: "otra-clave-larga" })).toMatchObject(refused);
    expect(await send({ TRAZA_SMTP_USER: "traza", TRAZA_SMTP_PASSWORD: "una-clave-larga" })).toMatchObject({ code: 0 });
    own.login = undefined;
    own.refusal = "550 5.1.1 No such mailbox";
    expect(await send()).toMatchObject({ code: 1, err: "El servicio de correo rechazó el mensaje o la dirección." });

    expect((await run(place.path, ["correo", to])).err).toContain("Esta terminal no tiene los datos del servicio de correo.");
    expect((await send({ TRAZA_MAIL_FROM: "" })).err).toContain("Falta TRAZA_MAIL_FROM");
    expect((await send({ TRAZA_ORIGIN: "http://traza.papeles.example" })).err).toContain("la dirección pública debe empezar por https");
    expect(own.sent(to)).toHaveLength(2);
  } finally {
    await own.close();
    await place.remove();
  }
});

test("ningún enlace de un correo queda escrito", nothingWritten);

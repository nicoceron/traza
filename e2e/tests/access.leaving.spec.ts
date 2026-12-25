/** Erasing a whole workspace: who can ask, what has to be solved first, and that only its receipt stays. */
import { expect, type Page } from "@playwright/test";
import { createHash } from "node:crypto";
import { join } from "node:path";
import { day } from "../support/clock.js";
import { link } from "../support/mail.js";
import { folder } from "../support/program.js";
import {
  ask, enter, follow, hosting, inside, lapse, mail, mate, nothingWritten, openSpace, outside, paidSpace, secrets, send,
  test, traza,
} from "./access.hosting.js";
import { button, createKey, heading, look, note, person, unique } from "./access.steps.js";
import { openCounterparty, press, section } from "./cases.js";
import { fill, saying } from "./leaving.js";
import { download } from "./reports.js";

hosting({ mail: true, samples: true, settings: { TRAZA_PACE: "1" } });

const PAGE = "/ajustes/espacio";
const MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic"];
/** The day some days from now, as the pages write it. */
const spoken = (days: number) => {
  const [year, month, date] = day(days).split("-").map(Number);
  return `${date} ${MONTHS[month - 1]} ${year}`;
};

async function dialog(page: Page) {
  await page.goto(PAGE);
  await button(page, "Borrar el espacio").click();
  return page.getByRole("dialog", { name: "Borrar el espacio" });
}

/** Asks to erase the workspace and returns the link of its receipt. */
async function leave(page: Page, workspace: string): Promise<string> {
  const asked = await dialog(page);
  await asked.getByLabel(`Escribe «${workspace}» para confirmar`).fill(workspace);
  await press(asked, "Pedir el borrado");
  await expect(note(page, `Listo. Todo se borra el ${spoken(7)}.`)).toBeVisible();
  return receiptOf(page);
}

async function receiptOf(page: Page): Promise<string> {
  const address = await page.getByLabel("Enlace del comprobante").inputValue();
  secrets.add(new URL(address).searchParams.get("enlace")!);
  return address;
}

/** Sends a form that the page does not show, as somebody curious would. */
const force = (page: Page, path: string, fields: Record<string, string> = {}) =>
  page.evaluate(
    async ([path, fields]) => {
      const reply = await fetch(path, { method: "POST", body: new URLSearchParams(fields), redirect: "manual" });
      return reply.status;
    },
    [path, fields] as const,
  );

/** Closes the workspace, which hides everything and erases nothing. */
async function close(page: Page, workspace: string) {
  await page.goto("/lifecycle/cerrar");
  await page.getByLabel(`Escribe «${workspace}» para confirmar`).fill(workspace);
  await page.getByLabel("Por qué lo cierras").fill("La empresa deja de usar Traza.");
  await button(page, "Cerrar el espacio").click();
  await expect(heading(page, "El espacio está cerrado")).toBeVisible();
}

const tenant = async (page: Page) => (await ask(page, "GET", "/v1/me")).answer.tenant_id as string;

test("todos se enteran del borrado, y quien administra puede detenerlo", async ({ visitor }) => {
  const [ana, eva, luis] = [await visitor(), await visitor(), await visitor()];
  const { account, workspace } = await openSpace(ana);
  const second = await mate(ana, eva, "Eva Torres", "Administración");
  const third = await mate(ana, luis, "Luis Páez", "Análisis");
  await luis.goto(PAGE);
  await expect(luis.getByText("Solo quien administra el espacio puede pedirlo.")).toBeVisible();
  await expect(button(luis, "Borrar el espacio")).toHaveCount(0);
  expect(await force(luis, `${PAGE}/borrar`, { name: workspace })).toBe(403);

  const asked = await dialog(ana);
  await look(ana);
  await asked.getByRole("textbox").fill("Otro espacio");
  await press(asked, "Pedir el borrado");
  await expect(ana.getByRole("alert")).toContainText("Escribe el nombre del espacio tal como aparece.");
  const receipt = await leave(ana, workspace);
  await expect(ana.getByText(`Se borra el ${spoken(7)}.`, { exact: true })).toBeVisible();
  await expect(ana.getByText("Ana Gómez lo pidió el")).toBeVisible();
  await look(ana);

  // Everybody reads it on every page and by email, and only some can stop it.
  const title = `${workspace} se borra de Traza el ${spoken(7)}`;
  const letters = await Promise.all([account, second, third].map((to) => mail.read(to, title)));
  for (const letter of letters) {
    expect(letter.text).toContain(`Ana Gómez pidió borrar todo lo que guarda ${workspace}. Hasta ese día todo funciona igual.`);
  }
  expect(link(letters[0], "Ver cómo va")).toBe(receipt);
  expect(link(letters[1], "Ver el borrado")).toBe(`${traza.origin}${PAGE}`);
  expect(link(letters[2], "Abrir Traza")).toBe(`${traza.origin}/`);
  await luis.goto("/customers");
  await expect(note(luis, `Este espacio se borra el ${spoken(7)}.`)).toBeVisible();
  await luis.getByRole("link", { name: "Saber más" }).click();
  await expect(luis.getByText("Si necesitas algo de lo que está aquí, pídelo antes a quien administra el espacio.")).toBeVisible();
  await expect(luis.getByLabel("Enlace del comprobante")).toHaveCount(0);
  await look(luis);
  expect(await force(luis, `${PAGE}/detener`)).toBe(403);

  // Without an account, the link says how long there is left.
  const stranger = await visitor();
  await stranger.goto(receipt);
  await expect(heading(stranger, `${workspace} se borra el ${spoken(7)}`)).toBeVisible();
  await look(stranger);

  await eva.goto("/");
  await eva.getByRole("link", { name: "Detener el borrado" }).click();
  await button(eva, "Detener el borrado").click();
  await expect(note(eva, "Listo. El espacio ya no se borra.")).toBeVisible();
  await expect(eva.getByText("Este espacio se borra el")).toHaveCount(0);
  for (const to of [account, second, third]) {
    const letter = await mail.read(to, `${workspace} ya no se borra`);
    expect(letter.text).toContain("Eva Torres detuvo el borrado. Todo sigue como estaba.");
  }
  expect((await stranger.goto(receipt))?.status()).toBe(404);
  await expect(stranger.getByText("Este enlace no abre ningún comprobante.")).toBeVisible();
  await look(stranger);
});

test("la suscripción y las órdenes de conservar se resuelven primero", async ({ visitor }) => {
  const ana = await visitor();
  const { account, workspace } = await paidSpace(ana);
  const work = await openCounterparty(ana, `Caso con reclamo ${unique()}`);
  const hold = `/lifecycle/${work.split("/").pop()}`;
  await ana.goto(hold);
  await press(ana, "Ordenar que se conserve");
  const order = ana.getByRole("dialog");
  await order.getByLabel("Por qué no se puede borrar").fill("Hay una reclamación en curso.");
  await press(order, "Ordenar que se conserve");
  await expect(note(ana, "Quedó la orden de conservar el caso")).toBeVisible();

  await ana.goto(PAGE);
  await expect(ana.getByText("Antes hay que resolver esto")).toBeVisible();
  await expect(ana.getByText("Un caso tiene una orden de conservar.")).toBeVisible();
  await expect(button(ana, "Borrar el espacio")).toHaveCount(0);
  await look(ana);
  expect(await force(ana, `${PAGE}/borrar`, { name: workspace })).toBe(409);
  await ana.getByRole("link", { name: "Ver las órdenes" }).click();
  await ana.getByRole("link", { name: "Caso con reclamo" }).click();
  await press(section(ana, "Órdenes de conservar"), "Levantar");
  const lift = ana.getByRole("dialog");
  await lift.getByLabel("Por qué ya no hace falta").fill("La reclamación se cerró sin pago.");
  await press(lift, "Levantar la orden");
  await expect(note(ana, "Se levantó la orden")).toBeVisible();

  // Closing it would also leave nobody inside who could cancel the subscription.
  await ana.goto("/lifecycle/cerrar");
  await expect(ana.getByText("La suscripción todavía se renueva.")).toBeVisible();
  await expect(button(ana, "Cerrar el espacio")).toHaveCount(0);
  await look(ana);
  const reason = "La empresa deja de usar Traza.";
  expect(await force(ana, "/lifecycle/cerrar", { name: workspace, reason })).toBe(409);
  await ana.goto(PAGE);
  await expect(ana.getByText("Un caso tiene una orden de conservar.")).toHaveCount(0);
  await ana.getByRole("link", { name: "Ir a la suscripción" }).click();
  await button(ana, "Pagos y recibos").click();
  await button(ana, "Cancelar la suscripción").click();
  await expect(ana.getByText("Ya no se renueva")).toBeVisible();
  await ana.goto(PAGE);
  await expect(ana.getByText(`El plan está pagado hasta el ${spoken(30)}. Los días que quedan después del borrado se pierden.`)).toBeVisible();
  await leave(ana, workspace);

  // Somebody pays again before the day comes, so nothing is erased.
  await ana.goto("/suscripcion");
  await button(ana, "Renovar de nuevo").click();
  await expect(ana.getByText("Se renueva el")).toBeVisible();
  await traza.day(8);
  const letter = await mail.read(account, `${workspace} no se borró`);
  expect(letter.text).toContain("La suscripción todavía se renueva.");
  await enter(ana, account);
  await inside(ana);
  await ana.goto(work);
  await expect(ana.getByRole("heading", { name: /^Caso con reclamo/ })).toBeVisible();
  await expect(ana.getByText("Este espacio se borra el")).toHaveCount(0);
});

test("al llegar el día no queda nada del espacio, ni en sus copias, y el comprobante lo muestra", async ({ visitor }) => {
  const [ana, eva, dan, stranger] = [await visitor(), await visitor(), await visitor(), await visitor()];
  const { account: both, workspace: other } = await openSpace(dan, "Daniel Ruiz");
  const kept = await openCounterparty(dan, `Caso que sigue ${unique()}`);
  const { account, workspace } = await openSpace(ana, "Ana Gómez Vélez");
  const second = await mate(ana, eva, "Eva Torres", "Administración");
  await send(ana, both, "Análisis");
  await follow(dan, both, "te invitó", "Aceptar la invitación");
  await dan.getByLabel("Tu nombre").fill("Dan de Papeles");
  await button(dan, "Aceptar y entrar").click();
  await inside(dan);
  const mark = unique();
  await fill(ana, mark);
  secrets.add(await createKey(ana, `Contabilidad ${mark}`, ["Leer los casos"]));
  const words = [mark, workspace, account, second, "Ana Gómez Vélez", "Dan de Papeles", await tenant(ana)];
  const outsideCopies = async () => new Map([...(await traza.everything())].filter(([name]) => !name.startsWith("copias")));
  expect(new Set(saying(await outsideCopies(), words).map((one) => one.split(": ")[1])).size).toBe(words.length);

  const place = await folder();
  const old = join(place.path, "copia.zip");
  expect((await traza.command("copia", old)).code).toBe(0);
  const receipt = await leave(ana, workspace);
  await traza.day(16);

  const letter = await mail.read(account, `Borramos ${workspace} de Traza`);
  await mail.read(second, `Borramos ${workspace} de Traza`);
  expect(mail.sent(both, "Borramos")).toHaveLength(0);
  expect(link(letter, "Ver el comprobante")).toBe(receipt);
  await stranger.goto(receipt);
  await expect(heading(stranger, "Comprobante de borrado")).toBeVisible();
  const said = await stranger.locator("main").innerText();
  for (const line of [
    workspace,
    "Ana Gómez Vélez",
    "3 personas, 1 caso, 2 documentos, 1 informe, 1 investigación, 1 lista propia, 1 tema seguido y 1 clave",
    `Se borran el ${spoken(14)}`,
  ]) {
    expect(said).toContain(line);
  }
  await look(stranger);
  const { name, bytes } = await download(stranger, stranger.getByRole("link", { name: "Descargar como texto" }));
  expect(name).toMatch(/^comprobante-traza-\d{8}-[0-9A-F]{6}\.txt$/);
  const [text, digest] = bytes.toString().split("\nHuella SHA-256 de lo anterior: ");
  expect(createHash("sha256").update(text).digest("hex")).toBe(digest.trim());
  expect(said).toContain(digest.trim());

  // Nothing is left where Traza works. The copies of earlier days wait for their own day.
  await expect.poll(async () => saying(await outsideCopies(), words), { timeout: 30_000 }).toEqual([]);
  expect(saying(await traza.everything(), words)).not.toEqual([]);
  expect(words.filter((word) => traza.log().includes(word))).toEqual([]);

  // Who was only there has no way in, and does not try the service again for free.
  await outside(ana);
  await enter(ana, account);
  await expect(ana.getByText("Ya usaste los días de prueba con esta cuenta.")).toBeVisible();
  // Who was also somewhere else goes on there, with everything.
  await enter(dan, both);
  await inside(dan);
  await dan.goto("/team");
  await expect(person(dan, "Daniel Ruiz")).toContainText("Eres tú");
  await expect(dan.getByRole("banner")).toContainText(other);
  await dan.goto(kept);
  await expect(dan.getByRole("heading", { name: /^Caso que sigue/ })).toBeVisible();

  await traza.day(31);
  await expect.poll(async () => saying(await traza.everything(), words), { timeout: 30_000 }).toEqual([]);

  // Going back to a copy that had it erases it again, and its receipt still opens.
  const told = await traza.restore(old);
  expect(told.code, told.err).toBe(0);
  await expect.poll(() => traza.log()).toContain("a restored copy had a workspace that was already erased");
  await expect.poll(async () => saying(await traza.everything(), words), { timeout: 30_000 }).toEqual([]);
  await stranger.goto(receipt);
  await expect(heading(stranger, "Comprobante de borrado")).toBeVisible();
  await enter(dan, both);
  await inside(dan);
  await dan.goto(kept);
  await expect(dan.getByRole("heading", { name: /^Caso que sigue/ })).toBeVisible();
  await place.remove();
});

test("quien opera el servicio lo borra cuando se lo piden por escrito", async ({ visitor }) => {
  const [host, ana] = [await visitor(), await visitor()];
  await host.goto(await traza.link());
  await host.getByRole("button", { name: /^Entrar como/ }).click();
  await inside(host);
  await host.goto(PAGE);
  await expect(host.getByText("Este es el espacio de la propia instalación.")).toBeVisible();

  // A workspace without a plan can still be erased.
  const { account, workspace } = await openSpace(ana);
  await lapse(ana);
  await leave(ana, workspace);
  await button(ana, "Detener el borrado").click();
  await expect(note(ana, "Listo. El espacio ya no se borra.")).toBeVisible();

  // Somebody closed it, so nobody is left inside who could open it again or erase it.
  await close(ana, workspace);
  await expect(ana.getByText("Para volver a abrir el espacio, o para borrarlo, escribe a")).toBeVisible();
  await look(ana);
  await outside(ana);
  await host.goto("/ajustes/clientes");
  await expect(host.getByRole("region", { name: "Clientes" }).getByRole("row").filter({ hasText: workspace })).toContainText("Cerrado");
  await host.getByRole("link", { name: workspace }).click();
  await look(host);
  await button(host, "Abrir el espacio").click();
  await expect(note(host, "Listo. El espacio está abierto otra vez.")).toBeVisible();
  await expect(button(host, "Abrir el espacio")).toHaveCount(0);
  await enter(ana, account);
  await inside(ana);
  await close(ana, workspace);

  await host.getByLabel(`Escribe «${workspace}» para confirmar`).fill(workspace);
  await button(host, "Pedir el borrado").click();
  await expect(note(host, "Listo. Ya empezaron los días de aviso.")).toBeVisible();
  const client = host.url();
  const receipt = await receiptOf(host);
  await look(host);
  const letter = await mail.read(account, "se borra de Traza el", 2);
  expect(letter.text).toContain("Quien opera Traza pidió borrar todo lo que guarda");
  expect(letter.text).toContain("El espacio está cerrado y nadie puede entrar. Si no debe borrarse, escribe antes a");

  traza.due();
  await mail.read(account, `Borramos ${workspace} de Traza`);
  await ana.goto(receipt);
  await expect(ana.getByText("Quien opera Traza", { exact: true })).toBeVisible();
  const [number, digest] = [await ana.getByText(/^Número /).innerText(), await ana.locator("main code").innerText()];
  expect((await host.goto(client))?.status()).toBe(404);
  await host.goto("/ajustes/clientes");
  const row = host.getByRole("region", { name: "Espacios borrados" }).getByRole("row").filter({ hasText: number.replace("Número ", "") });
  await expect(row).toContainText(digest);
  await look(host);
  expect(traza.log()).not.toContain('"level":"ERROR"');
});

test("ningún secreto queda escrito en el registro ni en la base de datos", nothingWritten);

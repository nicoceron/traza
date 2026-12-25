/** What a plan lets people follow, and whose news reach whom. */
import { expect, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";
import { link } from "../support/mail.js";
import { Portal } from "../support/portal.js";
import { enter, hosting, lapse, mail, mate, openSpace, pay, test, traza } from "./access.hosting.js";
import { button, heading, look, note, openPerson, takeAway } from "./access.steps.js";

const portal = new Portal();
const settings: Record<string, string> = {
  TRAZA_PACE: "1",
  TRAZA_PLANS: fileURLToPath(new URL("access.plans.toml", import.meta.url)),
};
test.beforeAll(async () => {
  await portal.open();
  for (const table of await Portal.samples()) portal.publish(table);
  settings.TRAZA_REROUTE = portal.reroute;
});
hosting({ settings, mail: true });
test.beforeAll(() => traza.supply("vivo"));
test.afterAll(() => portal.close());

const BODY = "/customers/709000201";
const COMPANY = "/suppliers/999000101";
const CONTRACT = "/contratos/CO1.PCCNTR.99010009";

/** Follows what a page is about, waits until Traza looked at it and says which page tells about it. */
async function begin(page: Page, path: string): Promise<string> {
  await page.goto(path);
  await button(page, "Seguir").click();
  await expect(note(page, "Ya lo sigues. Te escribimos a")).toBeVisible();
  await page.getByRole("link", { name: "Siguiendo", exact: true }).click();
  await expect(page.getByText("Dejar de seguir").first()).toBeVisible();
  await expect(page.getByText("Traza lo está mirando por primera vez")).toBeHidden({ timeout: 30_000 });
  return new URL(page.url()).pathname;
}

async function refused(page: Page, path: string, why: string) {
  await page.goto(path);
  await button(page, "Seguir").click();
  await expect(page.getByRole("alert").first()).toHaveText(why);
}

/** Asks for the news as early as possible. */
async function early(...pages: Page[]) {
  for (const page of pages) {
    await page.goto("/ajustes/correos");
    await button(page, "Guardar").click();
    await expect(note(page, "Guardado")).toBeVisible();
  }
  traza.early();
}

/** The mayor's office signs a contract with the company, and the contract of others changes its value. */
function change(id: string, worth: string) {
  const [contract] = portal.rows("jbjy-vk9h", "documento_proveedor = '999000101'");
  portal.add("jbjy-vk9h", [
    { ...contract, id_contrato: `CO1.PCCNTR.${id}`, codigo_entidad: "709000201", fecha_de_firma: "2026-12-24T00:00:00.000", valor_del_contrato: worth, estado_contrato: "En ejecución" },
  ]);
}

const row = (page: Page, name: string) => page.getByRole("row").filter({ hasText: name });
const follower = (page: Page) => page.locator("dl > div").filter({ hasText: "Quién lo sigue" });

test("sin un plan se sigue una entidad, y lo demás espera sin perderse", async ({ visitor }) => {
  const ana = await visitor();
  const { account } = await openSpace(ana);
  await early(ana);
  const company = await begin(ana, COMPANY);
  await refused(ana, BODY, "El plan Equipo incluye 1 seguimiento y no queda espacio para otro. Deja alguno o cambia de plan.");

  await lapse(ana);
  await ana.goto("/work/siguiendo");
  await expect(row(ana, "Papeles del Llano")).toContainText("En pausa por el plan");
  await ana.goto(company);
  await expect(heading(ana, "Traza no lo está mirando")).toBeVisible();
  await expect(button(ana, "Mirar ahora")).toHaveCount(0);
  await look(ana);
  await refused(ana, CONTRACT, "Sin un plan puedes seguir una entidad pública. Para lo demás elige un plan.");
  await begin(ana, BODY);
  await refused(
    ana,
    "/customers/709000202",
    "Sin un plan puedes seguir una entidad pública, y ya sigues Alcaldía de Ejemplo. Déjala o elige un plan.",
  );

  change("99010094", "31000000");
  await traza.day(1);
  const letter = await mail.read(account, "Novedades");
  expect(letter.subject).toBe("Novedades de Alcaldía de Ejemplo");
  expect(letter.text).toContain("Firmó un contrato con Papeles del Llano SAS");

  // The company was never forgotten, so a plan is enough to know what happened since.
  await enter(ana, account);
  await pay(ana, "Integración");
  await ana.goto(company);
  await expect(heading(ana, "Traza no lo está mirando")).toHaveCount(0);
  await button(ana, "Mirar ahora").click();
  await expect(ana.getByRole("heading", { name: "Firmó un contrato con Alcaldía de Ejemplo" })).toBeVisible({ timeout: 30_000 });
});

test("cada persona recibe lo que ella sigue y nadie ve lo de otra organización", async ({ visitor }) => {
  const [ana, luis, rosa, eva] = [await visitor(), await visitor(), await visitor(), await visitor()];
  const { account } = await openSpace(ana);
  await pay(ana, "Integración");
  const analyst = await mate(ana, luis, "Luis Páez", "Análisis");
  const reader = await mate(ana, rosa, "Rosa Díaz", "Lectura");
  const rival = await openSpace(eva, "Eva Ruiz");
  await early(ana, luis, rosa, eva);

  const body = await begin(ana, BODY);
  await begin(ana, COMPANY);
  expect(await begin(luis, BODY)).toBe(body);
  await begin(rosa, BODY);
  await expect(follower(rosa)).toContainText("Tú y 2 más");
  const other = await begin(eva, BODY);
  expect(other).not.toBe(body);
  await expect(follower(eva)).toHaveText(/Tú$/);

  for (const path of [body, `${body}?pagina=2`]) expect((await eva.goto(path))?.status()).toBe(404);
  await expect(note(eva, "Eso ya no lo sigue nadie o no tienes acceso.")).toBeVisible();
  await eva.goto("/work/siguiendo?ver=equipo");
  await expect(eva.getByRole("row")).toHaveCount(2);

  // Luis changes his mind and Rosa leaves the company.
  const contract = await begin(luis, CONTRACT);
  await luis.goto(body);
  await button(luis, "Dejar de seguir").click();
  await expect(note(luis, "Dejaste de seguir «Alcaldía de Ejemplo».")).toBeVisible();
  await openPerson(ana, "Rosa Díaz");
  await takeAway(ana, "Rosa Díaz");
  await expect(note(ana, "Rosa Díaz ya no tiene acceso")).toBeVisible();
  await ana.goto(body);
  await expect(follower(ana)).toHaveText(/Tú$/);

  await ana.goto("/work/siguiendo");
  await expect(row(ana, "Contrato EJ-009-2026")).toHaveCount(0);
  await ana.getByRole("link", { name: "Lo de todo el equipo" }).click();
  await expect(row(ana, "Contrato EJ-009-2026")).toContainText("Luis Páez");
  await look(ana);
  await ana.goto(contract);
  await expect(button(ana, "Seguir")).toBeVisible();

  change("99010095", "32000000");
  portal.change("jbjy-vk9h", { valor_del_contrato: "50800000" }, "id_contrato = 'CO1.PCCNTR.99010009'");
  await traza.day(2);
  const [own, his, hers] = [await mail.read(account, "Novedades"), await mail.read(analyst, "Novedades"), await mail.read(rival.account, "Novedades")];
  expect(own.subject).toMatch(/^Novedades de .+ y 1 más$/);
  expect(own.text).not.toContain("Contrato EJ-009-2026");
  expect(his.subject).toBe("Novedades de Contrato EJ-009-2026");
  expect(his.text).not.toContain("Firmó un contrato");
  expect(hers.subject).toBe("Novedades de Alcaldía de Ejemplo");
  await eva.waitForTimeout(3_000);
  expect(mail.sent(reader, "Novedades")).toHaveLength(0);
  for (const one of [account, analyst, rival.account]) expect(mail.sent(one, "Novedades")).toHaveLength(1);

  // The button of a letter waits for whoever has to enter first.
  await eva.goto(link(hers, "Ver todas las novedades"));
  await expect(eva).toHaveURL(/\/entrar\?volver=/);
  await button(eva, "Entrar con Prueba").click();
  await eva.getByLabel("Correo de la cuenta").fill(rival.account);
  await button(eva, "Seguir").click();
  await expect(heading(eva, "Novedades")).toBeVisible();
  await expect(eva.getByRole("heading", { name: "Firmó un contrato con Papeles del Llano SAS" }).first()).toBeVisible();
  await expect(eva.getByRole("main")).not.toContainText("Contrato EJ-009-2026");
});

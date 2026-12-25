/**
 * What people follow, from one day to the next. This computer plays the portal and the mail
 * service, and Traza opens again on another day, as a computer that somebody turns on.
 */
import { DatabaseSync } from "node:sqlite";
import { join } from "node:path";
import { expect, test as base, type Page } from "@playwright/test";
import { link, Mail } from "../support/mail.js";
import { Portal } from "../support/portal.js";
import { folder, open, type Program } from "../support/program.js";
import { button, heading, look, note } from "./access.steps.js";

base.describe.configure({ mode: "parallel", timeout: 180_000 });

const ME = "ana@papeles.example";
const TODAY = Number(process.env.TRAZA_DAYS_BACK);
const [CONTRACTS, PROCESSES, PAYMENTS, CHANGES, PAUSES, FINES, SPENDING] = [
  "jbjy-vk9h", "p6dx-8zbt", "uymx-8p3j", "u8cx-r425", "u99c-7mfm", "it5q-hg94", "4f7r-epif",
];

interface Traza {
  readonly page: Page;
  portal: Portal;
  mail: Mail;
  /** Closes Traza and opens it again some days after the first one. */
  day(days: number): Promise<void>;
  /** Presses the button of a page and waits until Traza looked at what it is about. */
  follow(path: string, press?: string): Promise<void>;
}

const test = base.extend<{ traza: Traza }>({
  traza: async ({ browser }, use) => {
    const [place, portal, mail] = [await folder(), await new Portal().open(), await Mail.open()];
    for (const table of await Portal.samples()) portal.publish(table);
    let program: Program | undefined;
    let page!: Page;
    const traza: Traza = {
      get page() {
        return page;
      },
      portal,
      mail,
      async day(days) {
        await page?.context().close();
        await program?.stop();
        const back = String(TODAY - days);
        const settings = { TRAZA_REROUTE: portal.reroute, TRAZA_PACE: "1", TRAZA_DAYS_BACK: back, ...mail.settings };
        program = await open(place.path, ["--puerto", "0"], settings);
        page = await (await browser.newContext({ baseURL: program.origin })).newPage();
      },
      async follow(path, press = "Seguir") {
        await page.goto(path);
        await button(page, press).click();
        await expect(note(page, `Ya lo sigues. Te escribimos a ${ME} el día en que algo cambie.`)).toBeVisible();
        await page.getByRole("link", { name: press.replace("Seguir", "Siguiendo") }).click();
        await expect(page.getByText("Dejar de seguir").first()).toBeVisible();
        await expect(page.getByText("Traza lo está mirando por primera vez")).toBeHidden({ timeout: 30_000 });
      },
    };
    await traza.day(0);
    await page.goto("/datos");
    await page.getByRole("radio", { name: /^Datos en vivo/ }).check();
    await button(page, "Usar estos datos").click();
    await expect(page.getByRole("banner").getByText("Datos en vivo")).toBeVisible();
    await page.goto("/ajustes/correos");
    await page.getByLabel("Correo").fill(ME);
    await button(page, "Confirmar este correo").click();
    await page.goto(link(await mail.read(ME, "Confirma que quieres recibir correos"), "Confirmar este correo"));
    await button(page, "Confirmar este correo").click();
    await expect(heading(page, "Listo, ese correo es el tuyo")).toBeVisible();
    // The test can run before the hour at which people begin to read.
    const db = new DatabaseSync(join(place.path, "app.sqlite"), { timeout: 10_000 });
    db.exec("UPDATE mail_reader SET hour = 0");
    db.close();
    await use(traza);
    await page.context().close();
    await program?.stop();
    await Promise.all([portal.close(), mail.close(), place.remove()]);
  },
});

/** What is new in one thing, on the page of the news. */
const about = (page: Page, thing: string) =>
  page.getByRole("main").locator("section").filter({ has: page.getByRole("heading", { level: 2, name: thing }) });
const entry = (page: Page, thing: string, what: string | RegExp) =>
  about(page, thing).getByRole("listitem").filter({ has: page.getByRole("heading", { level: 3, name: what }) });

/** Waits until the looks of the day found something. */
async function told(page: Page, thing: string) {
  await expect(async () => {
    await page.goto("/work/novedades");
    await expect(about(page, thing).getByText("Hoy", { exact: true })).toBeVisible({ timeout: 500 });
  }).toPass({ timeout: 40_000 });
}

test("lo que cambia en una entidad llega un solo día, con lo que decía antes", async ({ traza }) => {
  const { portal, mail } = traza;
  await traza.follow("/customers/709000201");
  await expect(heading(traza.page, "En los 7 días antes de seguirlo")).toBeVisible();
  await expect(traza.page.getByRole("heading", { level: 3 })).toHaveText(["Abrió un proceso de $ 47,9 millones"]);
  await look(traza.page);

  const known = "id_del_proceso = 'CO1.REQ.99030060'";
  portal.change(PROCESSES, { fecha_de_recepcion_de: "2027-02-19T00:00:00.000" }, known);
  const [call] = portal.rows(PROCESSES, known);
  portal.add(PROCESSES, [
    {
      ...call,
      id_del_proceso: "CO1.REQ.99030090",
      nombre_del_procedimiento: "COMPRA DE RESMAS PARA LAS SEDES",
      descripci_n_del_procedimiento: "COMPRA DE RESMAS PARA LAS SEDES",
      fecha_de_publicacion_del: "2026-12-26T00:00:00.000",
      precio_base: "18400000",
    },
  ]);
  const [contract] = portal.rows(CONTRACTS, "id_contrato = 'CO1.PCCNTR.99010009'");
  const signed = { ...contract, fecha_de_firma: "2026-12-23T00:00:00.000", valor_del_contrato: "12500000" };
  portal.add(CONTRACTS, [
    { ...signed, id_contrato: "CO1.PCCNTR.99010091" },
    {
      ...signed,
      id_contrato: "CO1.PCCNTR.99010092",
      tipodocproveedor: "Cédula de Ciudadanía",
      documento_proveedor: "1000000001",
      proveedor_adjudicado: "Persona de Muestra",
    },
  ]);

  await traza.day(2);
  const letter = await mail.read(ME, "Novedades de Alcaldía de Ejemplo");
  for (const text of [
    "Cambió la fecha de cierre",
    "Antes: 22 ene 2027",
    "Ahora: 19 feb 2027",
    "Abrió un proceso de $ 18,4 millones",
    "Compra de resmas para las sedes",
    "Firmó un contrato con Suministros Andinos de Muestra SAS",
    "SECOP II, procesos",
    "SECOP II, contratos",
  ]) {
    expect(letter.text).toContain(text);
  }
  expect(letter.text).not.toMatch(/Persona de Muestra|datos de ejemplo/);
  // What was there before they began to follow it is on the page and never in a letter.
  expect(letter.text).not.toContain("47,9 millones");

  const { page } = traza;
  await page.goto(link(letter, "Ver todas las novedades"));
  await expect(heading(page, "Novedades")).toBeVisible();
  const thing = "Alcaldía de Ejemplo";
  const change = entry(page, thing, "Cambió la fecha de cierre");
  await expect(change).toContainText("Antes 22 ene 2027");
  await expect(change).toContainText("Ahora 19 feb 2027");
  await expect(change.getByRole("link", { name: "SECOP II, procesos" })).toHaveAttribute("href", /datos\.gov\.co.*p6dx-8zbt/);
  await entry(page, thing, "Firmó un contrato con Suministros Andinos de Muestra SAS").getByRole("link").first().click();
  await expect(page).toHaveURL(/\/contratos\/CO1\.PCCNTR\.99010091$/);
  await page.goto("/");
  await expect(heading(page, "Novedades de lo que sigues")).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: thing })).toContainText("Y 2 novedades más");
  // The rest of the day brings no other letter.
  await page.waitForTimeout(3_000);
  expect(mail.sent(ME, "Novedades")).toHaveLength(1);

  await page.goto(link(letter, "Dejar de recibir estos correos"));
  await button(page, "Dejar de recibirlos").click();
  await expect(heading(page, "No te escribimos más sobre esto")).toBeVisible();
  // They only want the line of the week.
  await page.getByRole("link", { name: "Elegir qué recibo" }).click();
  await expect(page.getByLabel(/^Lo que cambia en lo que sigo/)).not.toBeChecked();
  await page.getByLabel(/^Lo que revisamos en la semana/).check();
  await button(page, "Guardar").click();
  await expect(note(page, "Guardado")).toBeVisible();
  portal.change(PROCESSES, { precio_base: "19400000" }, "id_del_proceso = 'CO1.REQ.99030090'");
  await traza.day(5);
  await told(traza.page, thing);
  await expect(entry(traza.page, thing, "Cambió el precio base")).toContainText("Antes $ 18.400.000");
  expect((await mail.read(ME, "Esta semana hubo 4 novedades en lo que sigues")).text).toContain("Alcaldía de Ejemplo: 4 novedades");
  expect(mail.sent(ME, "Novedades")).toHaveLength(1);
});

test("cada semana se sabe qué se miró aunque nada haya cambiado", async ({ traza }) => {
  const { portal, mail } = traza;
  await traza.follow("/suppliers/999000101");
  await traza.follow("/customers?q=papeler%C3%ADa&etapa=procesos&orden=pronto", "Seguir esta búsqueda");
  await traza.follow("/markets/05001", "Seguir su gasto");
  await traza.day(2);
  await expect(async () => {
    await traza.page.goto("/work/siguiendo");
    await expect(traza.page.getByRole("cell", { name: "hace 2 días" })).toHaveCount(0, { timeout: 500 });
  }).toPass({ timeout: 40_000 });
  await expect(traza.page.getByRole("row")).toHaveCount(4);

  // On Monday one of the sources does not answer.
  portal.fail(CONTRACTS);
  await traza.day(3);
  const letter = await mail.read(ME, "Esta semana no cambió nada de lo que sigues");
  expect(letter.text).toContain("Traza siguió mirando las 3 cosas que sigues.");
  expect(letter.text).toMatch(/Procesos abiertos de papelería: Sin cambios/);
  expect(letter.text).toMatch(/Gasto de Medellín, Antioquia: Sin cambios/);
  expect(mail.sent(ME, "Novedades")).toHaveLength(0);

  const { page } = traza;
  await page.goto("/work/siguiendo");
  await expect(page.getByRole("row").filter({ hasText: "Papeles del Llano" })).toContainText("La última vez no se pudo");
  await look(page);
  await page.getByRole("link", { name: /^Papeles del Llano/i }).click();
  await expect(heading(page, "La última vez no se pudo mirar")).toBeVisible();
  await look(page);
  portal.recover(CONTRACTS);
  await button(page, "Mirar ahora").click();
  await expect(heading(page, "La última vez no se pudo mirar")).toBeHidden({ timeout: 30_000 });
  await expect(page.getByText("Nada nuevo desde que se sigue.")).toBeVisible();
  await expect(button(page, "Mirar ahora")).toBeHidden();

  await traza.day(4);
  await expect(async () => {
    await traza.page.goto("/work/siguiendo");
    await expect(traza.page.getByRole("cell", { name: "ayer" })).toHaveCount(0, { timeout: 500 });
  }).toPass({ timeout: 40_000 });
  await traza.page.waitForTimeout(2_500);
  expect(mail.sent(ME, "Esta semana")).toHaveLength(1);
});

test("un contrato cuenta su dinero, su plazo, sus pagos y su fin", async ({ traza }) => {
  const { portal, mail } = traza;
  const id = "CO1.PCCNTR.99010009";
  await traza.follow(`/contratos/${id}`);
  const own = `id_contrato = '${id}'`;
  portal.change(CONTRACTS, { valor_del_contrato: "50800000", estado_contrato: "Suspendido" }, own);
  portal.change(PAYMENTS, { estado: "Pagado", fecha_real_de_pago: "2026-12-26T00:00:00.000" }, `id_del_contrato = '${id}' AND numero_de_factura = 'FE-1095'`);
  const [invoice] = portal.rows(PAYMENTS, `id_del_contrato = '${id}' AND numero_de_factura = 'FE-1096'`);
  portal.add(PAYMENTS, ["FE-2001", "FE-2002"].map((number) => ({ ...invoice, id_de_pago: number, numero_de_factura: number, fecha_de_recepcion: "2026-12-26T00:00:00.000" })));
  const [change] = portal.rows(CHANGES, own);
  portal.add(CHANGES, [
    {
      ...change,
      identificador: "99070091",
      identificador_modificacion: "CO1.CTRMOD.99070091",
      fecha_de_aprobacion: "2026-12-26T00:00:00.000",
      proposito_modificacion: "Adición para otra sede",
      descripcion: "Adición para otra sede",
      valor_modificacion: "6000000",
    },
  ]);
  const [pause] = portal.rows(PAUSES, "tipo = 'Suspensión'");
  portal.add(PAUSES, [{ ...pause, id_contrato: id, fecha_de_aprobacion: "2026-12-26T00:00:00.000", proposito_de_la_modificacion: "Suspensión por inventario" }]);
  const [fine] = portal.rows(FINES, "id_contrato = 'CO1.PCCNTR.99010015'");
  portal.add(FINES, [{ ...fine, id_contrato: id, numero_de_acto: "Resolución 210 de 2026", valor: "900000", fecha_evento: "2026-12-26T00:00:00.000" }]);

  await traza.day(2);
  const thing = "Contrato EJ-009-2026";
  const letter = await mail.read(ME, `Novedades de ${thing}`);
  expect(letter.text).toContain("Pagaron la factura FE-1095");
  expect(letter.text).toContain("Y 3 novedades más");
  const { page } = traza;
  await page.goto("/work/novedades");
  const worth = entry(page, thing, "Cambió el valor");
  await expect(worth).toContainText("Antes $ 44.800.000");
  await expect(worth).toContainText("Ahora $ 50.800.000");
  await expect(entry(page, thing, "Cambió el estado")).toContainText("Ahora Suspendido");
  // The one of last week was already there, so it comes after.
  await expect(entry(page, thing, "Se aprobó un cambio")).toContainText(["$ 6.000.000 adicionales", "$ 4.100.000 adicionales"]);
  await expect(entry(page, thing, "Pagaron la factura FE-1095")).toContainText("El 26 dic 2026, 29 días después de recibirla. Es de $ 2.241.667.");
  await expect(entry(page, thing, "Aparece con una sanción")).toContainText("Resolución 210 de 2026");
  await expect(about(page, thing).getByRole("listitem").filter({ hasText: "Suspensión por inventario" })).toBeVisible();
  await look(page);

  await traza.day(8);
  await mail.read(ME, `Novedades de ${thing}`, 2);
  await traza.page.goto("/work/novedades");
  await expect(entry(traza.page, thing, "Llegó su fecha de fin, el 31 dic 2026")).toBeVisible();
});

test("una búsqueda, una empresa y un municipio cuentan solo lo suyo", async ({ traza }) => {
  const { portal, mail } = traza;
  await traza.follow("/customers?q=PAPELERIA&dep=05&etapa=procesos", "Seguir esta búsqueda");
  await traza.follow("/suppliers/999000104");
  await traza.follow("/markets/05001/dinero", "Seguir su gasto");

  const [call] = portal.rows(PROCESSES, "id_del_proceso = 'CO1.REQ.99030067'");
  const recent = { ...call, fecha_de_publicacion_del: "2026-12-26T00:00:00.000", precio_base: "33000000" };
  portal.add(PROCESSES, [
    { ...recent, id_del_proceso: "CO1.REQ.99030091" },
    { ...recent, id_del_proceso: "CO1.REQ.99030092", departamento_entidad: "Cundinamarca", precio_base: "44000000" },
  ]);
  const [contract] = portal.rows(CONTRACTS, "documento_proveedor = '999000104'");
  portal.add(CONTRACTS, [
    { ...contract, id_contrato: "CO1.PCCNTR.99010093", fecha_de_firma: "2026-12-26T00:00:00.000", valor_del_contrato: "210000000", estado_contrato: "En ejecución" },
  ]);
  const last = portal.rows(SPENDING, "codigo_entidad = '210105001' AND periodo = '20260901'");
  portal.add(SPENDING, last.map((row) => ({ ...row, periodo: "20261201" })));

  await traza.day(2);
  const letter = await mail.read(ME, /^Novedades de .* y 2 más$/);
  expect(letter.text).toContain("abrió un proceso de $ 33 millones");
  expect(letter.text).not.toContain("44 millones");
  const { page } = traza;
  await page.goto("/work/novedades");
  await expect(entry(page, "Procesos abiertos de PAPELERIA en Antioquia", /abrió un proceso de \$ 33 millones$/)).toBeVisible();
  await expect(entry(page, "Construcciones Río Claro SAS", /^Firmó un contrato con/)).toContainText("Vale $ 210 millones y se firmó el 26 dic 2026.");
  const report = entry(page, "Gasto de Medellín, Antioquia", /^Publicó su gasto de/);
  await report.getByRole("link").first().click();
  await expect(page).toHaveURL(/\/markets\/05001\/dinero\?anio=2026&corte=12$/);
  await expect(page.getByRole("link", { name: "Hasta diciembre" }).or(page.getByRole("link", { name: "Todo el año" })).first()).toHaveAttribute("aria-current", "true");
});

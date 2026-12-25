/** What a plan includes and where it ends, with plans of very few things. */
import { expect, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";
import { Claude, answers } from "../support/claude.js";
import { email, hosting, lapse, mail, mate, openSpace, pay, send, test, traza } from "./access.hosting.js";
import { button, createKey, heading, look, note, unique } from "./access.steps.js";
import { openCounterparty } from "./cases.js";
import { pdf } from "./records.files.js";
import { press, told, upload } from "./records.steps.js";
import { download } from "./reports.js";
import { follow } from "./work.js";

const claude = new Claude();
const settings: Record<string, string> = {
  TRAZA_PACE: "2",
  TRAZA_PLANS: fileURLToPath(new URL("access.plans.toml", import.meta.url)),
  TRAZA_CLAUDE_KEY: claude.key,
};
test.beforeAll(async () => {
  await claude.open();
  settings.TRAZA_REROUTE = claude.reroute;
});
hosting({ settings, samples: true, mail: true });
test.afterAll(() => claude.close());

const problem = (page: Page) => page.getByRole("alert").first();
const CONTRACTS = "secop_ii_contratos_electronicos";

/** Asks for some rows and tries to take them to a spreadsheet. */
async function rows(page: Page, count: number) {
  await page.goto("/investigations/consulta");
  await page.getByRole("textbox", { name: "Consulta", exact: true }).fill(`SELECT id_contrato FROM ${CONTRACTS} ORDER BY 1 LIMIT ${count}`);
  await press(page, "Consultar");
  await expect(heading(page, count === 1 ? "1 fila" : `${count} filas`)).toBeVisible();
  return button(page, "Descargar en CSV");
}

async function check(page: Page, path: string) {
  await page.goto(`${path}/verificaciones`);
  await press(page, "Consultar listas oficiales");
}

async function question(page: Page, text: string) {
  claude.will(() => answers([{ texto: "Los registros no llegan hasta ese año.", clase: "limite", registros: [] }]));
  await page.goto("/investigations/preguntas");
  await page.getByLabel("Tu pregunta").fill(text);
  await press(page, "Preguntar");
}

const paper = (name: string) => pdf(`${name}.pdf`, ["Papeles del Llano SAS", "Certificado de existencia"]);

async function notice(page: Page) {
  await page.goto("/integrations/avisos/nuevo");
  await page.getByLabel("Para qué programa es").fill("Contabilidad");
  await page.getByRole("radio", { name: "Hay una versión nueva del caso" }).check();
  await page.getByLabel("Dirección", { exact: true }).fill("https://contabilidad.papeles.example/traza");
  await press(page, "Crear el aviso");
}

test("cada límite dice cuánto incluye el plan y qué se puede hacer", async ({ visitor, playwright }) => {
  const [ana, luis] = [await visitor(), await visitor()];
  const { account } = await openSpace(ana);
  const cases: string[] = [];
  for (const name of ["Papeles del Llano", "Oficina Clara", "Construcciones Río Claro"]) cases.push(await openCounterparty(ana, `Comprarle a ${name}`, name));

  const analyst = await mate(ana, luis, "Luis Páez", "Análisis");
  await ana.goto("/team/invitar");
  await ana.getByLabel("Correo").fill(email("rosa"));
  await button(ana, "Mandar la invitación").click();
  await expect(ana.getByText("El plan Equipo es para 2 personas. Cambia de plan para sumar a alguien más.")).toBeVisible();

  // The company that is followed is one of the two that can be compared each month.
  await follow(ana, cases[0]!);
  await ana.goto(`${cases[1]}/verificaciones`);
  await press(ana, "Vigilar esta empresa");
  await expect(problem(ana)).toHaveText("El plan Equipo incluye 1 seguimiento y no queda espacio para otro. Deja alguno o cambia de plan.");
  await check(ana, cases[1]!);
  await told(ana, "Listas consultadas");
  await check(ana, cases[2]!);
  await expect(problem(ana)).toContainText("El plan incluye 2 empresas comparadas con listas al mes y no queda más. Las que ya compararon este mes se pueden repetir.");
  await check(ana, cases[0]!);
  await told(ana, "Listas consultadas");
  const search = async (nit: string) => (await ana.goto(`/screening?empresa=${nit}`))?.status();
  expect([await search("999000102"), await search("999000104")]).toEqual([200, 403]);
  await expect(note(ana, "El plan Equipo incluye 2 empresas comparadas con listas al mes y no queda más.")).toBeVisible();

  await upload(ana, cases[0]!, paper("Certificado"));
  await ana.getByLabel("Archivo", { exact: true }).setInputFiles(paper("Estatutos"));
  await press(ana, "Subir");
  await expect(ana.getByText("No cabe. El plan Equipo incluye 1 KB de documentos y ya van 666 B.")).toBeVisible();

  const { bytes } = await download(ana, await rows(ana, 2));
  expect(bytes.toString("utf8").trim().split("\n")).toHaveLength(3);
  await (await rows(ana, 2)).click();
  await expect(problem(ana)).toHaveText("Son 2 filas y al plan Equipo le queda 1 este mes. Filtra para bajar menos o cambia de plan.");
  await download(ana, await rows(ana, 1));
  await (await rows(ana, 1)).click();
  await expect(problem(ana)).toContainText("El plan Equipo incluye 3 filas descargadas al mes y no queda más. Vuelve a empezar el");

  await question(ana, "¿Qué contratos firmó Papeles del Llano SAS en 2010?");
  await expect(ana.locator("#respuesta")).toContainText("Sin respuesta en los registros", { timeout: 30_000 });
  await question(ana, "¿Y en 2011?");
  await expect(problem(ana)).toContainText("El plan Equipo incluye 1 pregunta al asistente al mes y no queda más.");

  await ana.goto("/integrations/avisos/nuevo");
  await expect(note(ana, "El plan Equipo no incluye avisos automáticos a otros programas. Eso empieza en el plan Integración.")).toBeVisible();

  const key = await createKey(ana, "Contabilidad", ["Leer los casos"]);
  const program = await playwright.request.newContext({ baseURL: traza.origin, extraHTTPHeaders: { authorization: `Bearer ${key}` } });
  const calls = async (times: number) => {
    for (let call = 0; call < times; call++) expect((await program.get("/v1/workflows")).status()).toBe(200);
  };
  // Whoever administers knows before a program stops in the middle of its work, and once it did.
  await calls(4);
  const near = await mail.read(account, "Van 4 de 5 respuestas a otros programas este mes");
  expect(near.text).toContain("Cuando se acabe el cupo de respuestas a otros programas se detiene solo ese uso.");
  await calls(1);
  const over = await mail.read(account, "Se acabó el cupo de respuestas a otros programas este mes");
  expect(over.text).toContain("El plan Equipo incluye 5 respuestas a otros programas.");
  expect(over.headers.has("list-unsubscribe")).toBe(true);
  const refused = await program.get("/v1/workflows");
  expect([refused.status(), (await refused.json()).error]).toEqual([403, expect.objectContaining({ code: "PLAN_LIMIT_REACHED" })]);
  // Asking whose the key is never costs anything.
  expect((await program.get("/v1/me")).status()).toBe(200);

  await ana.goto("/usage");
  await expect(heading(ana, "Lo que incluye tu plan")).toBeVisible();
  await expect(ana.getByText("Se acabó el cupo de personas, seguimientos, comparaciones con listas, descargas")).toBeVisible();
  await look(ana);

  // A larger plan opens all of it on the spot, and everything done until now is still there.
  await pay(ana, "Integración");
  await send(ana, email("rosa"), "Lectura");
  await check(ana, cases[2]!);
  await told(ana, "Listas consultadas");
  await ana.goto(`${cases[1]}/verificaciones`);
  await press(ana, "Vigilar esta empresa");
  await expect(ana.getByRole("link", { name: "Ver cómo se vigila" })).toBeVisible();
  await upload(ana, cases[0]!, paper("Estatutos"));
  await download(ana, await rows(ana, 5));
  await question(ana, "¿Y en 2012?");
  await expect(ana.locator("#respuesta")).toContainText("Sin respuesta en los registros", { timeout: 30_000 });
  await notice(ana);
  await expect(heading(ana, "Aviso para Contabilidad")).toBeVisible();
  await calls(1);
  await program.dispose();
  for (const about of ["Se acabó el cupo de respuestas", "Van 4 de 5 respuestas"]) expect(mail.sent(account, about)).toHaveLength(1);
  // Somebody who does not administer only got the invitation.
  expect(mail.sent(analyst)).toHaveLength(1);
});

test("sin un plan se lee todo y se bajan archivos pequeños", async ({ visitor }) => {
  const ana = await visitor();
  await openSpace(ana);
  const work = await openCounterparty(ana, "Papel para la oficina");
  await lapse(ana);
  await ana.goto(work);
  await expect(heading(ana, "Papel para la oficina")).toBeVisible();
  const data = ana.getByRole("link", { name: "Descargar los datos" });
  await ana.goto("/geo?layer=bogota-buildings");
  await download(ana, data);
  await ana.goto("/geo");
  await data.click();
  await expect(heading(ana, "El plan no alcanza para esto")).toBeVisible();
  await expect(note(ana, "Sin un plan, cada descarga trae hasta 40 filas y esta tiene")).toBeVisible();
  await look(ana);

  // A public body shows its last year, and the rest says that it comes with a plan.
  const months = () => ana.locator("#contratos tbody tr").count();
  await ana.goto("/customers/709000201?anios=5");
  await expect(note(ana, "Aquí están sus últimos 12 meses")).toBeVisible();
  await expect(ana.locator("dl.figures")).toContainText("51 días");
  expect(await months()).toBeLessThan(12);
  await ana.getByRole("link", { name: "Ver sus pagos uno por uno" }).click();
  await expect(note(ana, "Los otros años y cada factura vienen con un plan")).toBeVisible();
  await expect(ana.getByRole("navigation", { name: "Periodo" })).toHaveCount(0);
  await expect(ana.getByRole("region", { name: "Facturas" })).toHaveCount(0);
  await ana.goto("/customers/pagos");
  await expect(note(ana, "La comparación viene con un plan")).toBeVisible();
  await ana.goto("/contratos/CO1.PCCNTR.99010011");
  await expect(note(ana, "Lo que pasó después de la firma viene con un plan")).toBeVisible();
  await expect(ana.locator("#historia, #pagos, #garantias")).toHaveCount(0);
  await look(ana);
  // A municipality shows its newest totals, whatever year the address asks for.
  await ana.goto("/markets/05001/dinero?anio=2022&corte=12&sector=22");
  await expect(note(ana, "En qué gasta y con quién contrata vienen con un plan")).toBeVisible();
  await expect(ana.locator("main .lead")).toContainText("entre enero y septiembre de 2026");
  await expect(ana.locator("main").getByRole("region")).toHaveCount(0);
  await look(ana);
  await ana.goto("/markets/05001/dinero/2025050010005");
  await expect(note(ana, "Los proyectos y sus contratos vienen con un plan")).toBeVisible();
  await expect(ana.locator("main")).not.toContainText("CO1.PCCNTR");
  await ana.goto("/markets/dinero?q=sonson");
  await expect(note(ana, "La comparación entre municipios viene con un plan")).toBeVisible();
  await ana.getByRole("link", { name: "Sonsón" }).click();
  await expect(heading(ana, "En qué gasta Sonsón")).toBeVisible();
  // The files obey the same rule, whoever writes their address by hand.
  for (const file of [
    "/customers/pagos/archivo",
    "/customers/709000201/pagos/archivo",
    "/markets/dinero/archivo",
    "/markets/05001/dinero/archivo",
    "/markets/05001/dinero/2025050010005/archivo",
    "/markets/dinero/entidades/923272402/archivo",
  ]) {
    expect((await ana.request.get(file)).status(), file).toBe(403);
  }

  await pay(ana, "Persona");
  await ana.goto("/customers/709000201?anios=5");
  await expect(note(ana, "Aquí están sus últimos 12 meses")).toHaveCount(0);
  expect(await months()).toBe(12);
  await ana.goto("/contratos/CO1.PCCNTR.99010011");
  await expect(note(ana, "Lo que pasó después de la firma viene con un plan")).toBeVisible();
});

test("el plan de una persona no tiene claves ni partes de otros planes", async ({ visitor }) => {
  const ana = await visitor();
  await openSpace(ana);
  await pay(ana, "Persona");
  await ana.goto("/integrations/nueva");
  await expect(note(ana, "El plan Persona no incluye claves para otros programas. Eso empieza en el plan Equipo.")).toBeVisible();
  expect((await ana.goto("/sources/rastro?nit=999000101"))?.status()).toBe(403);
  await expect(note(ana, "El plan Persona no incluye esta parte. Eso empieza en el plan Integración.")).toBeVisible();
  await look(ana);
  await ana.getByRole("link", { name: "Ver los planes" }).click();
  await expect(heading(ana, "Suscripción")).toBeVisible();
});

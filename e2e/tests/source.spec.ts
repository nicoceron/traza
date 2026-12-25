/** Which sources answer, who closes them, what their data means and what is being spent. */
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import {
  account,
  alert,
  capability,
  colleague,
  href,
  key,
  look,
  newCase,
  press,
  quiet,
  read,
  refusal,
  reopen,
  said,
  section,
  someone,
  unfold,
  unique,
  type Detail,
  type Source,
} from "./operations.js";

type Decision = { revision: number; action: string; decided_by: string; sha256: string; previous_sha256: string | null };

test("whoever runs Traza sees which sources answer today and what waits for a person", async ({ page }) => {
  await page.goto("/source-operations");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Estado de las fuentes");
  await expect(page.locator("main")).toContainText(/De \d+ fuentes, \d+ responden? hoy/);
  const national = section(page, "Fuentes nacionales");
  await expect(national.getByRole("row", { name: /Listas oficiales/ })).toContainText("En servicio");
  await look(page);

  await national.getByRole("link", { name: "Compras públicas en SECOP II" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Compras públicas en SECOP II");
  await expect(section(page, "Qué se comprobó")).toContainText("Formato");
  await expect(section(page, "De dónde sale")).toContainText("Contratos registrados, SECOP II");
  await expect(section(page, "Dónde aparece")).toContainText("Compradores");
  await look(page);
});

test("a paused source refuses the next read with the words that its users will see", async ({ page, browser, request }) => {
  const source = await quiet(request);
  test.skip(!source, "this server has no city layer that is safe to close");
  const id = source!.binding.capability_id;
  const label = source!.binding.label;
  const before = await read(request, source!);
  expect(before.status, before.text).toBe(200);
  const me = await (async () => (await page.goto("/source-operations"), account(page)))();
  try {
    // The same source is open in two windows, each about to decide.
    const other = await colleague(browser);
    await other.goto(`${href(source!)}/pausar`);

    await page.goto(href(source!));
    await page.getByRole("link", { name: "Poner en pausa" }).click();
    await expect(section(page, "Qué va a pasar")).toContainText("Deja de responder para todos desde la próxima consulta");
    await expect(section(page, "Qué depende de ella")).toBeVisible();
    await page.getByRole("textbox", { name: "Por qué" }).fill("Mal.");
    await press(page, "Poner en pausa para todos");
    await expect(page.locator("main .error").first()).toBeVisible();
    expect((await read(request, source!)).status).toBe(200);

    const reason = unique("Las zonas quedaron corridas en la última edición");
    const message = unique("Estamos revisando esta capa. Usa mientras tanto el mapa del POT");
    await page.getByRole("textbox", { name: "Por qué" }).fill(reason);
    await page.getByLabel("Qué leerá quien la necesite").fill(message);
    await look(page);
    await press(page, "Poner en pausa para todos");
    await said(page, "La fuente quedó en pausa");

    const refused = await read(request, source!);
    expect(refused.status).toBe(503);
    expect(refused.text).toContain(message);
    await expect(section(page, "Por qué está cerrada")).toContainText(`${me} la puso en pausa. ${reason}`);
    await expect(section(page, "Por qué está cerrada")).toContainText(message);
    await look(page);
    await page.goto("/source-operations");
    await expect(section(page, "Necesita atención").getByRole("listitem").filter({ hasText: label })).toContainText(reason);

    // The other window still shows the source as it was before.
    await other.getByRole("textbox", { name: "Por qué" }).fill("También la quería cerrar.");
    await press(other, "Poner en pausa para todos");
    await expect(alert(other)).toContainText("Alguien cambió el estado de esta fuente");

    await other.goto(href(source!));
    await other.getByRole("link", { name: "Volver a abrir" }).click();
    await expect(section(other, "Qué va a pasar")).toContainText("Vuelve a responder para todos");
    await other.getByLabel("Qué comprobaste").fill("Comparé tres zonas con el plano oficial y coinciden.");
    await press(other, "Volver a abrir para todos");
    await said(other, "La fuente está en servicio de nuevo");
    expect((await read(request, source!)).status).toBe(200);
    const told = section(other, "Historia").getByRole("listitem");
    await expect(told.nth(0)).toContainText(`${await account(other)} la volvió a abrir`);
    await expect(told.nth(1)).toContainText(`${me} la puso en pausa`);
  } finally {
    await reopen(request, id);
  }

  const reply = await request.get(`${capability(id)}/decisions`);
  const { items } = (await reply.json()) as { items: Decision[] };
  for (const [at, decision] of items.slice(0, -1).entries()) {
    expect(decision.revision).toBe(items[at + 1].revision + 1);
    expect(decision.previous_sha256).toBe(items[at + 1].sha256);
  }
});

test("a rejected meaning closes its source, and approving it opens it again", async ({ page, request }) => {
  const source = await quiet(request);
  test.skip(!source, "this server has no city layer that is safe to close");
  await page.goto(href(source!));
  const me = await account(page);
  await section(page, "Qué significan sus datos").getByRole("link").first().click();
  await expect(section(page, "Qué significa cada campo")).toBeVisible();
  await look(page);

  const decide = async (verdict: RegExp, reason: string) => {
    if (await page.locator("details.more", { hasText: "Marca lo que revisaste" }).count()) await unfold(page, "Rechazar este significado");
    await page.getByRole("textbox", { name: "Por qué" }).fill(reason);
    await page.getByRole("button", { name: verdict }).click();
    await expect(page.locator("main .error").first()).toHaveText("Completa este campo.");
    for (const facet of await page.getByRole("checkbox").all()) await facet.check();
    await page.getByRole("button", { name: verdict }).click();
  };

  await expect(page.locator("main")).toContainText("se cierra para todos desde la próxima consulta");
  const wrong = unique("La unidad no es la que publica la entidad");
  await decide(/^Rechazar y cerrar/, wrong);
  await said(page, "Este significado quedó rechazado y sus fuentes están cerradas");
  expect((await read(request, source!)).status).toBe(503);

  await page.goto(href(source!));
  await expect(section(page, "Por qué está cerrada")).toContainText(`${me} rechazó el significado`);
  await expect(section(page, "Historia").getByRole("listitem").first()).toContainText(wrong);
  // Nobody can go around the rejection by opening the source.
  await expect(page.getByRole("link", { name: "Volver a abrir" })).toHaveCount(0);
  await page.getByRole("link", { name: "Revisar el significado" }).click();
  await decide(/^Aprobar/, "Leí otra vez la ficha y la unidad es la correcta.");
  await said(page, "Este significado quedó aprobado");
  expect((await read(request, source!)).status).toBe(200);
});

test("a column that disappears closes the source, which opens only when the column is back", async ({ page, request }) => {
  const publish = (columns: Record<string, string>) => request.post("/muestra/portal", { form: { tabla: "p6dx-8zbt", ...columns } });
  test.skip((await publish({})).status() === 404, "only the sample server lets a table change");
  await publish({ sin: "urlproceso" });
  await page.goto("/source-operations/buyer_discovery");
  await press(page, "Comprobar el formato ahora");
  await said(page, "La fuente ya no trae todo lo que Traza necesita");
  const why = section(page, "Por qué está cerrada");
  await expect(why).toContainText("Traza la cerró sola");
  await expect(why.getByRole("row", { name: /urlproceso/ })).toContainText("Ya no está");
  await look(page);

  await page.getByRole("link", { name: "Volver a abrir" }).click();
  await page.getByLabel("Qué comprobaste").fill("Preguntamos a la entidad y ya la publicó.");
  await press(page, "Volver a abrir para todos");
  await expect(alert(page)).toBeVisible();
  await publish({});
  await press(page, "Volver a abrir para todos");
  await said(page, "La fuente está en servicio de nuevo");
  await expect(section(page, "Historia")).toContainText("Traza la cerró sola");
});

const VERSIONS = "/source-operations/versiones";

/** A download of the directory with a company that was not there. Only the sample server of this slice has them. */
const download = (request: APIRequestContext, name: string) => request.post("/muestra/descarga", { form: { nueva: name } });

/** Approves the meaning of the directory when nobody has, because no version can be chosen without it. */
async function understand(page: Page) {
  await page.goto("/meaning-review?mapping=supersoc-company-directory%2F1");
  if (!(await page.getByRole("button", { name: "Aprobar este significado" }).isVisible())) return;
  for (const facet of await page.getByRole("checkbox").all()) await facet.check();
  await page.getByRole("textbox", { name: "Por qué" }).fill("Leí los campos contra la ficha publicada.");
  await press(page, "Aprobar este significado");
  await said(page, "Este significado quedó aprobado");
}

/** Decides about the version that is on screen. */
async function choose(page: Page, button: string, reason: string) {
  await page.getByRole("textbox", { name: "Por qué" }).fill(reason);
  await press(page, button);
  await expect(page).not.toHaveURL(/versiones\/generation/);
}

test("a new download of the directory waits until someone compares it and chooses it", async ({ page, request }) => {
  test.skip((await download(request, unique("Tipografía de Muestra"))).status() === 404, "only the sample server downloads on demand");
  await understand(page);
  await page.goto(VERSIONS);
  await page.getByRole("button", { name: /Revisar esta descarga|Compararla con la que está en uso/ }).click();
  await choose(page, "Usar esta copia para todos", "Es la copia completa que revisamos.");

  const arrived = unique("Encuadernación de Muestra");
  await download(request, arrived);
  await page.goto("/source-operations");
  await section(page, "Necesita atención").getByRole("link", { name: "Hay una descarga nueva del directorio de empresas" }).click();
  await expect(section(page, "Una descarga nueva espera")).toContainText("Nadie la lee todavía");
  await press(page, "Compararla con la que está en uso");
  await expect(section(page, "Qué cambia")).toContainText(arrived);
  await look(page);
  const reason = unique("Trae una empresa nueva y ninguna columna cambió");
  await choose(page, "Usar esta copia para todos", reason);
  await expect(section(page, "Historia")).toContainText(reason);
  await look(page);

  await page.getByRole("link", { name: "Volver a la anterior" }).click();
  await choose(page, "Volver a esta copia para todos", "La copia nueva trae un nombre equivocado.");
  await expect(section(page, "Historia").getByRole("listitem").first()).toContainText("volvió a la copia");
});

test("a damaged copy closes the directory until someone chooses another and opens it", async ({ page, request }) => {
  test.skip((await download(request, unique("Imprenta de Muestra"))).status() === 404, "only the sample server downloads on demand");
  await understand(page);
  await page.goto(VERSIONS);
  await page.getByRole("button", { name: /Revisar esta descarga|Compararla con la que está en uso/ }).click();
  await choose(page, "Usar esta copia para todos", "Es la copia que se va a dañar.");

  await request.post("/muestra/dano/company_directory");
  await expect(async () => {
    await page.goto("/source-operations/company_directory");
    await expect(section(page, "Por qué está cerrada")).toContainText("El archivo de la versión elegida se dañó", { timeout: 500 });
  }).toPass({ timeout: 20_000 });
  await look(page);
  await page.goto("/source-operations/company_directory/abrir");
  await expect(page.locator("main")).toContainText("Todavía no se puede abrir");
  // Nobody else opens it either, not even someone who already had everything ready.
  const closed = (await (await request.get(capability("company_directory"))).json()) as Detail;
  // An integration reads that it is closed. Only a change of format comes with its details.
  expect([closed.serving.state, closed.schema_incidents]).toEqual(["quarantined", []]);
  const opened = await request.post(`${capability("company_directory")}/decisions`, {
    headers: { "Idempotency-Key": key() },
    data: {
      action: "restore",
      expected_revision: closed.serving.decision_revision,
      incident_snapshot_sha256: closed.schema_incident_snapshot_sha256,
      reason: "Reinicié el computador y parece que ya está bien.",
      customer_message: "El directorio está en servicio de nuevo.",
    },
  });
  expect(await refusal(opened)).toEqual([503, "CAPABILITY_SCHEMA_PROBE_FAILED"]);

  await download(request, unique("Librería de Muestra"));
  await page.getByRole("link", { name: "Elegir otra versión" }).click();
  await expect(page.locator("main")).toContainText("Elige otra y después vuelve a abrirlo");
  await expect(section(page, "Versiones preparadas")).toContainText("Su archivo está dañado");
  await look(page);
  await press(page, "Revisar esta descarga");
  await expect(section(page, "Qué va a pasar")).toContainText("sigue cerrado hasta que alguien lo vuelva a abrir");
  await choose(page, "Usar esta copia para todos", "La anterior se dañó en el disco.");
  await said(page, "Falta volver a abrir el directorio");
  await page.getByLabel("Qué comprobaste").fill("La copia nueva abre bien y trae las mismas empresas.");
  await press(page, "Volver a abrir para todos");
  await said(page, "La fuente está en servicio de nuevo");
  await page.goto(VERSIONS);
  await expect(page.locator("main")).toContainText("Todos leen la copia del");
});

test("a source with two problems says both, and opens only when both are over", async ({ page, request }) => {
  const publish = (columns: Record<string, string>) => request.post("/muestra/portal", { form: { tabla: "6cat-2gcs", ...columns } });
  test.skip((await publish({ sin: "nit" })).status() === 404, "only the sample server lets a table change");
  const directory = "/source-operations/company_directory";
  const why = section(page, "Por qué está cerrada");
  try {
    await understand(page);
    await download(request, unique("Litografía de Muestra"));
    await page.goto(VERSIONS);
    await page.getByRole("button", { name: /Revisar esta descarga|Compararla con la que está en uso/ }).click();
    await choose(page, "Usar esta copia para todos", "Es la copia que se va a dañar.");
    // The directory is asked once a minute at most, so a second run of this spec waits its turn.
    test.slow();
    await expect(async () => {
      await page.goto(directory);
      await press(page, "Comprobar el formato ahora");
      await expect(page.getByRole("status").first()).toContainText("La fuente ya no trae todo lo que Traza necesita", { timeout: 2_000 });
    }).toPass({ timeout: 90_000, intervals: [5_000] });
    await expect(why.getByRole("row", { name: /^nit/ })).toContainText("Ya no está");
    await expect(why).toContainText("La copia que guarda esta instalación todavía tiene todo");

    await request.post("/muestra/dano/company_directory");
    await expect(async () => {
      await page.goto(directory);
      await expect(why).toContainText("El archivo de la versión elegida se dañó", { timeout: 500 });
    }).toPass({ timeout: 20_000 });
    await expect(why.getByRole("row", { name: /^nit/ })).toBeVisible();
    await look(page);
  } finally {
    await publish({});
  }
  await download(request, unique("Editorial de Muestra"));
  await page.getByRole("link", { name: "Elegir otra versión" }).click();
  await page.getByRole("button", { name: "Revisar esta descarga" }).first().click();
  await choose(page, "Usar esta copia para todos", "La anterior se dañó en el disco.");
  await said(page, "Falta volver a abrir el directorio");
  await expect(section(page, "Qué va a pasar")).toContainText("Traza lee el archivo guardado completo");
  await expect(section(page, "Qué va a pasar")).toContainText("Traza comprueba que estén todas las columnas");
  await page.getByLabel("Qué comprobaste").fill("La copia nueva abre bien y tiene todas las columnas.");
  await press(page, "Volver a abrir para todos");
  await said(page, "La fuente está en servicio de nuevo");
});

test("a layer that loses its file closes every time, and opens only when the file is back", async ({ page, request }) => {
  const id = "geo:bogota-hazard-torrential";
  const lose = () => request.post(`/muestra/dano/${id}`);
  const download = () => request.post("/muestra/ejemplos", { form: { quedan: "true" } });
  test.skip((await download()).status() === 404, "only the sample server loses files");
  const source = (await quiet(request))!;
  // Traza looks at its files every two seconds here, and it has to know this one before.
  await page.waitForTimeout(3_000);
  try {
    // The second time is identical to the first, and it must not pass for something already solved.
    for (const time of ["primera", "segunda"]) {
      expect((await read(request, source)).status).toBe(200);
      await lose();
      await expect(async () => {
        await page.goto(href(source));
        await expect(section(page, "Por qué está cerrada")).toContainText("Traza la cerró sola", { timeout: 500 });
      }).toPass({ timeout: 20_000 });
      await expect(section(page, "Por qué está cerrada")).toContainText("se dañó o ya no está");
      expect((await read(request, source)).status).toBe(503);
      await look(page);
      await page.getByRole("link", { name: "Volver a abrir" }).click();
      await expect(page.locator("main")).toContainText("Todavía no se puede abrir");
      await download();
      await page.reload();
      await page.getByLabel("Qué comprobaste").fill(`El archivo está completo otra vez, por ${time} vez.`);
      await press(page, "Volver a abrir para todos");
      await said(page, "La fuente está en servicio de nuevo");
    }
  } finally {
    await download();
    await reopen(request, id);
  }
});

test("a made-up directory that someone chose leaves with the rest of the samples", async ({ page, request }) => {
  const samples = (stay: boolean) => request.post("/muestra/ejemplos", { form: { quedan: String(stay) } });
  test.skip((await samples(true)).status() === 404, "only the sample server takes its samples away on demand");
  await understand(page);
  await page.goto(VERSIONS);
  await press(page, "Revisar esta descarga");
  await choose(page, "Usar esta copia para todos", "Es la copia de ejemplo que todos van a probar.");
  try {
    await samples(false);
    // Traza looks at its copies every two seconds here, and it must not bring this one back.
    await page.waitForTimeout(5_000);
    await page.goto(VERSIONS);
    await expect(page.locator("main")).toContainText("Esta instalación no tiene ninguna copia que se pueda leer");
    await expect(section(page, "Versiones preparadas").getByRole("row").nth(1)).toContainText("Su archivo ya no está");
    await look(page);
    await page.goto("/source-operations/company_directory");
    await expect(page.getByRole("link", { name: "Poner en pausa" })).toBeVisible();
    const row = section(page, "De dónde sale").getByRole("row", { name: /^Directorio de empresas de Supersociedades/ });
    await expect(row).toContainText("Se consulta en vivo");
  } finally {
    await samples(true);
  }
  await page.goto(VERSIONS);
  await expect(page.locator("main")).toContainText("La versión elegida ya no está en esta instalación, así que todos leen la descarga más reciente");
});

type Metric = "billable_units" | "run_attempts";
type Budget = { budget_id: string; metric: Metric; limit: number | null; revision: number };
type Summary = { totals: { units: number; attempts: number; refused: number }; budgets: { budget: Budget; remaining: number | null }[] };
type Attempt = { outcome: string; units: number; source_calls: number | null; sources: string[] };
type Ran = { refusal: { code: string } | null; attempt: Attempt | null };

const usage = async (request: APIRequestContext) => (await (await request.get("/v1/usage/summary")).json()) as Summary;

/** Sets or removes a limit of the whole workspace, as an integration does. */
async function limit(request: APIRequestContext, metric: Metric, value: number | null) {
  const { items } = (await (await request.get("/v1/usage/budgets")).json()) as { items: Budget[] };
  const now = items.find((one) => one.budget_id === `budget:workspace:workspace:${metric}`);
  if ((now?.limit ?? null) === value) return;
  const reply = await request.post("/v1/usage/budgets", {
    headers: { "Idempotency-Key": key() },
    data: { expected_revision: now?.revision ?? null, scope: "workspace", metric, limit: value, reason: "Límite de una prueba automática." },
  });
  expect(reply.status(), await reply.text()).toBe(200);
}

/** Asks the lists for a case on the sample server. Nothing comes back when it could not run. */
async function ask(request: APIRequestContext, run: { unit: string; case_id: string; outcome?: string; lists?: number }) {
  const reply = await request.post("/muestra/consulta", { data: { outcome: "completed", ...run } });
  return reply.ok() ? ((await reply.json()) as Ran) : null;
}

test("a monthly limit says what is left, changes with a reason and can be taken away", async ({ page, browser, request }) => {
  await limit(request, "run_attempts", null);
  try {
    await page.goto("/usage");
    await page.getByRole("link", { name: "Poner un límite" }).click();
    await page.getByRole("radio", { name: /^Intentos/ }).check();
    await press(page, "Poner el límite");
    await expect(page.locator("main .error").first()).toHaveText("Completa este campo.");
    await look(page);
    await page.getByLabel("Cantidad por mes").fill("90000");
    const reason = unique("Nadie debería repetir una consulta sin darse cuenta");
    await page.getByLabel("Por qué").fill(reason);
    await press(page, "Poner el límite");
    await said(page, "El límite quedó en 90.000");
    await expect(page.locator("main")).toContainText(/Este mes van [\d.]+ de 90\.000 y quedan/);
    await expect(section(page, "Historia")).toContainText(reason);
    const address = page.url();
    await look(page);

    // Another window still has the old number on screen.
    const other = await colleague(browser);
    await other.goto(address);
    const change = async (who: Page, amount: string) => {
      await who.getByLabel("Intentos por mes").fill(amount);
      await section(who, "Cambiarlo").getByRole("textbox", { name: "Por qué" }).fill("Diciembre trae más proveedores que revisar.");
      await press(who, "Cambiar el límite");
    };
    await change(page, "95000");
    await said(page, "El límite quedó en 95.000");
    await change(other, "10");
    await expect(alert(other)).toContainText("Alguien cambió este límite");

    // Whoever does not run the workspace reads the limit and cannot touch it.
    const analyst = await someone(browser, "Análisis");
    if (analyst) {
      await analyst.goto("/usage");
      await expect(section(analyst, "Límites de este mes")).toContainText("Intentos de todos");
      await expect(analyst.getByRole("link", { name: "Poner un límite" })).toHaveCount(0);
      await analyst.goto(address);
      await expect(analyst.locator("main")).toContainText("Solo quien administra el espacio de trabajo puede cambiar los límites.");
      await expect(analyst.getByRole("button", { name: "Cambiar el límite" })).toHaveCount(0);
    }

    await section(page, "Cambiarlo").getByRole("button", { name: "Quitar el límite" }).click();
    const dialog = page.getByRole("dialog", { name: "Quitar el límite" });
    await expect(dialog).toContainText("Traza deja de contar cuánto queda");
    await dialog.getByLabel("Por qué").fill("El equipo ya no necesita este freno.");
    await press(dialog, "Quitar el límite");
    await said(page, "El límite se quitó");
    await expect(page.locator("main")).toContainText("Este límite se quitó.");

    // One that somebody took away is set again from the same form, this time without a mouse.
    await page.goto("/usage/limites/nuevo");
    await page.getByRole("radio", { name: /^Verificaciones completas/ }).focus();
    for (const step of ["ArrowDown", "Tab", "80000", "Tab", "El freno volvió a hacer falta.", "Tab", "Enter"]) {
      await (/^[A-Z][A-Za-z]+$/.test(step) ? page.keyboard.press(step) : page.keyboard.type(step));
    }
    await said(page, "El límite quedó en 80.000");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Intentos de todos");
  } finally {
    await limit(request, "run_attempts", null);
  }
});

test("runs that start together never go past the limit, and the same work is paid once", async ({ page, request }) => {
  const work = await newCase(request, unique("Consultas al mismo tiempo"));
  const run = (unit: string, outcome = "completed") => ask(request, { unit, case_id: work, outcome });
  test.skip((await request.post("/muestra/consulta", { data: {} })).status() === 404, "only the sample servers run on demand");
  const together = (count: number, one: (at: number) => Promise<Ran | null>) => Promise.all(Array.from({ length: count }, (_, at) => one(at)));
  const paid = (answers: (Ran | null)[]) => answers.reduce((sum, one) => sum + (one?.attempt?.units ?? 0), 0);
  const refused = (answers: (Ran | null)[]) => answers.filter((one) => one?.refusal?.code === "USAGE_BUDGET_EXHAUSTED").length;
  try {
    await limit(request, "run_attempts", null);
    const before = (await usage(request)).totals.units;
    await limit(request, "billable_units", before + 5);
    const name = unique("tanda");
    const answers = await together(20, (at) => run(`${name} ${at}`));
    expect([paid(answers), refused(answers)]).toEqual([5, 15]);
    expect((await usage(request)).totals.units).toBe(before + 5);

    await page.goto("/usage");
    await expect(section(page, "Se acabaron las verificaciones de este mes")).toContainText("Traza no empieza consultas nuevas hasta el");
    await expect(section(page, "Límites de este mes")).toContainText(`${before + 5} de ${before + 5}`);
    await look(page);
    await page.getByRole("link", { name: "Cambiar el límite" }).click();
    await expect(page.locator("main")).toContainText("no quedan verificaciones completas");

    // Twenty copies of the same work, and then once more.
    await limit(request, "billable_units", before + 100);
    const same = await together(20, () => run(`${name} repetida`));
    expect(paid(same)).toBe(1);
    expect(paid([await run(`${name} repetida`)])).toBe(0);
    expect((await usage(request)).totals.units).toBe(before + 6);

    // What fails is not paid, but it uses up a limit of attempts.
    const { attempts, refused: never } = (await usage(request)).totals;
    await limit(request, "run_attempts", attempts - never + 4);
    const failed = await together(12, (at) => run(`${name} falla ${at}`, "failed"));
    expect([paid(failed), refused(failed)]).toEqual([0, 8]);
    await page.goto("/usage?resultado=refused");
    await expect(section(page, "Intentos").getByRole("row").nth(1)).toContainText("Sin cupo");
  } finally {
    await limit(request, "run_attempts", null);
    await limit(request, "billable_units", null);
  }
});

test("a check of many lists counts once, and every month says each list a single time", async ({ page, request }) => {
  const work = await newCase(request, unique("Todas las listas de una vez"));
  const ran = await ask(request, { unit: unique("todas"), case_id: work, lists: 9 });
  test.skip(!ran, "only the sample servers run on demand");
  expect(ran?.attempt).toMatchObject({ outcome: "completed", units: 1, source_calls: 2 });
  expect(ran?.attempt?.sources).toHaveLength(9);
  await page.goto("/usage");
  await expect(section(page, "Intentos").getByRole("row").nth(1)).toContainText("Consulta desde un caso, 9 listas");

  // One where a list did not answer is worth nothing, and it did not fail either.
  await ask(request, { unit: unique("casi todas"), case_id: work, lists: 9, outcome: "partial" });
  await page.goto("/source-operations/organization_screening");
  await expect(section(page, "Últimas lecturas").getByRole("definition").first()).toHaveText("Incompleta");
  await page.goto("/usage");
  await expect(section(page, "Intentos").getByRole("row").nth(1)).toContainText("Incompleto");

  // What was saved before also says, in every source, which company it was about.
  await page.locator("main .chips").first().getByRole("link").nth(1).click();
  await expect(page).toHaveURL(/mes=/);
  await expect(section(page, "En qué se fueron las verificaciones").getByText("Lista OFAC SDN")).toHaveCount(1);
  await expect(section(page, "Intentos").getByRole("row").nth(1)).toContainText("Lista OFAC SDN y Lista del Consejo de Seguridad de la ONU");
  await expect(page.locator("main")).not.toContainText("company-candidate");
  await look(page);
});

test("only whoever runs the installation opens the pages of its sources", async ({ browser }) => {
  const viewer = await someone(browser, "Lectura");
  test.skip(!viewer, "this server has nobody who only reads");
  for (const path of ["/source-operations", "/source-operations/versiones", "/source-operations/buyer_discovery/pausar", "/meaning-review", "/usage"]) {
    expect((await viewer!.goto(path))?.status(), path).toBe(403);
    await expect(viewer!.getByRole("heading", { level: 1 })).toHaveText("No tienes acceso");
  }
});

test("an integration that repeats a request gets the first answer and decides nothing twice", async ({ request }) => {
  await limit(request, "run_attempts", null);
  const { items } = (await (await request.get("/v1/usage/budgets")).json()) as { items: Budget[] };
  const now = items.find((one) => one.budget_id === "budget:workspace:workspace:run_attempts");
  const once = key();
  const set = (amount: number, headers: Record<string, string> = { "Idempotency-Key": once }) =>
    request.post("/v1/usage/budgets", {
      headers,
      data: { expected_revision: now?.revision ?? null, scope: "workspace", metric: "run_attempts", limit: amount, reason: "Límite puesto por una integración." },
    });
  try {
    const first = await set(70_000);
    expect(first.status(), await first.text()).toBe(200);
    const saved = (await first.json()) as Budget;
    expect(await (await set(70_000)).json()).toEqual(saved);
    expect(await refusal(await set(60_000))).toEqual([409, "USAGE_OPERATION_MISMATCH"]);
    expect(await refusal(await set(60_000, { "Idempotency-Key": key() }))).toEqual([409, "USAGE_BUDGET_VERSION_CONFLICT"]);
    expect(await refusal(await set(60_000, {}))).toEqual([400, "IDEMPOTENCY_KEY_REQUIRED"]);
    const { items: versions } = (await (await request.get(`/v1/usage/budgets/${saved.budget_id}/history`)).json()) as { items: Budget[] };
    expect(versions.filter((one) => one.limit === 70_000 && one.revision >= saved.revision)).toHaveLength(1);
  } finally {
    await limit(request, "run_attempts", null);
  }
});

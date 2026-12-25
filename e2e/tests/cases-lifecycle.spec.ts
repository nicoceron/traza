/** Until when a case is kept, who may still open it and what the operator can hide. */
import { expect, test, type Page } from "@playwright/test";
import { now } from "../support/clock.js";
import { folder, open } from "../support/program.js";
import { day, marta, openCounterparty, person, press, said, section, unfold, unique } from "./cases.js";

test.describe.configure({ mode: "parallel" });

const idOf = (path: string) => path.split("/").at(-1) as string;
const row = (page: Page, title: string) => page.getByRole("row").filter({ hasText: title });

/** Nobody finds a case that is out of sight, wherever they look. */
async function outOfSight(page: Page, path: string, title: string) {
  const words = encodeURIComponent(title);
  for (const list of [`/cases?q=${words}`, `/cases?q=${idOf(path)}`, "/cases", `/review-queue?q=${words}`, "/drafts"]) {
    await page.goto(list);
    await expect(page.locator("main")).not.toContainText(title);
  }
  for (const tab of ["", "/evidencia", "/decision", "/historial"]) {
    expect((await page.goto(path + tab))?.status()).toBe(404);
    await expect(page.locator("body")).not.toContainText(title);
  }
  const id = idOf(path);
  // These repeat what was asked, so what must not be there is the way to the case.
  for (const search of [`/search?q=${words}`, `/search/opciones?q=${words}`, `/search/opciones?q=${id}`, `/v1/search?query=${words}`]) {
    const reply = await page.request.get(search);
    expect(reply.status(), search).toBe(200);
    const body = await reply.text();
    expect(body, search).not.toContain(`/cases/${id}`);
    expect(body, search).not.toContain(`"case_id":"${id}"`);
  }
  const library = await page.request.get("/v1/case-library", { params: { query: title } });
  expect(((await library.json()) as { items: unknown[] }).items).toEqual([]);
  for (const address of [`/v1/cases/${id}`, `/v1/workflows/${id}`, `/v1/workflows/${id}/history`, `/v1/workflows/${id}/readiness`]) {
    expect((await page.request.get(address)).status(), address).toBe(404);
  }
}

/** Changes access and date on the page of the case. */
async function keep(page: Page, path: string, access: "Abierto" | "Restringido", until: string | null, reason: string) {
  await page.goto(`/lifecycle/${idOf(path)}`);
  const form = section(page, "Acceso y fecha");
  await form.getByRole("radio", { name: access }).check();
  await form.getByLabel("Último día para abrirlo").fill(until ?? "");
  await form.getByLabel("Por qué lo cambias").fill(reason);
  await press(form, "Guardar acceso y fecha");
}

test("a restricted case disappears for everyone and is opened again from its record", async ({ page, browser }) => {
  const title = unique("Caso que se restringe");
  const path = await openCounterparty(page, title);
  await page.getByRole("link", { name: "Conservación" }).click();
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  await expect(page.locator("main")).toContainText("Está abierto y se conserva sin fecha de cierre");
  await expect(section(page, "Si alguien quisiera borrarlo")).toContainText("1 versión del caso");
  const form = section(page, "Acceso y fecha");
  await form.getByRole("radio", { name: "Restringido" }).check();
  await form.getByLabel("Por qué lo cambias").fill("corto");
  await press(form, "Guardar acceso y fecha");
  await expect(form.getByRole("alert")).toContainText("Escribe al menos 10 letras");
  await form.getByLabel("Por qué lo cambias").fill("La relación terminó y no debe consultarse.");
  await press(form, "Guardar acceso y fecha");
  await said(page, "El caso quedó restringido");
  await expect(page.locator("main")).toContainText("Nadie puede abrirlo, encontrarlo ni usar los enlaces");
  await outOfSight(page, path, title);

  // Someone else who manages conservation still finds it, and gives it back to everyone.
  const other = await marta(browser);
  await outOfSight(other, path, title);
  await other.goto(`/lifecycle?q=${encodeURIComponent(title)}`);
  await expect(row(other, title)).toContainText("Restringido");
  await row(other, title).getByRole("link", { name: title }).click();
  await expect(section(other, "Lo que ha cambiado")).toContainText("La relación terminó y no debe consultarse.");
  await keep(other, path, "Abierto", null, "La relación se reanudó este mes.");
  await said(other, "El caso quedó abierto y sin fecha");
  await other.getByRole("link", { name: "Abrir el caso" }).click();
  await expect(other.getByRole("heading", { level: 1, name: title })).toBeVisible();
  await page.goto(`/cases?q=${encodeURIComponent(title)}`);
  await expect(page.getByRole("link", { name: title })).toBeVisible();
});

test("a case stops being seen when its date passes, and a new date brings it back", async ({ page, browser }) => {
  const title = unique("Caso con fecha");
  const path = await openCounterparty(page, title);
  await keep(page, path, "Abierto", day(-1), "La política pide guardarlo poco tiempo.");
  await expect(page.getByRole("alert")).toContainText("Esa fecha ya pasó");
  await page.getByLabel("Último día para abrirlo").fill(day(0));
  await press(page, "Guardar acceso y fecha");
  await said(page, "El caso quedó abierto hasta el");
  expect((await page.goto(path))?.status()).toBe(200);
  await expect(section(page, "El caso")).toContainText("hasta el");

  // The day passes. An instant in the past is the same as having waited.
  const address = `/v1/lifecycle/cases/${idOf(path)}`;
  const { version } = (await (await page.request.get(address)).json()) as { version: number };
  const passed = await page.request.post(address, {
    headers: { "Idempotency-Key": `pasa-${idOf(path)}` },
    data: { expected_version: version, access: "active", retain_until: new Date(now().getTime() - 1000).toISOString(), reason: "Pasó el día elegido." },
  });
  expect(passed.status(), await passed.text()).toBe(200);
  const other = await marta(browser);
  await outOfSight(other, path, title);
  await other.goto(`/lifecycle?estado=vencidos&q=${encodeURIComponent(title)}`);
  await expect(row(other, title)).toContainText("ya pasó");
  await expect(row(other, title)).toContainText("Cerrado por fecha");
  await keep(other, path, "Abierto", day(400), "La auditoría pidió guardarlo otro año.");
  await said(other, "El caso quedó abierto hasta el");
  expect((await page.goto(path))?.status()).toBe(200);
});

test("changing only the access keeps the exact instant of the date", async ({ page }) => {
  const path = await openCounterparty(page, unique("Caso con hora exacta"));
  const address = `/v1/lifecycle/cases/${idOf(path)}`;
  const instant = `${day(60)}T15:30:00Z`;
  const saved = await page.request.post(address, {
    headers: { "Idempotency-Key": `hora-${idOf(path)}` },
    data: { expected_version: 0, access: "active", retain_until: instant, reason: "La fecha viene de un contrato." },
  });
  expect(saved.status(), await saved.text()).toBe(200);
  await page.goto(`/lifecycle/${idOf(path)}`);
  await page.getByRole("radio", { name: "Restringido" }).check();
  await page.getByLabel("Por qué lo cambias").fill("Se revisa quién puede verlo.");
  await press(page, "Guardar acceso y fecha");
  await said(page, "El caso quedó restringido");
  expect(await (await page.request.get(address)).json()).toMatchObject({ version: 2, access: "restricted", retain_until: instant });
});

test("two people changing the same record do not overwrite each other", async ({ page, browser }) => {
  const path = await openCounterparty(page, unique("Caso que cambian dos"));
  const other = await marta(browser);
  await other.goto(`/lifecycle/${idOf(path)}`);
  await keep(page, path, "Abierto", day(30), "Se conserva un mes más por el contrato.");
  await said(page, "El caso quedó abierto hasta el");
  await other.getByRole("radio", { name: "Restringido" }).check();
  await other.getByLabel("Por qué lo cambias").fill("Pidieron cerrarlo desde gerencia.");
  await press(other, "Guardar acceso y fecha");
  await expect(other.getByRole("alert")).toContainText("Otra persona cambió la conservación de este caso");
  await expect(other.getByLabel("Por qué lo cambias")).toHaveValue("Pidieron cerrarlo desde gerencia.");
  expect((await page.goto(path))?.status()).toBe(200);
});

test("an order to keep a case stands until someone lifts it", async ({ page, browser }) => {
  const title = unique("Caso con orden");
  const path = await openCounterparty(page, title);
  await page.goto(`/lifecycle/${idOf(path)}`);
  await press(page, "Ordenar que se conserve");
  const ask = page.getByRole("dialog");
  await ask.getByLabel("Por qué no se puede borrar").fill("Hay una reclamación en curso.");
  await press(ask, "Ordenar que se conserve");
  await said(page, "Quedó la orden de conservar el caso");
  await expect(section(page, "Órdenes de conservar")).toContainText("Hay una reclamación en curso.");
  await expect(section(page, "Si alguien quisiera borrarlo")).toContainText("orden de conservar");

  const other = await marta(browser);
  await other.goto(`/lifecycle?estado=con_orden&q=${encodeURIComponent(title)}`);
  await expect(row(other, title)).toContainText("1 activa");
  await row(other, title).getByRole("link", { name: title }).click();
  await press(section(other, "Órdenes de conservar"), "Levantar");
  const lift = other.getByRole("dialog");
  await expect(lift).toContainText("Es la única orden activa");
  await lift.getByLabel("Por qué ya no hace falta").fill("La reclamación se cerró sin pago.");
  await press(lift, "Levantar la orden");
  await said(other, "Se levantó la orden");
  await expect(section(other, "Órdenes de conservar")).toContainText("Este caso no tiene órdenes activas");
  await expect(await unfold(other, "1 orden levantada")).toContainText("Marta Ríos");
});

test("repeating a change to a record, or losing its answer, does it once", async ({ page }) => {
  const path = await openCounterparty(page, unique("Caso con respuesta perdida"));
  const address = `/v1/lifecycle/cases/${idOf(path)}`;
  const key = `orden-${idOf(path)}`;
  const order = (reason: string) =>
    page.request.post(`${address}/holds`, { headers: { "Idempotency-Key": key }, data: { expected_version: 0, reason } });
  const answers = await Promise.all([1, 2, 3].map(() => order("Hay una reclamación en curso.")));
  const bodies = await Promise.all(answers.map(async (reply) => (expect(reply.status(), await reply.text()).toBe(200), reply.json())));
  expect(bodies[1]).toEqual(bodies[0]);
  expect(bodies[2]).toEqual(bodies[0]);
  const { holds, version } = (await (await page.request.get(address)).json()) as { holds: unknown[]; version: number };
  expect([holds.length, version]).toEqual([1, 1]);
  expect(await (await page.request.get(`/v1/lifecycle/operations/${key}`)).json()).toEqual(bodies[0]);
  const reused = await order("Otra razón para la misma clave.");
  expect(reused.status()).toBe(409);
  expect(await reused.json()).toMatchObject({ error: { code: "LIFECYCLE_KEY_CONFLICT" } });
  const plan = (await (await page.request.get(`${address}/retention-plan`)).json()) as { blockers: string[]; physical_deletion_enabled: boolean };
  expect(plan.blockers).toEqual(["RETENTION_DEADLINE_NOT_SET", "ACTIVE_HOLD", "CASE_ACCESS_NOT_RESTRICTED"]);
  expect(plan.physical_deletion_enabled).toBe(false);
});

test("someone who only prepares cases cannot change how they are kept", async ({ page, browser }) => {
  const ana = await person(browser, "usr_ana");
  test.skip(!ana, "this server has no analyst");
  const path = await openCounterparty(page, unique("Caso de la analista"));
  await ana!.goto(path);
  await expect(ana!.getByRole("link", { name: "Conservación" })).toHaveCount(0);
  expect((await ana!.goto(`/lifecycle/${idOf(path)}`))?.status()).toBe(403);
  await expect(ana!.locator("main")).toContainText("Tu rol no permite esta acción");
  const refused = await ana!.request.post(`/v1/lifecycle/cases/${idOf(path)}`, {
    headers: { "Idempotency-Key": `ana-${idOf(path)}` },
    data: { expected_version: 0, access: "restricted", retain_until: null, reason: "No debería poder hacerlo." },
  });
  expect(refused.status()).toBe(403);
});

test("the operator hides a case completely and brings it back as it was", async ({ page, browser }) => {
  const title = unique("Caso que se oculta");
  const path = await openCounterparty(page, title);
  const before = await (await page.request.get(`/v1/workflows/${idOf(path)}`)).json();
  const record = `/lifecycle/${idOf(path)}`;
  const other = await marta(browser);
  await other.goto(record);
  await page.goto(record);
  const hide = await unfold(page, "Ocultar este caso");
  await hide.getByLabel("Motivo").selectOption({ label: "Se creó con datos de prueba" });
  await press(hide, "Ocultar el caso");
  await said(page, "El caso quedó oculto");
  await outOfSight(page, path, title);

  // Another operator was looking at the page from before, so their order is refused.
  const late = await unfold(other, "Ocultar este caso");
  await late.getByLabel("Motivo").selectOption({ label: "Se creó con datos de prueba" });
  await press(late, "Ocultar el caso");
  await expect(late.getByRole("alert")).toContainText("Alguien ocultó o mostró este caso");

  const reviewer = await person(browser, "usr_ramiro");
  if (reviewer) {
    await reviewer.goto(`/lifecycle?q=${encodeURIComponent(title)}`);
    await expect(reviewer.locator("main")).toContainText("Ningún caso coincide");
    expect((await reviewer.goto(record))?.status()).toBe(404);
    await expect(reviewer.locator("body")).not.toContainText(title);
  }

  await other.goto(`/lifecycle?estado=ocultos&q=${encodeURIComponent(title)}`);
  await expect(row(other, title)).toContainText("Oculto");
  await other.goto(record);
  await other.getByLabel("Motivo").selectOption({ label: "Se ocultó por error" });
  await press(other, "Volver a mostrar el caso");
  await said(other, "El caso vuelve a verse como estaba");
  expect(await (await page.request.get(`/v1/workflows/${idOf(path)}`)).json()).toEqual(before);
});

test("closing the workspace says what ends, hides every case and can be undone on this computer", async ({ browser }) => {
  // Closing hides every case, so the workspace is one that nobody else is using.
  const home = await folder();
  const traza = await open(home.path, ["demo"]);
  const context = await browser.newContext({ baseURL: traza.origin });
  const page = await context.newPage();
  const title = unique("Caso de un espacio que cierra");
  const path = await openCounterparty(page, title);
  await page.getByLabel("Agregar una nota").fill("Una nota que nadie alcanzó a guardar.");
  await expect(page.getByText("Solo tú ves este borrador")).toBeVisible();
  await page.goto("/lifecycle");
  await page.getByRole("link", { name: "cerrar el espacio" }).click();
  await expect(section(page, "Lo que termina")).toContainText("personas pierden el acceso");
  await expect(section(page, "Lo que termina")).toContainText("1 texto sin guardar se borra");
  const workspace = ((await page.locator("main .lead strong").textContent()) ?? "").trim();
  await page.getByLabel(/Escribe «.*» para confirmar/).fill("Otro nombre");
  await page.getByLabel("Por qué lo cierras").fill("La empresa deja de usar Traza.");
  await press(page, "Cerrar el espacio");
  await expect(page.getByRole("alert")).toContainText("Escribe el nombre del espacio tal como aparece");
  await page.getByLabel(/Escribe «.*» para confirmar/).fill(workspace);
  await press(page, "Cerrar el espacio");
  await expect(page.getByRole("heading", { name: "El espacio está cerrado" })).toBeVisible();
  await outOfSight(page, path, title);
  await page.goto("/cases");
  await expect(page.locator("main")).toContainText("Este espacio está cerrado");
  await page.getByRole("link", { name: "Ver cómo abrirlo de nuevo" }).click();
  await page.getByLabel("Por qué lo vuelves a abrir").fill("Se cerró por una prueba.");
  await press(page, "Volver a abrir el espacio");
  await said(page, "El espacio está abierto de nuevo");
  await expect(page.getByRole("link", { name: title })).toBeVisible();
  await context.close();
  await traza.stop();
  await home.remove();
});

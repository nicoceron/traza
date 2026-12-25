/** What someone leaves half-written is still there when they come back, and only for them. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { day, marta, openCounterparty, openShortlist, press, said, savePurchases, section, unfold, unique } from "./cases.js";

test.describe.configure({ mode: "parallel" });

const idOf = (path: string) => path.split("/").at(-1) as string;
const why = (page: Page) => page.getByRole("textbox", { name: "Por qué (opcional)" });
const offer = (root: Page | Locator) => root.getByRole("group", { name: "Texto sin guardar" });
const kept = (root: Page | Locator) => root.getByText("Solo tú ves este borrador, guardado a las");
const left = (page: Page) => page.locator(".note").filter({ hasText: "Dejaste algo sin guardar en este caso" });

/** Starts a decision and waits until its text is safe. */
async function start(page: Page, path: string, reason: string) {
  await page.goto(`${path}/decision`);
  await page.getByRole("radio", { name: "Falta información" }).check();
  await why(page).fill(reason);
  await expect(kept(page)).toBeVisible();
}

/** The address of the draft of a case, read from the page that offers it. */
async function draftOf(page: Page, path: string): Promise<string> {
  await page.goto(`${path}/decision`);
  return (await offer(page).getByRole("link", { name: "Leerlo aparte" }).getAttribute("href")) as string;
}

test("a half-written decision waits in the case until it is saved", async ({ page }) => {
  const title = unique("Decisión a medias");
  const path = await openCounterparty(page, title);
  await start(page, path, "Falta el certificado de existencia de este mes.");

  await page.goto("/cases");
  await page.getByRole("link", { name: "Ver tus textos sin guardar" }).click();
  const mine = page.getByRole("listitem").filter({ hasText: title });
  await expect(mine).toContainText("La decisión");
  await mine.getByRole("link", { name: title }).click();
  await expect(page.locator("main")).toContainText("Falta el certificado de existencia de este mes.");
  await expect(page.locator("main")).toContainText("Falta información");
  await page.getByRole("link", { name: "Abrir el caso" }).click();

  await left(page).getByRole("link", { name: "La decisión" }).click();
  await expect(page.getByText("Recuperaste lo que habías escrito. Todavía falta guardarlo.").first()).toBeVisible();
  await expect(why(page)).toHaveValue("Falta el certificado de existencia de este mes.");
  await expect(page.getByRole("radio", { name: "Falta información" })).toBeChecked();
  await press(page, "Guardar decisión");
  await said(page, "Decisión guardada");
  await expect(offer(page)).toHaveCount(0);
  await page.goto(path);
  await expect(section(page, "El caso")).toContainText("Falta información");
  await expect(left(page)).toHaveCount(0);
  await page.goto("/drafts");
  await expect(page.locator("main")).not.toContainText(title);
});

test("the last words are kept when someone leaves without waiting", async ({ page }) => {
  const path = await openCounterparty(page, unique("Salida con prisa"));
  await page.goto(`${path}/decision`);
  await why(page).fill("Me llaman a otra reunión");
  await page.getByRole("link", { name: "Resumen", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Lo que sigue" })).toBeVisible();
  await page.goto(`${path}/decision`);
  await press(offer(page), "Recuperar lo que escribí");
  await expect(why(page)).toHaveValue("Me llaman a otra reunión");
});

test("added rows come back, and what is discarded does not", async ({ page }) => {
  const path = await openCounterparty(page, unique("Alternativas a medias"));
  await page.goto(`${path}/decision`);
  for (const [index, name] of ["Papelería del barrio", "Compra directa"].entries()) {
    await press(page, "Agregar alternativa");
    await page.getByLabel("Alternativa", { exact: true }).nth(index).fill(name);
    await page.getByLabel("Por qué no").nth(index).fill(`No alcanza para la opción ${index + 1}`);
  }
  await expect(kept(page)).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Alternativa", { exact: true })).toHaveCount(0);
  await press(offer(page), "Recuperar lo que escribí");
  await expect(page.getByLabel("Alternativa", { exact: true })).toHaveCount(2);
  await expect(page.getByLabel("Alternativa", { exact: true }).nth(1)).toHaveValue("Compra directa");
  await expect(page.getByLabel("Por qué no").nth(0)).toHaveValue("No alcanza para la opción 1");
  await page.reload();
  await press(offer(page), "Descartarlo");
  await expect(offer(page)).toHaveCount(0);
  await page.goto(path);
  await expect(left(page)).toHaveCount(0);
});

test("a second window never replaces the text of the first without asking", async ({ page, context }) => {
  const path = await openCounterparty(page, unique("Dos ventanas"));
  const second = await context.newPage();
  await second.goto(`${path}/decision`);
  await start(page, path, "Texto de la primera ventana");
  await why(second).fill("Texto de la segunda ventana");
  await expect(second.getByText("Hay otro texto sin guardar en este formulario").first()).toBeVisible();
  await expect(offer(second)).toBeVisible();
  await press(offer(second), "Descartarlo");
  await expect(kept(second)).toBeVisible();
  await page.goto(`${path}/decision`);
  await press(offer(page), "Recuperar lo que escribí");
  await expect(why(page)).toHaveValue("Texto de la segunda ventana");
});

test("someone else changes the case first, and neither person loses anything", async ({ page, browser }) => {
  const path = await openCounterparty(page, unique("Dos personas a la vez"));
  await page.goto(`${path}/decision`);
  await page.getByRole("radio", { name: "Falta información" }).check();
  await why(page).fill("Falta el RUT actualizado.");

  const other = await marta(browser);
  await other.goto(`${path}/tareas`);
  await other.getByLabel("Qué hay que hacer").fill("Pedir el RUT actualizado");
  await press(other, "Agregar tarea");
  await said(other, "Tarea agregada");

  await press(page, "Guardar decisión");
  await expect(page.getByRole("alert")).toContainText("cambió");
  await press(page, "Abrirlo de nuevo con lo que escribí");
  await expect(why(page)).toHaveValue("Falta el RUT actualizado.");
  await expect(page.getByRole("radio", { name: "Falta información" })).toBeChecked();
  await press(page, "Guardar decisión");
  await said(page, "Decisión guardada");
  await page.goto(`${path}/tareas`);
  await expect(page.locator("main")).toContainText("Pedir el RUT actualizado");
  await page.goto(path);
  await expect(section(page, "El caso")).toContainText("Falta información");
  await expect(left(page)).toHaveCount(0);
});

test("nobody else sees what someone is writing, not even in the same case", async ({ page, browser }) => {
  const title = unique("Texto privado");
  const path = await openCounterparty(page, title);
  await start(page, path, "Sospecho de la dirección que reportan.");
  const draft = await draftOf(page, path);

  const other = await marta(browser);
  expect((await other.goto(draft))?.status()).toBe(404);
  await expect(other.locator("body")).not.toContainText("Sospecho");
  expect((await other.request.get(`/v1${draft}`)).status()).toBe(404);
  expect(await (await other.request.get("/v1/drafts?limit=50")).text()).not.toContain(title);
  await other.goto("/drafts");
  await expect(other.locator("main")).not.toContainText(title);
  for (const tab of ["", "/decision"]) {
    await other.goto(path + tab);
    await expect(left(other)).toHaveCount(0);
    await expect(offer(other)).toHaveCount(0);
  }
  const mine = (await (await page.request.get("/v1/drafts?limit=50")).json()) as { items: { label: string }[] };
  expect(mine.items.map((item) => item.label)).toContain(title);
});

test("a restricted case hides its drafts too", async ({ page, browser }) => {
  const title = unique("Borrador de un caso restringido");
  const path = await openCounterparty(page, title);
  await start(page, path, "Texto que espera a que el caso vuelva.");
  const draft = await draftOf(page, path);

  const other = await marta(browser);
  await other.goto(`/lifecycle/${idOf(path)}`);
  const form = section(other, "Acceso y fecha");
  await form.getByRole("radio", { name: "Restringido" }).check();
  await form.getByLabel("Por qué lo cambias").fill("Se investiga un posible conflicto de interés.");
  await press(form, "Guardar acceso y fecha");
  await said(other, "El caso quedó restringido");

  await page.goto("/drafts");
  await expect(page.locator("main")).not.toContainText(title);
  expect((await page.goto(draft))?.status()).toBe(404);
  await expect(page.locator("body")).not.toContainText("Texto que espera");
  expect((await page.request.get(`/v1${draft}`)).status()).toBe(404);
  expect(await (await page.request.get("/v1/drafts?limit=50")).text()).not.toContain(title);
});

test("a new case and a new analysis are picked up where they were left", async ({ page }) => {
  const title = unique("Caso que nunca abrí");
  // Each product has its own text, so what another run left does not get in the way.
  const product = encodeURIComponent(unique("papelería"));
  await page.goto(`/cases/nuevo?tipo=market&mercado=${product}&familia=44`);
  await page.getByLabel("Título").fill(title);
  await expect(kept(page)).toBeVisible();
  await page.goto("/drafts");
  const mine = page.getByRole("listitem").filter({ hasText: title });
  await expect(mine).toContainText("Todavía no es un caso");
  await mine.getByRole("link", { name: title }).click();
  await page.getByRole("link", { name: "Volver al formulario" }).click();
  await expect(page.getByLabel("Título")).toHaveValue(title);
  await page.goto("/cases/nuevo?tipo=market&mercado=mobiliario&familia=56");
  await expect(offer(page)).toHaveCount(0);

  const { path } = await savePurchases(page.request, unique("Compras sin analizar"));
  await page.goto(`${path}/opportunity`);
  await page.getByLabel("Qué quieres decidir").fill("¿Vale la pena presentarnos a estas entidades?");
  await expect(kept(page)).toBeVisible();
  await page.reload();
  await press(offer(page), "Recuperar lo que escribí");
  await expect(page.getByLabel("Qué quieres decidir")).toHaveValue("¿Vale la pena presentarnos a estas entidades?");
});

test("when the form is gone its text can still be read, and deleted", async ({ page, browser }) => {
  const title = unique("Formulario que desaparece");
  const path = await openCounterparty(page, title);
  await page.goto(`${path}/tareas`);
  await page.getByLabel("Qué hay que hacer").fill("Llamar al revisor fiscal");
  await press(page, "Agregar tarea");
  await said(page, "Tarea agregada");
  const closing = await unfold(page, "Cerrar esta tarea");
  await closing.getByLabel("Qué lo demuestra").fill("Me contestó el lunes que envía la certificación.");
  await expect(kept(closing)).toBeVisible();

  const other = await marta(browser);
  await other.goto(`${path}/tareas`);
  const first = await unfold(other, "Cerrar esta tarea");
  await first.getByLabel("Qué lo demuestra").fill("Radicado 1234.");
  await press(first, "Cerrar tarea");
  await said(other, "Tarea cerrada");

  await page.goto(path);
  await left(page).getByRole("link", { name: "El cierre de Llamar al revisor fiscal" }).click();
  await expect(page.getByText("Ese formulario ya no está en su página")).toBeVisible();
  await page.getByRole("link", { name: title }).click();
  await expect(page.locator("main")).toContainText("Me contestó el lunes que envía la certificación.");
  await press(page, "Borrar este texto");
  await press(page.getByRole("dialog"), "Borrar el texto");
  await said(page, "Texto borrado");
  await expect(page.locator("main")).not.toContainText(title);
  await page.goto(path);
  await expect(left(page)).toHaveCount(0);
});

test("a note, a scope and a plan are kept apart in the same case", async ({ page }) => {
  const path = await openShortlist(page, unique("Tres textos a medias"));
  await page.getByLabel("Agregar una nota").fill("Hablé con la bodega.");
  await expect(kept(page)).toBeVisible();
  await page.goto(`${path}/tareas`);
  await page.getByLabel("Qué hay que hacer").fill("Pedir la cotización");
  await page.getByLabel("Fecha límite").fill(day(5));
  await expect(kept(page)).toBeVisible();
  await page.goto(path);
  await expect(left(page).getByRole("listitem")).toHaveCount(2);
  await left(page).getByRole("link", { name: "Una nota" }).click();
  await expect(page.getByLabel("Agregar una nota")).toHaveValue("Hablé con la bodega.");
  await press(page, "Guardar nota");
  await said(page, "Nota");
  await expect(left(page).getByRole("listitem")).toHaveCount(1);
  await left(page).getByRole("link", { name: "Una tarea nueva" }).click();
  await expect(page.getByLabel("Fecha límite")).toHaveValue(day(5));
  await press(page, "Agregar tarea");
  await said(page, "Tarea agregada");
  await page.goto(path);
  await expect(left(page)).toHaveCount(0);
});

test("a form that cannot be kept asks before it is lost", async ({ page }) => {
  await page.goto("/policies/nueva");
  await page.getByLabel("Nombre").fill("Política a medias");
  const asked = page.waitForEvent("dialog");
  const leaving = page.getByRole("link", { name: "Casos", exact: true }).first().click();
  const dialog = await asked;
  expect(dialog.type()).toBe("beforeunload");
  await dialog.dismiss();
  await leaving.catch(() => undefined);
  await expect(page.getByLabel("Nombre")).toHaveValue("Política a medias");
});

test("the API keeps, repeats, refuses and forgets drafts as its contract says", async ({ page, browser }) => {
  const path = await openCounterparty(page, unique("Borrador por la API"));
  const case_id = idOf(path);
  await start(page, path, "Para conocer el identificador.");
  const draft = await draftOf(page, path);
  const address = `/v1${draft}`;
  const kept = await page.request.get(address);
  expect(kept.status()).toBe(200);
  const record = await kept.json();
  expect(record.schema_version).toBe("workspace-draft/1");
  expect(record.target).toMatchObject({ kind: "case_revision", form: "workflow", case_id });

  const post = (url: string, key: string, data: object, who = page) =>
    who.request.post(url, { headers: { "Idempotency-Key": key }, data });
  const code = async (reply: { json(): Promise<{ error: { code: string } }> }) => (await reply.json()).error.code;
  const key = unique("borrador").replaceAll(" ", "-");
  const save = { target: record.target, expected_version: record.version, base_revision: 1, payload: { title: "Otro texto", content: { nota: "x" } } };

  expect(await code(await post(address, `${key}-a`, { ...save, expected_version: 99 }))).toBe("DRAFT_VERSION_CONFLICT");
  expect(await code(await post(address, `${key}-b`, { ...save, base_revision: 7 }))).toBe("DRAFT_BASE_REVISION_INVALID");
  expect(await code(await post(address.replace(/.$/, (last) => (last === "0" ? "1" : "0")), `${key}-c`, save))).toBe("DRAFT_ID_MISMATCH");
  expect(await code(await post("/v1/drafts/otro", `${key}-d`, save))).toBe("DRAFT_ID_INVALID");

  const saved = await post(address, key, save);
  expect(saved.status(), await saved.text()).toBe(200);
  const receipt = await saved.json();
  expect(receipt).toMatchObject({ action: "save", version: record.version + 1, schema_version: "workspace-draft-receipt/1" });
  // A lost answer is asked again and says the same, without writing twice.
  expect(await (await post(address, key, save)).json()).toEqual(receipt);
  expect((await (await page.request.get(address)).json()).version).toBe(receipt.version);
  expect(await code(await post(address, key, { ...save, payload: { title: "Distinto", content: {} } }))).toBe("DRAFT_OPERATION_MISMATCH");
  const other = await marta(browser);
  expect(await code(await post(address, key, save, other))).toBe("DRAFT_OPERATION_MISMATCH");

  const gone = await post(`${address}/discard`, `${key}-z`, { expected_version: receipt.version });
  expect(gone.status(), await gone.text()).toBe(200);
  expect(await gone.json()).toMatchObject({ action: "discard", expires_at: null });
  expect((await page.request.get(address)).status()).toBe(404);
  expect(await (await post(`${address}/discard`, `${key}-z`, { expected_version: receipt.version })).json()).toEqual(await gone.json());
  expect(await code(await post(`${address}/discard`, `${key}-y`, { expected_version: receipt.version }))).toBe("DRAFT_NOT_FOUND");
});

/** Opening Traza from a terminal, choosing where its data comes from, keeping copies and closing it. */
import { expect, test, type Page } from "@playwright/test";
import { createServer, type AddressInfo } from "node:net";
import { once } from "node:events";
import { mkdir, readdir, readFile, stat, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { folder, open, run, type Program } from "../support/program.js";
import { button, look } from "./access.steps.js";

let place: Awaited<ReturnType<typeof folder>>;
let traza: Program | undefined;

test.beforeEach(async () => {
  test.setTimeout(600_000);
  place = await folder();
});
test.afterEach(async () => {
  await traza?.stop();
  traza = undefined;
  await place.remove();
});

const start = async (args: string[] = [], settings: Record<string, string> = {}) =>
  (traza = await open(place.path, ["--puerto", "0", ...args], settings));
const status = (page: Page, text: string) => page.getByRole("banner").getByText(text, { exact: true });

async function choose(page: Page, name: string) {
  await page.goto(`${traza?.origin}/datos`);
  await page.getByRole("radio", { name: new RegExp(`^${name}`) }).check();
  await button(page, "Usar estos datos").click();
  await expect(status(page, name)).toBeVisible();
}

/** Names the workspace, which is something of the person that has to survive. */
async function call(page: Page, name: string) {
  await page.goto(`${traza?.origin}/team`);
  await page.getByText("Cambiar el nombre").click();
  await page.getByLabel("Nombre del espacio").fill(name);
  await button(page, "Guardar el nombre").click();
  await expect(page.getByText("Nombre del espacio guardado")).toBeVisible();
  await named(page, name);
}

async function named(page: Page, name: string) {
  await page.goto(`${traza?.origin}/team`);
  await expect(page.getByRole("main").getByText(name, { exact: true })).toBeVisible();
}

test("se abre sin configurar nada, se cierra desde una página y conserva lo guardado", async ({ page }) => {
  const { origin } = await start();
  await page.goto(origin);
  await expect(page.getByRole("main")).toBeVisible();
  await call(page, "Papelería del Norte");

  const again = await run(place.path, ["--sin-navegador"]);
  expect(again).toMatchObject({ code: 0, out: `Traza ya está abierta en ${origin}` });

  await page.goto(`${origin}/ajustes`);
  await expect(page.getByText(place.path)).toBeVisible();
  await button(page, "Apagar Traza").click();
  await page.getByRole("dialog").getByRole("button", { name: "Apagar", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Traza se apagó" })).toBeVisible();
  expect(await traza?.ended).toBe(0);

  await start();
  await named(page, "Papelería del Norte");
});

test("la primera página pregunta con qué datos empezar y desde un teléfono se llega a todo", async ({ page }) => {
  const { origin } = await start();
  await page.goto(origin);
  await expect(page.getByRole("heading", { name: "Elige con qué datos empezar" })).toBeVisible();
  await look(page);
  await button(page, "Ver con ejemplos").click();
  await expect(status(page, "Datos de ejemplo")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "¿Qué quieres averiguar?" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Elige con qué datos empezar" })).toHaveCount(0);

  await page.setViewportSize({ width: 375, height: 812 });
  const bar = page.getByRole("navigation", { name: "Principal" });
  await expect(bar.getByRole("link", { name: "Casos" })).toHaveCount(0);
  await bar.getByText("Más", { exact: true }).click();
  await bar.getByRole("link", { name: "Casos" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Casos" })).toBeVisible();
  await bar.getByText("Más", { exact: true }).click();
  await expect(bar.getByRole("link", { name: "Casos" })).toHaveAttribute("aria-current", "page");
});

test("los datos de ejemplo se ponen y se quitan, y nunca se mezclan con los reales", async ({ page }) => {
  const { origin } = await start();
  const table = `${origin}/sources/jbjy-vk9h`;
  await page.goto(origin);
  await expect(status(page, "Sin datos")).toBeVisible();
  await choose(page, "Datos de ejemplo");
  await look(page);
  expect(await readdir(join(place.path, "lake"))).not.toHaveLength(0);
  await choose(page, "Datos en vivo");
  expect(await readdir(join(place.path, "lake"))).toHaveLength(0);
  await page.goto(table);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("SECOP II - Contratos Electrónicos");
});

test("las copias completas solo se abren desde la terminal", async ({ page }) => {
  const { origin } = await start();
  await page.goto(`${origin}/datos`);
  await expect(page.getByRole("radio", { name: "Datos completos" })).toHaveCount(0);
  await expect(page.getByText("Están cerradas, y ninguna página puede abrirlas")).toBeVisible();
  const forced = await page.request.post(`${origin}/datos`, {
    form: { modo: "completos" },
    headers: { "sec-fetch-site": "same-origin", "x-traza": "1" },
  });
  expect(forced.status()).toBe(403);

  // Traza is told from another window of the terminal while it is open.
  expect((await run(place.path, ["datos"])).out).toContain("Sin datos");
  expect((await run(place.path, ["datos", "completos"])).out).toContain("Datos completos");
  await expect(async () => {
    await page.goto(`${origin}/datos`);
    await expect(status(page, "Datos completos")).toBeVisible({ timeout: 500 });
  }).toPass({ timeout: 20_000 });
  expect((await run(place.path, ["datos", "apagados"])).code).toBe(0);
});

test("una copia devuelve el espacio como estaba y no borra lo de después", async ({ page }) => {
  await start();
  await call(page, "Antes de la copia");
  const file = join(place.path, "mia.zip");
  const saved = await run(place.path, ["copia", file]);
  expect(saved.out).toContain(`Copia guardada en ${file}`);
  expect(await run(place.path, ["copia", file])).toMatchObject({ code: 1 });
  await call(page, "Después de la copia");

  expect((await run(place.path, ["recuperar", file])).err).toContain("Traza está abierta con esa carpeta");
  await traza?.stop();
  const back = await run(place.path, ["recuperar", file]);
  expect(back.out).toContain("Volviste a la copia del");
  const before = /quedó en (.+)$/m.exec(back.out)?.[1] ?? "";
  expect(await readdir(before)).toEqual(expect.arrayContaining(["app.sqlite", "pepper"]));

  await start();
  await named(page, "Antes de la copia");
});

test("cada día queda una copia sin pedirla", async ({ page }) => {
  await start();
  await call(page, "Lo de hoy");
  await traza?.stop();
  // Opening it again is enough, because the copy is older than what was saved.
  const again = Date.now();
  await start();
  const copies = join(place.path, "copias");
  const fresh = async () => {
    const names = (await readdir(copies)).filter((name) => /^traza-[\d-]{10}\.zip$/.test(name));
    const times = await Promise.all(names.map(async (name) => (await stat(join(copies, name))).mtimeMs));
    return names.find((_, at) => times[at] > again);
  };
  await expect.poll(fresh).toBeTruthy();
  await call(page, "Un error de la tarde");
  await traza?.stop();
  expect((await run(place.path, ["recuperar", join(copies, (await fresh()) ?? "")])).code).toBe(0);
  await start();
  await named(page, "Lo de hoy");
});

test("una copia dañada se rechaza y no toca nada", async ({ page }) => {
  await start();
  await call(page, "Intacta");
  await traza?.stop();
  const file = join(place.path, "mia.zip");
  await run(place.path, ["copia", file]);
  const bytes = await readFile(file);
  const middle = Math.floor(bytes.length / 2);
  bytes.fill(0, middle, middle + 400);
  await writeFile(file, bytes);
  expect(await run(place.path, ["recuperar", file])).toMatchObject({
    code: 1,
    err: "Ese archivo no es una copia de Traza o está incompleto.",
  });
  await writeFile(file, "hola");
  expect((await run(place.path, ["recuperar", file])).code).toBe(1);
  await start();
  await named(page, "Intacta");
});

test("si alguien cambia el historial desde afuera, se nota", async ({ page }) => {
  await start();
  await call(page, "Uno");
  await call(page, "Dos");
  expect((await run(place.path, ["revisar"])).out).toContain("Todo está completo");
  const db = new DatabaseSync(join(place.path, "app.sqlite"), { timeout: 10_000 });
  db.exec("DROP TRIGGER IF EXISTS audit_event_no_update");
  db.exec(`UPDATE audit_audit_event SET payload_json = replace(payload_json, 'Uno', 'Otro')`);
  db.close();
  const found = await run(place.path, ["revisar"]);
  expect(found.code).toBe(1);
  expect(found.err).toContain("Alguien cambió el historial");
});

test("si otro programa usa el puerto, Traza lo dice o busca el siguiente", async () => {
  const other = createServer().listen(0, "::1");
  await once(other, "listening");
  const { port } = other.address() as AddressInfo;
  expect(await run(place.path, ["--puerto", String(port), "--sin-navegador"])).toMatchObject({
    code: 1,
    err: `Otro programa usa el puerto ${port}. Elige otro con --puerto.`,
  });
  other.close();

  // Without a port, two workspaces open side by side.
  const places = [place.path, join(place.path, "otro")];
  const both = await Promise.all(places.map((path) => open(path, [])));
  try {
    const ports = both.map(({ origin }) => Number(new URL(origin).port));
    expect(new Set(ports).size).toBe(2);
    for (const found of ports) expect(found >= 3000 && found <= 3010).toBe(true);
  } finally {
    await Promise.all(both.map((one) => one.stop()));
  }
});

test("la demostración vive aparte del espacio de trabajo", async ({ page }) => {
  await mkdir(join(place.path, "demostracion"), { recursive: true });
  const { origin } = await start(["demo"]);
  await page.goto(`${origin}/datos`);
  await expect(status(page, "Datos de ejemplo")).toBeVisible();
  await expect(page.getByText("Esta es la demostración")).toBeVisible();
  expect(await readdir(place.path)).toEqual(["demostracion"]);
  await page.goto(`${origin}/team`);
  await expect(page.getByRole("heading", { name: "Marta Ríos" })).toBeVisible();
});

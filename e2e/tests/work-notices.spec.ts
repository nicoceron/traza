/** Messages to other programs: signed, tried again when nobody takes them, and gone when the notice is retired. */
import { createHmac } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { listen, type Asked } from "../support/server.js";
import { accessible, fits } from "./market.js";
import { decide, idOf, openCase, pathOf, person, press, said, section, title, unfold, unique } from "./work.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

/** A program of the company that waits for messages. `answers` is what it says to the next ones. */
async function receiver(answers = 204) {
  const got: Asked[] = [];
  const program = { got, answers, address: "", close: async () => {} };
  const { origin, close } = await listen((asked, response) => {
    got.push(asked);
    response.writeHead(program.answers).end();
  });
  return Object.assign(program, { address: `${origin}/traza?clave=muy-secreta`, close });
}

/** What the libraries of Standard Webhooks check before they trust a message. */
function signature(secret: string, { headers, body }: Asked): string {
  const key = Buffer.from(secret.replace("whsec_", ""), "base64");
  return `v1,${createHmac("sha256", key).update(`${headers["webhook-id"]}.${headers["webhook-timestamp"]}.${body}`).digest("base64")}`;
}

/** Makes a notice about every new version of a case and returns its address and its secret. */
async function notice(page: Page, name: string, address: string): Promise<{ path: string; secret: string }> {
  await page.goto("/integrations/avisos/nuevo");
  await page.getByLabel("Para qué programa es").fill(name);
  await page.getByRole("radio", { name: "Hay una versión nueva del caso" }).check();
  await page.getByLabel("Dirección", { exact: true }).fill(address);
  await press(page, "Crear el aviso");
  await expect(title(page)).toHaveText(`Aviso para ${name}`);
  const secret = await page.getByLabel("Secreto").inputValue();
  return { path: (await page.getByRole("link", { name: "Ver el aviso" }).getAttribute("href"))!, secret };
}

/** Opens the last message of a notice once it is in some state. */
async function message(page: Page, path: string, state: string) {
  const first = page.getByRole("region", { name: "Mensajes enviados" }).locator("tbody tr").first();
  await expect(async () => {
    await page.goto(path);
    await expect(first).toContainText(state, { timeout: 500 });
  }).toPass({ timeout: 45_000 });
  await first.getByRole("link").click();
}

test("another program hears about every case with a signature that it can check", async ({ page }) => {
  const program = await receiver();
  const name = unique("Contabilidad");
  const { path, secret } = await notice(page, name, program.address);
  await accessible(page);
  await press(page, "Enviar un mensaje de prueba");
  await said(page, "La dirección recibió el mensaje de prueba");
  expect(JSON.parse(program.got[0]!.body).type).toBe("traza.test");
  expect(program.got[0]!.headers["webhook-signature"]).toBe(signature(secret, program.got[0]!));

  const written = unique("Compra que nadie más debe saber");
  const id = idOf(await openCase(page.request, { title: written }));
  const about = () => program.got.find((asked) => asked.body.includes(id));
  await expect.poll(about, { timeout: 45_000 }).toBeTruthy();
  const heard = about()!;
  expect(heard.headers["webhook-signature"]).toBe(signature(secret, heard));
  expect(JSON.parse(heard.body).data).toMatchObject({ case_id: id, revision: 1 });
  expect(heard.body).not.toContain("Compra que nadie");

  await message(page, path, "Entregado");
  await expect(page.locator("main pre")).toContainText("case.revision.changed");
  await expect(page.getByRole("region", { name: "Intentos" })).toContainText("Lo recibió");
  await accessible(page);
  await fits(page);

  // The address often carries a password, so the pages only say its host. The secret is never shown again.
  await page.goto("/integrations/avisos");
  await expect(page.getByRole("region", { name: "Avisos activos" })).toContainText(name);
  await accessible(page);
  for (const place of ["/integrations/avisos", path]) {
    const text = await (await page.request.get(place)).text();
    expect(text).not.toContain("muy-secreta");
    expect(text).not.toContain(secret);
  }

  await page.goto(path);
  await press(page, "Retirar");
  await page.getByRole("dialog").getByLabel("Por qué lo retiras").fill("Cambiamos de programa contable.");
  await press(page.getByRole("dialog"), "Retirar el aviso");
  await said(page, "Aviso retirado");
  const late = idOf(await openCase(page.request, { title: unique("Después de retirarlo") }));
  await page.goto(path);
  await expect(page.locator("main dl").first()).toContainText("Retirado");
  await page.request.get("/health/live");
  expect(program.got.some((asked) => asked.body.includes(late))).toBe(false);
  await program.close();
});

test("a message that a program rejects stays in sight and goes again when somebody says so", async ({ page }) => {
  const program = await receiver(400);
  const { path } = await notice(page, unique("Inventario"), program.address);
  const id = idOf(await openCase(page.request, { title: unique("Compra rechazada") }));
  await message(page, path, "Sin entregar");
  await expect(page.locator("main dl").first()).toContainText("La dirección lo rechazó.");
  await expect(page.getByRole("region", { name: "Intentos" })).toContainText("Respondió con el código 400");

  program.answers = 204;
  const address = pathOf(page);
  const before = program.got.length;
  await press(page, "Enviar otra vez");
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Qué cambió para que ahora sí llegue").fill("El programa ya acepta los avisos.");
  await press(dialog, "Enviar otra vez");
  await said(page, "Traza lo envía otra vez");
  await expect(async () => {
    await page.goto(address);
    await expect(page.locator("main dl").first()).toContainText("Entregado", { timeout: 500 });
  }).toPass({ timeout: 45_000 });
  const same = program.got.slice(before).find((asked) => asked.body.includes((JSON.parse(program.got[before - 1]!.body) as { data: { case_id: string } }).data.case_id));
  expect(same?.headers["webhook-id"]).toBe(program.got[before - 1]!.headers["webhook-id"]);
  expect(id).toBeTruthy();
  await program.close();
});

test("a notice about one case is made from its checks and only speaks of it", async ({ page }) => {
  const name = unique("Caso con aviso");
  const path = await openCase(page.request, { title: name });
  await page.goto(`${path}/verificaciones`);
  await page.getByRole("link", { name: "Avisar de este caso a otro programa" }).click();
  await expect(page.getByRole("radio", { name: `Solo ${name}` })).toBeChecked();
  await page.getByLabel("Para qué programa es").fill("Prueba");
  await page.getByRole("radio", { name: "Hay una versión nueva del caso" }).check();
  await page.getByLabel("A dónde llega").selectOption("Buzón de prueba de Traza");
  await expect(page.getByLabel("Dirección", { exact: true })).toBeHidden();
  await press(page, "Crear el aviso");
  await page.getByRole("link", { name: "Ver el aviso" }).click();
  const here = pathOf(page);
  await expect(page.locator("main")).toContainText("Todavía no ha salido ningún mensaje.");
  await openCase(page.request, { title: unique("Otro caso") });
  await decide(page, path, "Falta información", "Falta el certificado de existencia.");
  await message(page, here, "Entregado");
  await expect(page.locator("main dl").first()).toContainText(name);
  await page.goto(here);
  await expect(page.getByRole("region", { name: "Mensajes enviados" }).locator("tbody tr")).toHaveCount(1);
});

test("an address that Traza cannot use is told beside the field, and removing one ends its notices", async ({ page }) => {
  await page.goto("/integrations/avisos/nuevo");
  await page.getByLabel("Para qué programa es").fill("Prueba");
  const address = page.getByLabel("Dirección", { exact: true });
  for (const [written, why] of [
    ["http://sistema.ejemplo.co/traza", /debe empezar por https/],
    ["https://10.0.0.7/traza", /debe ser pública/],
    ["https://ana:clave@sistema.ejemplo.co/traza", /no puede llevar credenciales/],
  ] as const) {
    await address.fill(written);
    await press(page, "Crear el aviso");
    await expect(address).toHaveAccessibleDescription(why);
  }
  const program = await receiver();
  const name = unique("Bodega");
  const { path } = await notice(page, name, program.address);
  await page.goto("/integrations/avisos");
  const host = new URL(program.address).host;
  const row = page.getByRole("region", { name: "Direcciones de este espacio" }).getByRole("row").filter({ hasText: host });
  await press(row, "Quitar");
  await press(page.getByRole("dialog"), "Quitar la dirección");
  await said(page, "Dirección quitada");
  await expect(row).toHaveCount(0);
  await expect(await unfold(page, "Avisos retirados")).toContainText(name);
  await page.goto(path);
  await expect(page.locator("main dl").first()).toContainText("Retirado");
  await program.close();
});

test("only whoever runs the workspace sends its cases to other programs", async ({ page, browser }) => {
  const path = await openCase(page.request, { title: unique("Caso del equipo") });
  const ana = await person(browser, "usr_ana");
  test.skip(!ana, "this server has nobody who only analyses");
  await ana!.goto(`${path}/verificaciones`);
  await expect(section(ana!, "Enterarte si algo cambia")).toBeVisible();
  await expect(ana!.getByRole("link", { name: "Avisar de este caso a otro programa" })).toHaveCount(0);
  expect((await ana!.goto("/integrations/avisos"))!.status()).toBe(403);
});

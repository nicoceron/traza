/** A report shared with someone who has no account: what they can open, for how long, and how it ends. */
import { createHash } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { Pdf } from "../support/pdf.js";
import { ask, cover, decide, download, files, idOf, outside, person, press, reported, said, secretOf, section, send, share, title, unfold, unique, word, type State } from "./reports.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

const main = (page: Page) => page.locator("main");
const open = (page: Page) => section(page, "Enlaces que abren hoy");
const REFUSED = "Este enlace no abre. Puede estar incompleto, haber vencido o haberse retirado.";

test("a link opens one report, with its files and without an account", async ({ page, browser }) => {
  const written = { title: unique("Papelería para la junta"), question: "¿Le compramos la papelería de 2027 a esta empresa?" };
  const reason = "Faltan dos referencias de clientes.";
  const { path, report } = await reported(page, written, reason);
  const ours = await files(page, report);
  const audience = unique("Junta directiva de Ejemplo");
  const link = await share(page, report, audience);
  // What opens the report travels after the sign that no browser sends to a server.
  expect(new URL(link).pathname + new URL(link).search).toBe("/shared");

  const guest = await outside(browser, link);
  await expect(title(guest)).toHaveText(written.title);
  for (const text of [written.question, reason]) await expect(guest.locator("article")).toContainText(text);
  await expect(main(guest)).toContainText("te comparte este informe. Puedes abrirlo hasta el");
  await expect(guest).toHaveURL(/\/shared$/);
  const cookies = await guest.context().cookies();
  expect(JSON.stringify(cookies)).not.toContain(secretOf(link));
  expect(cookies.find(({ name }) => name.endsWith("cpdi-share"))?.httpOnly).toBe(true);
  for (const [name, kind] of [["Descargar PDF", "pdf"], ["Descargar como página web", "html"]] as const) {
    const copy = await download(guest, guest.getByRole("link", { name }));
    expect(copy.name).toBe(ours[kind].name);
    expect(copy.bytes.equals(ours[kind].bytes), `${kind} is the same file`).toBe(true);
  }
  // Who it is for and why stay with the team, and nothing leads into the workspace.
  for (const text of [audience, "Lo pidieron para su reunión del lunes."]) expect(await guest.content()).not.toContain(text);
  await expect(guest.locator(`a[href^="/cases"], a[href^="/lists"], a[href*="${idOf(path)}"]`)).toHaveCount(0);
  expect((await guest.request.get("/v1/shared/artifacts/input_json")).status(), "the data file is not shared").toBe(422);
  await guest.reload();
  await expect(title(guest)).toHaveText(written.title);

  await page.goto(`${report}/compartir`);
  await expect(open(page).getByRole("listitem").filter({ hasText: audience })).toContainText("Se abrió una vez, el");
  const another = await outside(browser, link);
  await expect(title(another)).toHaveText(written.title);
  await page.reload();
  await expect(open(page).getByRole("listitem").filter({ hasText: audience })).toContainText("Se abrió 2 veces, la última el");
  await page.goto(report);
  await expect(main(page)).toContainText("Alguien de afuera lo puede abrir");

  await press(guest, "Cerrar el informe");
  await said(guest, "Cerraste el informe en este navegador");
  await expect(title(guest)).toHaveText("Abre tu informe");
  await guest.goto("/shared/archivo/pdf");
  await expect(guest, "the address of a file does not open it alone").toHaveURL(/\/shared$/);
  expect((await guest.request.get("/v1/shared/artifacts/pdf")).status()).toBe(401);
  await another.reload();
  await expect(title(another), "it was closed in one browser").toHaveText(written.title);
});

test("withdrawing a link takes the report off the screen of whoever has it open", async ({ page, browser }) => {
  const named = unique("Informe que se retira");
  const { path, report } = await reported(page, { title: named });
  const link = await share(page, report);
  const guest = await (await browser.newContext()).newPage();
  await guest.clock.install();
  await guest.goto(`/shared#share=${secretOf(link)}`);
  await expect(title(guest)).toHaveText(named);
  const kept = await download(guest, guest.getByRole("link", { name: "Descargar PDF" }));

  await page.goto(`${path}/informes`);
  await expect(open(page)).toContainText("Comité de compras");
  await page.goto(`${report}/compartir`);
  await press(page, "Retirar el enlace");
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Lo que ya se descargó no se puede recuperar.");
  await dialog.getByLabel("Por qué lo retiras").fill("El comité ya decidió.");
  await press(dialog, "Retirar el enlace");
  await said(page, "Enlace retirado");
  await expect(open(page)).toContainText("Nadie de afuera puede abrir este informe.");
  await expect(section(page, "Enlaces que ya no abren")).toContainText("Retirado el");

  for (const file of ["pdf", "html"]) expect((await guest.request.get(`/v1/shared/artifacts/${file}`)).status()).toBe(401);
  await expect(title(guest), "the page looks every minute").toHaveText(named);
  await guest.clock.fastForward(61_000);
  await expect(title(guest)).toHaveText("No se puede abrir");
  await expect(main(guest)).toContainText(REFUSED);
  await expect(main(guest)).not.toContainText(named);
  const again = await outside(browser, link);
  await expect(title(again)).toHaveText("No se puede abrir");
  await expect(main(again)).toContainText(REFUSED);
  expect(new Pdf(kept.bytes).shows(named), "what was downloaded belongs to who has it").toBe(true);
});

test("a cut link opens nothing, and the whole message can be pasted without scripts", async ({ page, browser }) => {
  const named = unique("Informe por mensaje");
  const { report } = await reported(page, { title: named });
  const link = await share(page, report);
  const message = await main(page).locator("blockquote").innerText();
  expect(message).toContain(link);

  const guest = await (await browser.newContext({ javaScriptEnabled: false })).newPage();
  await guest.goto("/shared");
  await expect(title(guest)).toHaveText("Abre tu informe");
  await guest.getByLabel("Enlace que recibiste").fill(link.slice(0, -6));
  await press(guest, "Abrir el informe");
  await expect(title(guest)).toHaveText("No se puede abrir");
  await expect(main(guest)).toContainText(REFUSED);
  await expect(main(guest)).toContainText("Pide un enlace nuevo a quien te lo envió.");
  const other = await unfold(guest, "Tengo otro enlace");
  await other.getByLabel("Enlace que recibiste").fill(message);
  await press(other, "Abrir el informe");
  await expect(title(guest)).toHaveText(named);

  // A link that does not open leaves the report that was open where it was.
  const reader = await outside(browser, link);
  await expect(title(reader)).toHaveText(named);
  await reader.evaluate(() => (location.hash = `share=${"x".repeat(43)}`));
  await expect(title(reader)).toHaveText("No se puede abrir");
  await expect(main(reader)).toContainText(`En este navegador tienes abierto «${named}».`);
  await reader.getByRole("link", { name: "Seguir con ese informe" }).click();
  await expect(title(reader)).toHaveText(named);
});

test("whoever opens a covered copy cannot find what it covers", async ({ page, browser }) => {
  const hidden = { title: unique("Proveedor que reemplaza a otro"), activity: word("Actividad"), note: word("Nota"), task: word("Tarea") };
  const { report } = await reported(page, hidden, "Faltan dos referencias de clientes.");
  const link = await share(page, await cover(page, report, [/^Actividad/]));

  const guest = await outside(browser, link);
  await expect(title(guest)).toHaveText("Extracto de un informe");
  await expect(guest.locator("article")).toContainText("Faltan dos referencias de clientes.");
  const web = await download(guest, guest.getByRole("link", { name: "Descargar como página web" }));
  const pdf = new Pdf((await download(guest, guest.getByRole("link", { name: "Descargar PDF" }))).bytes);
  const view = JSON.stringify(await ask(guest.request, "/v1/shared/session"));
  for (const text of Object.values(hidden)) {
    for (const seen of [await guest.content(), web.name, web.bytes.toString(), view]) expect(seen).not.toContain(text);
    expect(pdf.holds(text), text).toBe(false);
  }
});

test("sharing asks to have read the report, and warns when it is no longer the last word", async ({ page, browser }) => {
  const { path, report } = await reported(page, { title: unique("Informe que se comparte con cuidado") });
  await decide(page, path, "Rechazada", "No enviaron las referencias.");
  await page.goto(`${report}/compartir`);
  await expect(main(page)).toContainText("El caso va en la versión 3 y este informe habla de la 2. Quien abra el enlace no se entera de lo que cambió.");
  await page.getByLabel("Para quién es").fill("Hospital San Ejemplo ESE");
  await page.getByLabel("Por qué lo compartes").fill("Lo piden");
  await page.getByRole("radio", { name: "Una hora" }).check();
  await press(page, "Crear enlace");
  await expect(page.getByLabel("Por qué lo compartes")).toHaveAttribute("aria-invalid", "true");
  await page.getByLabel("Por qué lo compartes").fill("Lo pidieron para cerrar su auditoría.");
  await press(page, "Crear enlace");
  await expect(page.getByRole("alert").first()).toContainText("Marca la casilla para confirmar que leíste el informe completo");
  // Correcting one thing does not lose the rest.
  await expect(page.getByLabel("Para quién es")).toHaveValue("Hospital San Ejemplo ESE");
  await expect(page.getByRole("radio", { name: "Una hora" })).toBeChecked();
  await expect(open(page)).toContainText("Ninguno.");
  await page.getByLabel("Lo leí completo y lo puedo compartir así").check();
  await press(page, "Crear enlace");
  await expect(title(page)).toHaveText("Enlace creado");
  const secret = secretOf((await main(page).locator("code").textContent())!);
  await page.getByRole("link", { name: "Ver los enlaces de este informe" }).click();
  await expect(open(page)).toContainText("Hospital San Ejemplo ESE");
  await expect(open(page)).toContainText("Nadie lo ha abierto");
  expect(await page.content(), "the link is shown once").not.toContain(secret);

  const body = { report_id: idOf(report), expected_case_revision: 2, title: "Informe", audience: "Una persona", rationale: "Para que lo lea quien quiera.", artifact_kinds: ["pdf"] };
  const shares = `/v1/lifecycle/cases/${idOf(path)}/shares`;
  await send(page.request, shares, { ...body, full_report_acknowledged: false }, 422);
  await send(page.request, shares, { ...body, full_report_acknowledged: true, expires_in_hours: 169 }, 422);
  await send(page.request, shares, { ...body, full_report_acknowledged: true, expected_case_revision: 3 }, 409);
  const analyst = await person(browser, "usr_ana");
  if (analyst) await send(analyst.request, shares, { ...body, full_report_acknowledged: true }, 403);
});

test("another program shares a report, reads it with the link and closes it", async ({ page, playwright, baseURL }) => {
  const { path, report } = await reported(page, { title: unique("Informe entre programas") });
  const { state } = await ask<{ state: State }>(page.request, `/v1/workflows/${idOf(path)}/reports/${idOf(report)}`);
  const made = await send<{ token: string; share: { share_id: string; artifacts: { kind: string; sha256: string }[] } }>(
    page.request,
    `/v1/lifecycle/cases/${idOf(path)}/shares`,
    {
      report_id: idOf(report),
      expected_case_revision: 2,
      expected_report_version: state.version,
      title: "Informe para el sistema de compras",
      audience: "Sistema de compras",
      rationale: "Integración entre los dos sistemas.",
      artifact_kinds: ["pdf"],
      expires_in_hours: 1,
      full_report_acknowledged: true,
    },
    201,
  );
  const guest = await playwright.request.newContext({ baseURL });
  const { token, share: created } = made;
  expect((await guest.get("/v1/shared/session")).status()).toBe(401);
  const view = await guest.post("/v1/shared/exchange", { data: { token } });
  expect(view.status()).toBe(200);
  expect(await view.json()).toMatchObject({ title: "Informe para el sistema de compras", artifacts: [{ kind: "pdf" }] });
  const file = await guest.get("/v1/shared/artifacts/pdf");
  expect(file.status()).toBe(200);
  expect(createHash("sha256").update(await file.body()).digest("hex")).toBe(created.artifacts[0]!.sha256);
  expect((await guest.get("/v1/shared/artifacts/html")).status(), "only what was shared").toBe(404);
  expect(await (await guest.post("/v1/shared/close")).json()).toEqual({ closed: true });
  expect((await guest.get("/v1/shared/session")).status()).toBe(401);

  await send(page.request, `/v1/lifecycle/shares/${created.share_id}/revoke`, { reason: "Terminó la integración." });
  expect((await guest.post("/v1/shared/exchange", { data: { token } })).status()).toBe(401);
  const answers = JSON.stringify([
    await ask(page.request, `/v1/lifecycle/shares/${created.share_id}`),
    await ask(page.request, `/v1/lifecycle/cases/${idOf(path)}/shares`),
  ]);
  expect(answers, "nobody can read a link again").not.toContain(token);
  await guest.dispose();
});

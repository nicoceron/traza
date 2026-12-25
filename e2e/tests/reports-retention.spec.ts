/** Removing the files of reports once the time to keep their case is over, and what keeps them until then. */
import { expect, test, type Page } from "@playwright/test";
import { now } from "../support/clock.js";
import { ask, cover, idOf, issue, openCase, outside, person, reported, said, section, send, share, title, unique, type State } from "./reports.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

const main = (page: Page) => page.locator("main");
const pageOf = (path: string) => `/lifecycle/informes/${idOf(path)}`;
const erase = (page: Page) => page.getByRole("button", { name: "Borrar los archivos" });

type Kept = { version: number; holds: { hold_id: string }[] };
type Plan = { sha256: string; blockers: string[]; artifact_count: number };
type Removal = { sha256: string; reason: string };
type Progress = { completed: boolean; admission: Removal; outcomes: { outcome: string }[] };

/** Decides who opens a case and until when it is kept. Its time is over when `days` is negative. */
const keep = (page: Page, path: string, expected_version: number, access: "active" | "restricted", days: number) =>
  send<Kept>(page.request, `/v1/lifecycle/cases/${idOf(path)}`, {
    expected_version,
    access,
    retain_until: now(days).toISOString(),
    reason: "Lo pide el contrato con la empresa.",
  });
/** Closes a new case that nobody has to keep any longer. */
const end = (page: Page, path: string) => keep(page, path, 0, "restricted", -1);

test("when the time of a case ends, its reports go with their copies and leave a receipt", async ({ page, browser }) => {
  const named = unique("Informe que ya cumplió su plazo");
  const { path, report } = await reported(page, { title: named, note: "Solo para el equipo." });
  const copy = await cover(page, report);
  const link = await share(page, report);
  const guest = await outside(browser, link);
  await expect(title(guest)).toHaveText(named);
  const { state } = await ask<{ state: State }>(page.request, `/v1/workflows/${idOf(path)}/reports/${idOf(report)}`);

  await page.goto(pageOf(path));
  await expect(main(page)).toContainText("Todavía hay que conservar los informes de este caso.");
  await expect(main(page)).toContainText("El caso sigue abierto. Primero restringe quién lo puede abrir.");
  await expect(main(page)).toContainText("El caso no tiene fecha hasta la que se conserva.");
  await expect(erase(page)).toHaveCount(0);

  const { version } = await end(page, path);
  await page.goto("/lifecycle/informes?estado=listos");
  await page.getByLabel("Buscar por el título del caso").fill(named);
  await expect(page.locator("#informes").getByRole("listitem").filter({ hasText: named })).toContainText("Guarda 1 informe y 1 copia");
  await page.getByRole("link", { name: named }).click();
  await expect(main(page)).toContainText("Terminó el plazo de este caso. Ya puedes borrar los archivos de sus informes.");
  await page.getByLabel("Por qué se borran").fill("Terminó el plazo del contrato.");
  await page.getByLabel("Entiendo qué se borra y qué queda").check();
  // A copy cannot stay when the report it comes from goes.
  const extract = page.getByRole("checkbox", { name: /^Copia con partes cubiertas de la versión 2/ });
  await extract.uncheck();
  await erase(page).click();
  await expect(page.getByRole("alert").first()).toContainText("Las copias se borran con su informe.");
  await expect(page.getByLabel("Por qué se borran")).toHaveValue("Terminó el plazo del contrato.");
  await extract.check();
  await page.getByLabel("Entiendo qué se borra y qué queda").check();
  await erase(page).click();
  await said(page, "Se borraron 8 archivos");

  await page.getByRole("link", { name: "Ver el comprobante" }).click();
  await expect(title(page)).toHaveText("Comprobante del borrado");
  const proof = page.getByRole("table", { name: "Archivos de este borrado" });
  await expect(proof.getByRole("row")).toHaveCount(9);
  for (const { object } of state.result!.artifacts) await expect(proof).toContainText(object.sha256.hex_digest);
  await expect(main(page)).toContainText("Terminó el plazo del contrato.");
  await expect(main(page)).toContainText("El caso con sus versiones, su evidencia y sus decisiones.");

  // Opening the case again does not bring the files back, not even for who had the link.
  await keep(page, path, version, "active", 90);
  for (const gone of [report, copy]) {
    expect((await page.goto(gone))!.status()).toBe(404);
    await expect(title(page)).toHaveText("Este informe ya se borró");
    for (const file of ["pdf", "html", "input_json"]) expect((await page.request.get(`/v1/reports/${idOf(gone)}/artifacts/${file}`)).status()).toBe(404);
  }
  await guest.reload();
  await expect(title(guest)).toHaveText("Abre tu informe");
  await expect(title(await outside(browser, link))).toHaveText("No se puede abrir");
  await page.goto(`${path}/informes`);
  await expect(main(page)).toContainText("1 informe y 1 copia se borraron al terminar el plazo del caso.");
  await expect(section(page, "Informes emitidos").getByRole("listitem")).toHaveCount(0);
  expect(await issue(page, path), "the same version has a new report").not.toBe(report);
});

test("an order to keep a case holds its reports, and nobody removes what they did not see", async ({ page }) => {
  const { path, report } = await reported(page, { title: unique("Informe que pidió un juez") });
  const [life, one] = [`/v1/lifecycle/cases/${idOf(path)}`, `/v1/lifecycle/reports/${idOf(report)}`];
  const { version } = await end(page, path);
  const held = await send<Kept>(page.request, `${life}/holds`, { expected_version: version, reason: "Un juez pidió conservar todo." });
  await page.goto(pageOf(path));
  await expect(main(page)).toContainText("Hay una orden de conservar todo lo de este caso.");
  await expect(main(page)).toContainText("«Un juez pidió conservar todo.»");
  await expect(erase(page)).toHaveCount(0);

  const order = (plan: Plan) => ({ plan_sha256: plan.sha256, confirm_report_id: idOf(report), reason: "Terminó el plazo del contrato." });
  const before = await ask<Plan>(page.request, `${one}/retention-plan`);
  expect(before).toMatchObject({ blockers: ["ACTIVE_HOLD"], artifact_count: 4 });
  await send(page.request, `${one}/retire`, order(before), 400);
  await send(page.request, `${life}/holds/${held.holds[0]!.hold_id}/release`, { expected_version: held.version, reason: "El juez cerró el proceso." });
  // The case is not the one that person looked at, so the plan is made again.
  await send(page.request, `${one}/retire`, order(before), 409);
  const removals = async () => (await ask<{ items: { removal_sha256: string | null }[] }>(page.request, `${life}/reports`)).items.map((item) => item.removal_sha256);
  expect(await removals(), "nothing was ordered").toEqual([null]);
  const plan = await ask<Plan>(page.request, `${one}/retention-plan`);
  expect(plan.blockers).toEqual([]);
  const removal = await send<Removal>(page.request, `${one}/retire`, order(plan));
  expect(await removals()).toEqual([removal.sha256]);
  const ended = await send<Progress>(page.request, `/v1/lifecycle/report-removals/${removal.sha256}/resume`, {});
  expect(ended).toMatchObject({ completed: true, admission: { reason: "Terminó el plazo del contrato." } });
  expect(ended.outcomes).toHaveLength(4);
});

test("a removal that somebody ordered ends by itself", async ({ page }) => {
  test.setTimeout(240_000);
  const { path, report } = await reported(page, { title: unique("Informe que se termina de borrar solo") });
  await end(page, path);
  const plan = await ask<Plan>(page.request, `/v1/lifecycle/reports/${idOf(report)}/retention-plan`);
  const body = { plan_sha256: plan.sha256, confirm_report_id: idOf(report), reason: "Terminó el plazo del contrato." };
  const { sha256 } = await send<Removal>(page.request, `/v1/lifecycle/reports/${idOf(report)}/retire`, body);
  const until = { timeout: 180_000, intervals: [3_000] };
  const done = async () => (await ask<Progress>(page.request, `/v1/lifecycle/report-removals/${sha256}`)).completed;
  await expect.poll(done, until).toBe(true);
  await page.goto(pageOf(path));
  await expect(section(page, "Ya se borraron")).toContainText("Informe de la versión 2");
  await expect(main(page)).toContainText("Los archivos de sus informes ya se borraron.");
});

test("a case without reports has nothing to remove, and only some people decide it", async ({ page, browser }) => {
  const path = await openCase(page.request, { title: unique("Caso sin informes") });
  await page.goto(pageOf(path));
  await expect(page.getByRole("heading", { name: "No hay nada que borrar" })).toBeVisible();
  await page.goto(`${pageOf(path)}/comprobante`);
  await expect(page.getByRole("heading", { name: "Nadie ha borrado informes de este caso" })).toBeVisible();

  const analyst = await person(browser, "usr_ana");
  test.skip(!analyst, "this server has nobody with another role");
  const other = await reported(page, { title: unique("Informe que alguien quiere borrar") });
  await end(page, other.path);
  const api = `/v1/lifecycle/reports/${idOf(other.report)}`;
  const plan = await ask<Plan>(page.request, `${api}/retention-plan`);
  for (const address of ["/lifecycle/informes", pageOf(other.path), `${pageOf(other.path)}/comprobante`, `${api}/retention-plan`]) {
    expect((await analyst!.request.get(address)).status(), address).toBe(403);
  }
  await send(analyst!.request, `${api}/retire`, { plan_sha256: plan.sha256, confirm_report_id: idOf(other.report), reason: "Quiero borrarlo ya." }, 403);
  const reviewer = (await person(browser, "usr_ramiro"))!;
  await reviewer.goto(pageOf(other.path));
  await expect(erase(reviewer)).toBeVisible();
});

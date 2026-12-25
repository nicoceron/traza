/** A case compared with the private lists its policy asks for: what is found, what never leaves the list and what happens when the list changes. */
import { expect, test, type Page } from "@playwright/test";
import { Pdf } from "../support/pdf.js";
import {
  applyPolicy,
  ask,
  bring,
  createList,
  decide,
  files,
  idOf,
  issue,
  openCase,
  person,
  press,
  publishPolicy,
  reported,
  said,
  section,
  share,
  title,
  unique,
  word,
} from "./reports.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

const main = (page: Page) => page.locator("main");
const NAMES = ["NIT", "Nombre", "Otros nombres", "Categoría", "Nota", "Referencia"];

/** A case whose policy asks for one private list. */
async function asking(page: Page, name: string, rows: (string | number)[][]): Promise<{ list: string; path: string; name: string }> {
  const list = await createList(page, unique(name));
  await bring(page, list, [NAMES, ...rows]);
  const policy = unique("Política con lista propia");
  await publishPolicy(page, policy, list);
  const titled = unique("Caso con lista propia");
  const path = await openCase(page.request, { title: titled });
  await applyPolicy(page, path, policy);
  return { list, path, name: titled };
}

test("a company that is in a private list is found, and what the list says of it stays there", async ({ page }) => {
  const seen = { name: word("Apodo"), category: word("Motivo") };
  const kept = { note: word("Nota"), reference: word("Acta") };
  const { path } = await asking(page, "Empresas que incumplieron", [[999000101, seen.name, "", seen.category, kept.note, kept.reference]]);
  const lists = section(page, "Tus listas");
  await expect(lists).toContainText("Sin comparar");
  await press(page, "Comparar con tus listas");
  await said(page, "Comparación hecha");
  await expect(lists).toContainText("Al día");

  // Whoever works in the case sees which entry it is, and never why it was written.
  await page.goto(`${path}/evidencia`);
  const found = page.getByRole("table", { name: "Entradas que pueden ser la misma empresa" });
  await expect(found.getByRole("row").nth(1)).toContainText(seen.name);
  await expect(found.getByRole("row").nth(1)).toContainText("Mismo NIT");
  await expect(found.getByRole("row").nth(1)).toContainText(seen.category);
  await decide(page, path, "Falta información", "Falta saber cómo terminó el incumplimiento.");
  const report = await issue(page, path);
  const id = idOf(path);
  for (const address of [path, `${path}/verificaciones`, `${path}/evidencia`, `${path}/historial`, `${path}/informes`, report, `${report}/cubrir`]) {
    await page.goto(address);
    for (const text of Object.values(kept)) expect(await page.content(), address).not.toContain(text);
  }
  for (const address of [`/v1/workflows/${id}`, `/v1/workflows/${id}/history?limit=20`]) {
    const answer = JSON.stringify(await ask(page.request, address));
    for (const text of Object.values(kept)) expect(answer, address).not.toContain(text);
  }

  // A report says which list was used and what came out, and nothing of who is in it.
  const all = await files(page, report);
  const pdf = new Pdf(all.pdf.bytes);
  expect(pdf.shows("Empresas que incumplieron")).toBe(true);
  expect(pdf.shows("Mismo NIT")).toBe(true);
  for (const text of [...Object.values(seen), ...Object.values(kept)]) {
    expect(pdf.holds(text), text).toBe(false);
    for (const kind of ["html", "input_json", "evidence_json"] as const) expect(all[kind].bytes.toString(), kind).not.toContain(text);
  }
});

test("a company is also found by its other names, and not finding it is never good news", async ({ page }) => {
  const { path } = await asking(page, "Empresas por nombre", [
    ["", "Llanera de Papeles", "PAPELES DEL LLANO S.A.S.", "Conflicto", "", ""],
    [999000104, "Construcciones Río Claro SAS", "", "Conflicto", "", ""],
  ]);
  await press(page, "Comparar con tus listas");
  await said(page, "Comparación hecha");
  await page.goto(`${path}/evidencia`);
  await expect(main(page)).toContainText("Nombre igual, por revisar");
  await expect(page.getByRole("table", { name: "Entradas que pueden ser la misma empresa" })).toContainText("Otro de sus nombres");

  const other = await asking(page, "Empresas de otro sector", [[999000104, "Construcciones Río Claro SAS", "", "Conflicto", "", ""]]);
  await press(page, "Comparar con tus listas");
  await said(page, "Comparación hecha");
  await page.goto(`${other.path}/evidencia`);
  await expect(main(page)).toContainText("Sin coincidencias en esta versión");
  await expect(main(page)).toContainText("Solo dice que esta versión de la lista no la trae con el mismo nombre o NIT.");
});

test("when a list changes, the cases compared with it say so until they are compared again", async ({ page }) => {
  const { list, path, name } = await asking(page, "Empresas que cambian", [[999000104, "Construcciones Río Claro SAS", "", "Multa", "", ""]]);
  const lists = section(page, "Tus listas");
  await press(page, "Comparar con tus listas");
  await said(page, "Comparación hecha");
  const cases = page.getByRole("table", { name: "Casos comparados con la lista" });
  await page.goto(`${list}/casos`);
  await expect(cases.getByRole("row").filter({ hasText: name })).toContainText("Al día");

  await bring(page, list, [NAMES, [999000101, "Papeles del Llano SAS", "", "Multa", "", ""]]);
  await page.goto(`${list}/casos?ver=por-comparar`);
  await expect(cases.getByRole("row").filter({ hasText: name })).toContainText("La lista cambió, vuelve a comparar");
  await page.getByRole("link", { name }).click();
  await expect(lists).toContainText("La lista cambió, vuelve a comparar");
  await press(page, "Comparar con tus listas");
  await said(page, "Comparación hecha");
  await expect(lists).toContainText("Al día");
  await page.goto(`${path}/evidencia`);
  await expect(main(page)).toContainText("Mismo NIT");
  await page.goto(`${list}/casos?ver=por-comparar`);
  await expect(page.getByRole("heading", { name: "Ninguno está pendiente" })).toBeVisible();

  await page.goto(`${list}/datos`);
  await press(page, "Retirar la lista");
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Por qué se retira").fill("Pasó al sistema de cumplimiento.");
  await press(dialog, "Retirar la lista");
  await said(page, "Lista retirada");
  await page.goto(`${path}/verificaciones`);
  await expect(lists).toContainText("La lista se retiró");
  await expect(lists).toContainText("Una de las listas ya no se usa. Pide otra en la política y aplica al caso la versión nueva.");
});

test("another company on the same server sees no list, case, report or link of this one", async ({ page, browser }) => {
  const inside = word("Empresa");
  const name = unique("Lista de una sola empresa");
  const list = await createList(page, name);
  await bring(page, list, [["Nombre", "Categoría"], [inside, "Conflicto"]]);
  const written = { title: unique("Caso de una sola empresa"), question: word("Pregunta") };
  const { path, report } = await reported(page, written);
  await share(page, report);
  const shares = await ask<{ share_id: string }[]>(page.request, `/v1/lifecycle/cases/${idOf(path)}/shares`);
  const neighbour = await person(browser, "usr_lucia");
  test.skip(!neighbour, "this server has nobody from another company");

  const [id, one] = [idOf(path), idOf(report)];
  const v1 = { list: `/v1/private-lists/${idOf(list)}`, case: `/v1/workflows/${id}` };
  for (const address of [
    ...[list, `${list}/versiones`, `${list}/casos`, `${list}/datos`, `${list}/importar`],
    ...[`${path}/informes`, report, `${report}/archivo/pdf`, `${report}/cubrir`, `${report}/compartir`, `/lifecycle/informes/${id}`],
    ...[v1.list, `${v1.list}/versions?limit=20`, `${v1.list}/history?limit=20`, `${v1.list}/affected-cases`],
    ...[`${v1.case}/reports`, `${v1.case}/reports/${one}`, `/v1/reports/${one}`, `/v1/reports/${one}/artifacts/pdf`],
    ...[`/v1/lifecycle/cases/${id}/shares`, `/v1/lifecycle/cases/${id}/reports`, `/v1/lifecycle/shares/${shares[0]!.share_id}`, `/v1/lifecycle/reports/${one}/retention-plan`],
  ]) {
    const reply = await neighbour!.request.get(address);
    expect(reply.status(), address).toBe(404);
    const answer = await reply.text();
    for (const text of [name, inside, ...Object.values(written)]) expect(answer, address).not.toContain(text);
  }
  for (const address of ["/lists", "/lifecycle/informes"]) {
    await neighbour!.goto(address);
    await expect(title(neighbour!)).toBeVisible();
    for (const text of [name, written.title]) await expect(main(neighbour!)).not.toContainText(text);
  }
});

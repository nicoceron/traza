/** Finding a file by what it says, and the same search over everything for other programs. */
import { expect, type Page } from "@playwright/test";
import { integration } from "./integration.js";
import { excel, pdf } from "./records.files.js";
import { RUN, fits, follow, openCase, press, test, upload } from "./records.steps.js";
import { person } from "./reports.js";

test.describe.configure({ mode: "parallel", timeout: 120_000 });

type Hit = {
  document_id: string;
  title: string;
  snippet: string;
  score: number;
  metadata: Record<string, unknown>;
  evidence: { evidence_type: string; object_id: string; uri: string | null; access_class: string };
};
type Found = { hits: Hit[]; warnings: string[]; index_version: string };

/** The files that the page of the search finds. */
const files = (page: Page) => page.locator("#resultados section", { has: page.getByRole("heading", { level: 2, name: "Documentos", exact: true }) });

test("a file is found by what one of its pages says, until somebody erases it", async ({ page, browser }) => {
  const word = `guayacan${RUN}`;
  const letter = pdf(`Carta ${RUN}.pdf`, ["Señores", "Reciban un cordial saludo."], ["La bodega de Zipaquirá guarda cuarenta vigas", `de madera de ${word} y dos puertas.`]);
  const work = await openCase(page, "¿Qué guardan en la bodega?");
  await upload(page, work, letter);

  await page.goto(`/search?q=${word}+vigas`);
  const found = files(page).getByRole("link", { name: letter.name });
  await expect(files(page)).toContainText(`Página 2: La bodega de Zipaquirá guarda cuarenta vigas de madera de ${word} y dos puertas.`);
  await fits(page);
  await found.click();
  await expect(page).toHaveURL(/\/documentos\/[^/]+\?pagina=2$/);
  await expect(page.getByRole("region", { name: "Texto de la página" })).toContainText(word);

  const call = integration(page.request);
  // Accents and capitals do not matter, and the last word may be half written.
  const asked = { query: `ZIPAQUIRA ${word.slice(0, -2)}`, object_types: "document" };
  const { hits } = await call<Found>("search.documents", asked);
  expect(hits.map((hit) => [hit.title, hit.metadata.page_number, hit.evidence.evidence_type, hit.evidence.access_class])).toEqual([[letter.name, 2, "document_chunk", "TENANT_PRIVATE"]]);
  expect(hits[0]?.snippet).toContain(word);
  expect((await call<Found>("search.documents", { ...asked, date_to: "2020-01-01" })).hits).toEqual([]);

  // Another company asks the same and learns nothing.
  const lucia = await person(browser, "usr_lucia");
  if (lucia) expect((await integration(lucia.request)<Found>("search.documents", { query: word })).hits).toEqual([]);

  await press(page, "Eliminar documento");
  const dialog = page.getByRole("dialog", { name: "Eliminar este documento" });
  await dialog.getByLabel("Por qué lo eliminas").fill("Llegó a la carpeta equivocada.");
  await press(dialog, "Eliminar para siempre");
  await expect(page.getByRole("status").filter({ hasText: `${letter.name} se eliminó` })).toBeVisible();
  await expect(page.getByRole("link", { name: letter.name })).toHaveCount(0);
  expect((await call<Found>("search.documents", { query: word })).hits).toEqual([]);
  await page.goto(`/search?q=${word}`);
  await expect(files(page)).toHaveCount(0);
});

test("the name of a file and the cells of a sheet are found too", async ({ page }) => {
  const word = `cotizacion${RUN}`;
  const prices = excel(`${word} de aseo.xlsx`, [["Artículo", "Valor"], ["Jabón azul", 4200], [`Escoba ${RUN}`, 9100]]);
  const work = await openCase(page, "¿Cuánto vale el aseo?");
  await upload(page, work, prices);
  await page.goto(`/search?q=${word}`);
  await expect(files(page)).toContainText("Verificación de Papeles del Llano SAS");
  await follow(files(page), prices.name);
  await expect(page.getByRole("heading", { level: 1, name: prices.name })).toBeVisible();
  await page.goto(`/search?q=escoba+${RUN}`);
  await expect(files(page)).toContainText(`Escoba ${RUN}`);
});

test("a program searches the catalogue and the notes of the sources with one question", async ({ page }) => {
  const call = integration(page.request);
  const all = await call<Found>("search.documents", { query: "contratos electrónicos", top_k: 10 });
  expect(all.hits).toHaveLength(10);
  expect(all.warnings).toEqual(["VECTOR_UNAVAILABLE_FTS_FALLBACK"]);
  expect(all.hits.map((hit) => hit.score)).toEqual(all.hits.map((hit) => hit.score).toSorted((one, other) => other - one));
  const source = all.hits.find((hit) => hit.metadata.external_id === "jbjy-vk9h");
  expect(source).toMatchObject({ title: "SECOP II - Contratos Electrónicos", metadata: { object_type: "source", page: "/sources/jbjy-vk9h" }, evidence: { evidence_type: "source_revision", uri: "https://www.datos.gov.co/d/jbjy-vk9h" } });

  const notes = await call<Found>("search.documents", { query: "contratos", mode: "fts", object_types: "source_note" });
  expect(notes.warnings).toEqual([]);
  expect(notes.hits.length).toBeGreaterThan(0);
  expect(new Set(notes.hits.map((hit) => hit.metadata.object_type))).toEqual(new Set(["source_note"]));
  const maps = await call<Found>("search.documents", { query: "ríos", source_system_ids: "icde-geonetwork", top_k: 5 });
  expect(new Set(maps.hits.map((hit) => (hit.metadata.source_system_codes as string[])[0]))).toEqual(new Set(["icde-geonetwork"]));
  expect((await call<Found>("search.documents", { query: "palabraquenadieusa" })).hits).toEqual([]);
});

const wrong: [string, Record<string, string>, number, string][] = [
  ["by its meaning", { query: "contratos", mode: "vector" }, 400, "VECTOR_INDEX_UNAVAILABLE"],
  ["between dates in reverse", { query: "contratos", date_from: "2026-02-01", date_to: "2026-01-01" }, 422, "DATE_RANGE_INVALID"],
  ["without a word", { query: "¿?" }, 422, "SEARCH_QUERY_EMPTY"],
];
for (const [what, asked, status, code] of wrong) {
  test(`a search ${what} explains why it cannot be done`, async ({ page }) => {
    const { error } = await integration(page.request)<{ error: { code: string } }>("search.documents", asked, { status });
    expect(error.code).toBe(code);
  });
}

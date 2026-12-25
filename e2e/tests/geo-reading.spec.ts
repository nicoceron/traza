/** The same city without the map: in words and tables, kept in a case and read by other programs. */
import { readFileSync } from "node:fs";
import AxeBuilder from "@axe-core/playwright";
import type { APIRequestContext, Page } from "@playwright/test";
import {
  CENTER,
  CORNER,
  CityMap,
  NOWHERE,
  around,
  expect,
  inside,
  moved,
  people,
  records,
  sum,
  test,
  unique,
  written,
  type Block,
  type Circle,
  type Crash,
  type Row,
} from "./geo.js";

test.describe.configure({ mode: "parallel" });

const CENSUS = "bogota-census-2018";
const blocks = records<Block & { fid: number; block_code: string }>(CENSUS);
const reading = (page: Page) => page.locator("#lectura");

/** Saves what the page offers to keep and opens the evidence of its case. */
async function keep(page: Page, title: string, question: string) {
  await page.getByLabel("Título del caso").fill(title);
  await page.getByLabel("Qué quieres responder").fill(question);
  await page.getByRole("button", { name: "Guardar en un caso" }).click();
  await expect(page.getByRole("status").filter({ hasText: "La lectura quedó guardada en este caso" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  await page.getByRole("link", { name: /^Evidencia/ }).click();
  await expect(page.getByRole("main")).toContainText(question);
}

test("a reading is kept in a case, says the same there and leads back to the map", async ({ page }) => {
  const circle: Circle = { place: CORNER, radius: 300 };
  const figures = people(inside(blocks, circle));
  await page.goto(`/geo?tab=table&${around(circle)}`);
  await expect(reading(page)).toContainText(figures);
  await page.getByRole("link", { name: "Guardar en un caso" }).click();
  await expect(page.getByRole("main")).toContainText(figures);
  await keep(page, unique("Local en la esquina"), "¿Hay suficientes personas cerca para abrir aquí?");

  const evidence = page.getByRole("main");
  await expect(evidence).toContainText(figures);
  await expect(evidence).toContainText("Círculo de 300 m alrededor de 4.61390, -74.07790.");
  await expect(evidence).toContainText("Son datos de muestra");
  await evidence.getByText("Todas las cifras", { exact: true }).click();
  await expect(evidence.getByRole("row", { name: /^Hombres/ })).toBeVisible();
  await evidence.getByRole("link", { name: "Leer este lugar otra vez en el mapa" }).click();
  const map = new CityMap(page);
  await map.drawn();
  await map.says(blocks, circle, 1);
});

test("a comparison is kept with both places and what changes between them", async ({ page }) => {
  const [first, second] = [CORNER, CENTER].map((place) => ({ place, radius: 300 }));
  const [before, after] = [first, second].map((circle) => sum(inside(blocks, circle), (block) => block.persons));
  await page.goto(`/geo/guardar?layer=${CENSUS}&${around(second)}&a=${first.place}`);
  await page.getByLabel("Nombre del lugar A").fill("La esquina");
  await page.getByLabel("Nombre del lugar B").fill("El parque");
  await keep(page, unique("Dos locales"), "¿Dónde vive más gente?");

  const evidence = page.getByRole("main");
  await expect(evidence.getByRole("heading", { name: "Lugar A, La esquina" })).toBeVisible();
  await expect(evidence.getByRole("heading", { name: "Lugar B, El parque" })).toBeVisible();
  await expect(evidence).toContainText(people(inside(blocks, first)));
  await expect(evidence).toContainText(people(inside(blocks, second)));
  const row = evidence.getByRole("row", { name: /^Personas \(2018\)/ });
  await expect(row).toContainText(`${written(after - before)} más en B`);
  await evidence.getByRole("link", { name: "Comparar estos lugares otra vez en el mapa" }).click();
  await expect(reading(page)).toContainText(`${written(after - before)} más que en A.`);
});

test("side by side, the parts keep their order and what was not read is not a zero", async ({ page }) => {
  const table = (name: string) =>
    page.getByRole("table", { name }).getByRole("row").evaluateAll((rows) =>
      rows.slice(1).map((row) => [...(row as HTMLTableRowElement).cells].map((cell) => cell.textContent)),
    );
  const places = [CENTER, CORNER].map((place) => ({ place, radius: 300 }));
  const both = `${around(places[1])}&a=${places[0].place}`;
  await page.goto(`/geo?tab=table&${both}`);
  const levels = (await table("Personas según la amenaza por encharcamiento")).map(([level]) => level);
  expect(levels).toEqual(["Amenaza alta", "Amenaza media", "Amenaza baja", "Fuera de zonas de amenaza"]);

  await page.goto(`/geo?tab=table&layer=bogota-crashes&${both}&year_from=2022&year_to=2024`);
  const crashes = places.map((circle) => inside(records<Crash>("bogota-crashes"), circle));
  const counted = (year: number) => crashes.map((found) => String(found.filter((crash) => crash.year === year).length));
  expect(await table("Por año")).toEqual([2022, 2023, 2024].map((year) => [String(year), ...counted(year)]));

  // A place without crashes was read too, so beside the other one it is a zero.
  await page.goto(`/geo?tab=table&layer=bogota-crashes&${around({ place: NOWHERE, radius: 300 })}&a=${CENTER}&year_from=2022&year_to=2024`);
  const parts = await table("Por gravedad");
  const total = sum([2022, 2023, 2024], (year) => Number(counted(year)[0]));
  expect([sum(parts, ([, one]) => Number(one)), sum(parts, ([, , other]) => Number(other))]).toEqual([total, 0]);
});

test("that nothing was found is also an answer", async ({ page }) => {
  await page.goto(`/geo?tab=table&layer=bogota-hazard-flood&${around({ place: NOWHERE, radius: 500 })}`);
  const answer = "El plan de ordenamiento de 2021 no marca amenaza por inundación en este círculo de 500 m.";
  await expect(reading(page)).toContainText(`${answer} Eso no quiere decir que no pueda ocurrir.`);
  await expect(page.getByRole("link", { name: "Leer toda la capa" })).toBeVisible();
  await page.getByRole("link", { name: "Guardar en un caso" }).click();
  await keep(page, unique("Lote sin amenaza marcada"), "¿Este lote se puede inundar?");
  await expect(page.getByRole("main")).toContainText(answer);

  // A filter may also leave nothing, and then it is named and can be taken off.
  await page.goto("/geo?tab=table&layer=bogota-buildings&floors_from=140");
  await expect(reading(page)).toContainText("No hay construcciones del catastro de 140 pisos o más en este círculo");
  await page.getByRole("link", { name: "Quitar los filtros" }).click();
  await expect(reading(page)).toContainText("bloques de construcción. La mitad tiene");
});

test("the download has the figures of the page", async ({ page }) => {
  const download = async (address: string) => {
    await page.goto(address);
    const [file] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("link", { name: "Descargar los datos" }).click(),
    ]);
    return readFileSync(await file.path(), "utf8");
  };
  const circle: Circle = { place: CENTER, radius: 450 };
  const text = await download(`/geo?tab=table&${around(circle)}`);
  const found = inside(blocks, circle);
  expect(text).toContain(`;Totales;Manzanas;${found.length};`);
  expect(text).toContain(`;Totales;Personas (2018);${sum(found, (block) => block.persons)};`);
  expect(text).toContain("Son datos de muestra");

  // Floors go in words, because a spreadsheet would take the 6-7 of the source for a date.
  const floors = await download(`/geo?tab=table&layer=bogota-buildings&${around(circle)}`);
  const rows = page.getByRole("table", { name: "Bloques por número de pisos" }).locator("tbody tr");
  const shown = await rows.evaluateAll((all) =>
    all.map((row) => [...(row as HTMLTableRowElement).cells].slice(0, 2).map((cell) => cell.innerText.trim())));
  expect(shown.map(([name]) => name)).toContain("6 a 7 pisos");
  for (const [name, count] of shown) {
    expect(floors).toContain(`;Bloques por número de pisos;${name};${count};bloques\n`);
  }
});

test("the list of layers says where each one comes from, how old it is and which are missing", async ({ page }) => {
  await page.goto("/geo?tab=review&city=bogota");
  const main = page.getByRole("main");
  await main.getByRole("link", { name: "Población y vivienda, censo 2018" }).click();
  await expect(main).toContainText("Censo Nacional de Población y Vivienda 2018. Traza leyó la fuente el");
  await expect(page.getByRole("region", { name: "Qué trae cada registro" }).getByRole("row", { name: /TP27_PERSO/ })).toContainText("Sí");
  // The code of a block is read, but it never reaches the map.
  await expect(page.getByRole("row", { name: /COD_DANE_A/ })).toContainText("No");
  await main.getByRole("link", { name: "Leer sin el mapa" }).click();
  await expect(reading(page)).toContainText("personas en 2018");

  await page.goto("/geo?tab=review&city=cali");
  await main.getByRole("link", { name: "Población y vivienda, censo 2018" }).click();
  await expect(main).toContainText("Esta capa no está cargada");
  await expect(main.getByRole("link", { name: "Abrir en el mapa" })).toHaveCount(0);
});

test("the search of the application finds places of the map", async ({ page }) => {
  const reply = await page.goto("/search?q=la+mirla");
  test.skip(reply?.status() === 404, "this server only has the pages of the map");
  await page.getByRole("link", { name: /Centro de salud La Mirla/ }).click();
  await expect(reading(page)).toContainText("personas en 2018");
});

test.describe("without scripts", () => {
  test.use({ javaScriptEnabled: false });

  test("a place is read, moved and compared with plain forms and links", async ({ page }) => {
    await page.goto("/geo?tab=table");
    await page.getByLabel("Latitud").fill(String(CORNER[1]));
    await page.getByLabel("Longitud").fill(String(CORNER[0]));
    await page.getByLabel("Radio en metros").fill("400");
    await page.getByRole("button", { name: "Actualizar la lectura" }).click();
    const circle: Circle = { place: CORNER, radius: 400 };
    await expect(reading(page)).toContainText(people(inside(blocks, circle)));

    const south: Circle = { place: moved(CORNER, 0, -400), radius: 400 };
    await page.getByRole("link", { name: "Comparar con otro lugar" }).click();
    await page.getByRole("link", { name: "Al sur" }).click();
    await expect(reading(page)).toContainText("B está a 400 m de A, hacia el sur.");
    await page.getByRole("link", { name: "Dejar de comparar" }).click();
    await expect(reading(page)).toContainText(people(inside(blocks, south)));

    const ways = page.getByRole("navigation", { name: "Formas de leer la ciudad" });
    await ways.getByRole("link", { name: "Mapa", exact: true }).click();
    await expect(reading(page)).toContainText(people(inside(blocks, south)));
    await expect(page.getByText("Cargando el mapa…")).toBeHidden();
    // Playwright leaves out what is written in a `noscript`, unless it reads what is on the screen.
    await expect(page.locator(".geo-says")).toHaveText(/^Para dibujar el mapa hace falta JavaScript/, { useInnerText: true });
    await page.getByRole("link", { name: "Leer lo mismo sin el mapa" }).click();
    await expect(page.getByLabel("Radio en metros")).toHaveValue("400");
  });
});

/** What the API answers, once it is known to answer well. */
async function ask<T>(request: APIRequestContext, path: string): Promise<T> {
  const reply = await request.get(path);
  expect(reply.status(), `${path} ${reply.ok() ? "" : await reply.text()}`).toBe(200);
  return (await reply.json()) as T;
}

type Selection = {
  revision_id: string;
  count: number;
  totals: { name: string; value: number }[];
  feature_ids: number[] | null;
  related_revisions: Record<string, string>;
};

test("another program reads the same figures and the same blocks", async ({ request }) => {
  const total = (found: Selection, name: string) => found.totals.find((total) => total.name === name)?.value;
  for (const [east, north, radius] of [[0, 0, 500], [-310, 220, 260], [400, -150, 90], [0, 0, 5000], [35.5, 12.25, 10]]) {
    const circle: Circle = { place: moved(CENTER, east, north), radius };
    const found = await ask<Selection>(request, `/v1/geo/layers/${CENSUS}/selection?${around(circle)}`);
    const expected = inside(blocks, circle);
    expect(found.count).toBe(expected.length);
    expect(found.feature_ids!.toSorted((a, b) => a - b)).toEqual(expected.map(({ fid }) => fid).toSorted((a, b) => a - b));
    if (expected.length > 0) expect(total(found, "persons")).toBe(sum(expected, (block) => block.persons));
  }

  const crashes = records<Crash>("bogota-crashes").filter(({ year, hour }) => year >= 2020 && year <= 2024 && hour >= 18);
  const box = "west=-74.2&east=-74&south=4.5&north=4.75";
  const filters = "year=2020,2024&hour=18,23";
  for (const resolution of [6, 8, 10]) {
    const { total, cells } = await ask<{ total: number; cells: [string, number][] }>(
      request,
      `/v1/geo/layers/bogota-crashes/hexbins?resolution=${resolution}&${box}&${filters}`,
    );
    expect(total).toBe(crashes.length);
    expect(sum(cells, ([, count]) => count)).toBe(crashes.length);
  }
});

test("what may point to somebody stays in the server", async ({ request }) => {
  type Layer = { layer_id: string; revision_id: string; tiles: { max_zoom: number }; bounds: number[] };
  const { layers } = await ask<{ layers: Layer[] }>(request, "/v1/geo/catalog");
  const secrets: Record<string, string[]> = {
    [CENSUS]: blocks.map(({ block_code }) => block_code),
    "bogota-crashes": records<Row & { form_id: string }>("bogota-crashes").map(({ form_id }) => form_id),
  };
  for (const [id, codes] of Object.entries(secrets)) {
    const { revision_id, tiles } = layers.find(({ layer_id }) => layer_id === id)!;
    const size = 2 ** tiles.max_zoom;
    const up = (CENTER[1] * Math.PI) / 180;
    const x = Math.floor(((CENTER[0] + 180) / 360) * size);
    const y = Math.floor(((1 - Math.asinh(Math.tan(up)) / Math.PI) / 2) * size);
    const tile = await request.get(`/v1/geo/layers/${id}/tiles/${revision_id}/${tiles.max_zoom}/${x}/${y}`);
    expect(tile.status()).toBe(200);
    const bytes = (await tile.body()).toString("latin1");
    expect(bytes.length).toBeGreaterThan(500);
    expect(codes.filter((code) => bytes.includes(code))).toEqual([]);
    const found = await (await request.get(`/v1/geo/layers/${id}/selection?${around({ place: CENTER, radius: 500 })}`)).text();
    expect(codes.filter((code) => found.includes(code))).toEqual([]);
  }
  const crashes = await ask<Selection>(request, `/v1/geo/layers/bogota-crashes/selection?${around({ place: CENTER, radius: 20 })}`);
  expect(crashes.feature_ids).toBeNull();
});

test("a question that makes no sense is refused with its reason", async ({ request }) => {
  const circle = around({ place: CENTER, radius: 500 });
  const box = "west=-74.1&east=-74.05&south=4.6&north=4.65";
  const layer = (id: string, rest: string) => `/v1/geo/layers/${id}/${rest}`;
  const refused: [string, number, string][] = [
    [layer("bogota-ovnis", `selection?${circle}`), 400, "GEO_LAYER_UNKNOWN"],
    [layer("cali-census-2018", "selection"), 404, "GEO_LAYER_UNPUBLISHED"],
    [layer(CENSUS, "selection?lon=-74.08&lat=4.6"), 400, "GEO_CIRCLE_INVALID"],
    [layer(CENSUS, "selection?lon=-74.08&lat=4.6&radius_m=9000"), 400, "GEO_RADIUS_TOO_LARGE"],
    [layer(CENSUS, `selection?${circle}&floors=1,3`), 400, "GEO_QUERY_INVALID"],
    [layer("bogota-crashes", `selection?${circle}&hour=30,40`), 400, "GEO_FILTER_INVALID"],
    [layer(CENSUS, `selection?${circle}&revision=20200101T000000Z-0a1b2c3d4e5f`), 404, "GEO_REVISION_UNAVAILABLE"],
    [layer(CENSUS, `hexbins?resolution=9&${box}`), 400, "GEO_HEXBIN_UNSUPPORTED"],
    [layer("bogota-crashes", `hexbins?resolution=9&west=-74&east=-75&south=4.6&north=4.7`), 400, "GEO_BBOX_INVALID"],
    [layer("bogota-ovnis", "tiles/20261201T061100Z-1f52da05f70a/14/0/0"), 404, "GEO_LAYER_NOT_FOUND"],
  ];
  for (const [path, status, code] of refused) {
    const reply = await request.get(path);
    expect([path, reply.status()]).toEqual([path, status]);
    const { error } = (await reply.json()) as { error: { code: string; safe_message: string } };
    expect([path, error.code]).toEqual([path, code]);
    expect(error.safe_message).toMatch(/\.$/);
  }
});

test("another program keeps a reading once, and only the one it saw", async ({ request, baseURL }) => {
  const { revision_id, related_revisions } = await ask<Selection>(request, `/v1/geo/layers/${CENSUS}/selection`);
  const question = "¿Cuánta gente vive cerca?";
  const title = unique("Lectura de otro programa");
  const city_brief = {
    title,
    question,
    selections: [
      { label: "El centro", layer_id: CENSUS, revision_id, circle: { lon: CENTER[0], lat: CENTER[1], radius_m: 500 }, filters: {}, related_revisions },
    ],
  };
  const post = (path: string, data: object, key?: string) =>
    request.post(path, { data, headers: { origin: baseURL!, ...(key && { "Idempotency-Key": key }) } });
  const seen = await post("/v1/geo-briefs/preview", city_brief);
  expect(seen.status(), await seen.text()).toBe(200);
  const { sha256 } = (await seen.json()) as { sha256: string };

  const scope = { question, relationship: "", activity: "", geography: "Bogotá D.C.", as_of: "2026-12-01" };
  const command = { kind: "market", title, content: { owner: "usr_local", scope }, city_brief, preview_sha256: sha256 };
  const key = title.replace(/[^A-Za-z0-9]/g, "-");
  const saved = await Promise.all([1, 2, 3].map(() => post("/v1/geo-briefs", command, key)));
  const cases = await Promise.all(saved.map(async (reply) => [reply.status(), ((await reply.json()) as { case_id: string }).case_id]));
  expect(cases[0][0]).toBe(201);
  expect(new Set(cases.map(([, id]) => id)).size).toBe(1);

  const other = await post("/v1/geo-briefs", { ...command, preview_sha256: "0".repeat(64) }, `${key}-otra`);
  expect(other.status()).toBe(409);
  expect(((await other.json()) as { error: { code: string } }).error.code).toBe("GEO_BRIEF_PREVIEW_CHANGED");
});

test("every page can be used by everyone and fits every screen", async ({ page }) => {
  const near = around({ place: CENTER, radius: 500 });
  const other = `a=${CORNER}`;
  const pages = [
    `/geo?${near}`,
    `/geo?layer=bogota-crashes`,
    `/geo?${near}&${other}`,
    `/geo?tab=table&${near}`,
    `/geo?tab=table&${near}&${other}`,
    `/geo?tab=table&layer=bogota-crashes&severity=CON+MUERTOS`,
    `/geo?tab=review&city=bogota`,
    `/geo?tab=review&city=bogota&layer=${CENSUS}`,
    `/geo/guardar?layer=${CENSUS}&${near}&${other}`,
    `/geo?city=cali`,
  ];
  for (const path of pages) {
    await page.goto(path);
    if (await page.locator("#mapa").count()) await new CityMap(page).drawn();
    for (const width of [1440, 1024, 768, 375]) {
      await page.setViewportSize({ width, height: 812 });
      const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect([path, width, over]).toEqual([path, width, 0]);
    }
    for (const width of [375, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      const { violations } = await new AxeBuilder({ page }).include("main").analyze();
      const found = violations.flatMap(({ id, nodes }) => nodes.map(({ target }) => `${id} ${target}`));
      expect([path, width, ...found]).toEqual([path, width]);
    }
  }
});

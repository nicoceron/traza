/** The map: what it draws, what it counts and every way of asking about another place. */
import { devices } from "@playwright/test";
import {
  CENTER,
  CORNER,
  CityMap,
  apart,
  around,
  expect,
  inside,
  moved,
  painted,
  people,
  records,
  sum,
  tabTo,
  test,
  unlike,
  written,
  type Block,
  type Circle,
  type Colour,
  type Crash,
  type Site,
} from "./geo.js";

test.describe.configure({ mode: "parallel" });

const PAPER: Colour = [255, 255, 255];
const START: Circle = { place: CENTER, radius: 500 };
const blocks = records<Block>("bogota-census-2018");
const crashes = records<Crash>("bogota-crashes");
const facilities = records<Site>("bogota-facilities-2025");

test("each block is painted with the colour of its people, and pale where it was not counted", async ({ page }) => {
  const map = await CityMap.open(page, around(START));
  await map.says(blocks, START);

  const ruler = await map.ruler();
  const spots = blocks.map(({ lon, lat }) => ruler([lon, lat]));
  const free = await map.uncovered(spots);
  const visible = <T>(list: T[]) => list.filter((_, at) => free[at]);
  const colours = await painted(page, visible(spots));
  const legend = await map.legend();
  const counted = new Set(inside(blocks, START));

  let [right, all] = [0, 0];
  for (const [at, block] of visible(blocks).entries()) {
    const { persons } = block;
    if (persons === undefined) continue;
    const { colour } = legend.findLast(({ label }) => Number.parseInt(label) <= persons)!;
    const nearest = legend.toSorted((a, b) => unlike(a.colour, colours[at]) - unlike(b.colour, colours[at]))[0];
    const strength = unlike(colours[at], PAPER) / unlike(colour, PAPER);
    all += 1;
    right += Number(counted.has(block) ? nearest.colour === colour && strength > 0.9 : strength > 0.25 && strength < 0.5);
  }
  expect(all).toBeGreaterThan(150);
  // The name of a zone may be written over a block or two.
  expect(right / all).toBeGreaterThan(0.97);
});

test("under the pointer, each block says how many people it has", async ({ page }) => {
  const map = await CityMap.open(page, around(START));
  const ruler = await map.ruler();
  const known = inside(blocks, { place: CENTER, radius: 300 }).filter((block) => (block.persons ?? 0) > 1);
  for (const { lon, lat, persons } of known.slice(0, 6)) {
    const { x, y } = ruler([lon, lat]);
    await page.mouse.move(x, y);
    await expect(page.getByText(`${written(persons!)} personas`, { exact: true })).toBeVisible();
  }
  await map.press("Ver relieve");
  await expect(map.stage.getByRole("button", { name: "Ver relieve" })).toHaveAttribute("aria-pressed", "true");
  await expect(map.stage.getByText("No es la altura de los edificios")).toBeVisible();
});

test("a click, a drag and a new circle each read another place", async ({ page }) => {
  const map = await CityMap.open(page, around(START));
  let ruler = await map.ruler();
  await page.mouse.click(ruler(CORNER).x, ruler(CORNER).y);
  await map.says(blocks, { place: CORNER, radius: 500 });

  ruler = await map.ruler();
  await map.drag(ruler(CORNER), ruler(CENTER));
  await map.says(blocks, START);

  ruler = await map.ruler();
  await map.drag(ruler(moved(CENTER, 500, 0)), ruler(moved(CENTER, 0, 300)));
  await map.says(blocks, { place: CENTER, radius: 300 });

  ruler = await map.ruler();
  await map.press("Dibujar círculo");
  await expect(map.stage.getByText("Presiona donde va el centro y arrastra hasta el borde.")).toBeVisible();
  const drawn = { place: moved(CENTER, -120, 90), radius: 250 };
  await map.drag(ruler(drawn.place), ruler(moved(drawn.place, 250, 0)));
  await map.says(blocks, drawn);

  await page.goBack();
  await map.drawn();
  await map.says(blocks, { place: CENTER, radius: 300 });
});

test("the keyboard alone reads any place", async ({ page }) => {
  const map = await CityMap.open(page, around(START));
  await tabTo(page, map.stage.getByRole("region", { name: /^Mapa\. Las flechas/ }));
  const still = (await map.center.boundingBox())!;
  // The map glides to its new place, and the circle stays behind.
  await page.keyboard.press("ArrowRight");
  await expect.poll(async () => (await map.center.boundingBox())!.x).toBeLessThan(still.x - 60);
  await map.ruler();
  await page.keyboard.press("ArrowUp");
  await expect.poll(async () => (await map.center.boundingBox())!.y).toBeGreaterThan(still.y + 60);
  await map.ruler();
  await page.keyboard.press("Enter");
  await expect.poll(() => map.circle().place[0]).toBeGreaterThan(CENTER[0]);
  const here = map.circle();
  expect(here.place[1]).toBeGreaterThan(CENTER[1]);
  await map.says(blocks, here);

  await tabTo(page, map.center);
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Shift+ArrowLeft");
  await map.says(blocks, { place: moved(here.place, -250, -50), radius: 500 });
  await expect(page.getByRole("status").filter({ hasText: people(inside(blocks, map.circle())) })).toBeAttached();

  await tabTo(page, map.rim);
  await page.keyboard.press("ArrowLeft");
  await expect(map.rim).toHaveAttribute("aria-valuetext", "450 m");
  await page.keyboard.press("Home");
  await map.says(blocks, { place: moved(here.place, -250, -50), radius: 200 });

  await tabTo(page, page.getByRole("group", { name: "Qué quieres leer" }).getByRole("radio", { name: "Un círculo" }));
  await page.keyboard.press("ArrowRight");
  await expect(map.reading).toContainText(`En toda la capa ${people(blocks)}`);
  await tabTo(page, page.getByRole("link", { name: "Guardar en un caso" }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1, name: "Guardar esta lectura" })).toBeVisible();
});

test("crashes are hexagons from afar, points from near, and a filter changes both", async ({ page }) => {
  const year = new Date().getFullYear();
  const recent = crashes.filter((crash) => crash.year >= 2022 && crash.year <= year);
  const deadly = recent.filter((crash) => crash.severity === "CON MUERTOS");
  const map = await CityMap.open(page, "layer=bogota-crashes");
  await expect(map.reading).toContainText(
    `Entre 2022 y ${year} se registraron ${recent.length} siniestros viales en toda la capa. Hubo muertos en ${deadly.length}`,
  );
  const further = map.stage.getByText("Acerca el mapa para ver cada punto.");
  await expect(async () => {
    await map.press("Alejar");
    await expect(further).toBeVisible({ timeout: 800 });
  }).toPass();
  await expect(map.stage.getByText(/hexágono/).first()).toBeVisible();

  const near = await CityMap.open(page, `layer=bogota-crashes&${around(START)}`);
  await expect(further).toBeHidden();
  const ruler = await near.ruler();
  const found = inside(recent, START);
  await expect(near.reading).toContainText(`${found.length} siniestros viales en este círculo de 500 m`);
  const spots = found.map(({ lon, lat }) => ruler([lon, lat]));
  const legend = await near.legend();
  // The legend goes from the least to the most serious, and so do the points that cover others.
  const least = ["SOLO DANOS", "CON HERIDOS", "CON MUERTOS"];
  const shown = async () => {
    const colours = await painted(page, spots);
    const covers = (crash: Crash) => legend.slice(least.indexOf(crash.severity));
    return found.filter((crash, at) => covers(crash).some(({ colour }) => unlike(colours[at], colour) < 40));
  };
  // The white line around a point may also cover the middle of another one.
  expect((await shown()).length / found.length).toBeGreaterThan(0.8);

  const [worst] = inside(deadly, START);
  const { x, y } = ruler([worst.lon, worst.lat]);
  await page.mouse.move(x, y);
  await expect(page.getByText(`En ${worst.year}`, { exact: true })).toBeVisible();
  await expect(page.getByText(`Entre las ${worst.hour}:00 y las ${worst.hour}:59`)).toBeVisible();
  await page.mouse.move(5, 5);

  await page.getByText("Leer solo una parte").click();
  await page.getByRole("group", { name: "Gravedad" }).getByLabel("Con muertos").check();
  const left = inside(deadly, START).length;
  await expect(near.reading).toContainText(`se registraron ${left} siniestros viales con muertos en este círculo`);
  await expect.poll(async () => (await shown()).length).toBeLessThan(left + 8);
});

test("two places are compared with the same circle", async ({ page }) => {
  const [first, second] = [CORNER, moved(CORNER, 240, -180)].map((place) => ({ place, radius: 300 }));
  const map = await CityMap.open(page, around(first));
  await map.says(blocks, first);
  await map.reading.getByRole("link", { name: "Comparar con otro lugar" }).click();
  await expect(map.reading).toContainText("Este es el lugar A");
  const ruler = await map.ruler();
  await page.mouse.click(ruler(second.place).x, ruler(second.place).y);
  await expect(map.stage.getByRole("img", { name: "Lugar A" })).toBeVisible();
  await expect(map.center).toHaveText("B");

  await expect.poll(() => apart(map.circle().place, second.place)).toBeLessThan(6);
  const [before, after] = [first, map.circle()].map((circle) => sum(inside(blocks, circle), (block) => block.persons));
  const gap = `${written(Math.abs(after - before))} ${after > before ? "más" : "menos"}`;
  await expect(map.reading).toContainText(`En B vivían ${written(after)} personas en 2018, ${gap} que en A.`);
  const metres = Math.round(apart(CORNER, map.circle().place));
  await expect(map.reading).toContainText(`B está a ${metres} m de A, hacia el suroriente.`);

  await page.getByRole("link", { name: "Lectura sin mapa" }).click();
  const row = page.getByRole("row", { name: /^Personas \(2018\)/ });
  await expect(row).toContainText(`${written(before)}`);
  await expect(row).toContainText(`${written(after)}`);
  await expect(row).toContainText(`${gap} en B`);
  await page.getByRole("link", { name: "Dejar de comparar" }).click();
  await expect(page.locator("#lectura")).toContainText(people(inside(blocks, map.circle())));
});

test("a place is found by its name or its coordinates", async ({ page }) => {
  const map = await CityMap.open(page, around({ ...START, radius: 300 }));
  const field = page.getByRole("searchbox", { name: "Ir a un lugar" });
  const clinic = facilities.find(({ name }) => name === "Centro de salud La Mirla")!;
  await field.fill("la mirla");
  await expect(page.getByRole("status").filter({ hasText: "Aparecen 2 lugares para «la mirla»." })).toBeAttached();
  // A person takes a moment to let go of the button, and the list has to be still there.
  await page.getByRole("link", { name: clinic.name }).click({ delay: 150 });
  await map.says(blocks, { place: [clinic.lon, clinic.lat], radius: 300 }, 1);
  await expect(map.reading.getByRole("heading", { level: 2 }).first()).toBeFocused();

  await field.fill(`${CORNER[1]}, ${CORNER[0]}`);
  await page.getByRole("list", { name: /^Lugares para/ }).getByRole("link").click();
  await map.says(blocks, { place: CORNER, radius: 300 }, 1);

  await field.fill("zzz");
  const none = "No hay una zona ni un sitio de Bogotá D.C. que se llame «zzz».";
  await expect(page.locator("#lugares").getByText(none)).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: none })).toBeAttached();
});

test("when the connection fails, the map says what is missing and gets it as soon as it can", async ({ page, context }) => {
  const map = await CityMap.open(page, around(START));
  const missing = map.stage.getByText("Falta una parte del dibujo. Traza la está pidiendo otra vez.");
  await context.setOffline(true);
  await map.press("Alejar");
  await expect(missing).toBeVisible();
  await context.setOffline(false);
  await expect(missing).toBeHidden();
  await map.says(blocks, START);
});

test("the other city has its own places and figures", async ({ page }) => {
  await CityMap.open(page, around(START));
  await page.getByRole("list", { name: "Ciudad" }).getByRole("link", { name: "Medellín" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Mapa de Medellín" })).toBeVisible();
  const map = new CityMap(page);
  await map.drawn();
  const circle: Circle = { place: [-75.5736, 6.2442], radius: 500 };
  await expect(map.reading).toContainText(people(inside(records<Block>("medellin-census-2018"), circle)));
});

test.describe("on a phone", () => {
  const { viewport, userAgent, deviceScaleFactor, isMobile, hasTouch } = devices["iPhone SE (3rd gen)"];
  test.use({ viewport, userAgent, deviceScaleFactor, isMobile, hasTouch });

  test("a touch reads another place and the answer is next to the map", async ({ page }) => {
    const map = await CityMap.open(page, around({ ...START, radius: 300 }));
    const ruler = await map.ruler();
    const place = moved(CENTER, 120, -80);
    await page.touchscreen.tap(ruler(place).x, ruler(place).y);
    await map.says(blocks, { place, radius: 300 }, 12);
    const answer = map.stage.getByText(people(inside(blocks, map.circle())));
    await expect(answer).toBeInViewport({ ratio: 0.9 });

    for (const handle of [map.center, map.rim]) {
      const box = (await handle.boundingBox())!;
      expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  });
});

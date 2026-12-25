/**
 * What the specs of the map share: the invented city, read straight from its files so that every
 * figure is added up a second time, and what a person does on the map.
 */
import { readFileSync } from "node:fs";
import { expect as patient, test as base, type Locator, type Page } from "@playwright/test";

export type Place = [lon: number, lat: number];
export type Circle = { place: Place; radius: number };
type Spot = { x: number; y: number };
export type Colour = [red: number, green: number, blue: number];

export type Row = { lon: number; lat: number };
/** Some blocks have no figures, as DANE does not publish all of them. */
export type Block = Row & { persons?: number; households?: number };
export type Crash = Row & { year: number; hour: number; severity: string; crash_class: string };
export type Site = Row & { name: string; group: string };

/** The middle of Bogotá, where its map opens, and a corner some streets away. */
export const CENTER: Place = [-74.0817, 4.6097];
export const CORNER: Place = [-74.0779, 4.6139];
/** A part of the city about which the invented layers say nothing. */
export const NOWHERE: Place = [-74.05, 4.7];

/** Every record of an invented layer, as its file has it. */
export function records<T extends Row>(layer: string): T[] {
  const file = new URL(`../../crates/geo/sample/geo-${layer}.json`, import.meta.url);
  return (JSON.parse(readFileSync(file, "utf8")) as { rows: T[] }).rows;
}

const EARTH = 6_371_008.8;
const radians = (degrees: number) => (degrees * Math.PI) / 180;

/** Metres between two places, from the straight line that joins them through the ground. */
export function apart(from: Place, to: Place): number {
  const [a, b] = [from, to].map(([lon, lat]) => {
    const [across, up] = [radians(lon), radians(lat)];
    return [Math.cos(up) * Math.cos(across), Math.cos(up) * Math.sin(across), Math.sin(up)];
  });
  return 2 * EARTH * Math.asin(Math.hypot(...a.map((end, axis) => end - b[axis])) / 2);
}

export function inside<T extends Row>(rows: T[], { place, radius }: Circle): T[] {
  return rows.filter(({ lon, lat }) => apart([lon, lat], place) <= radius);
}

/** The place some metres to the east and to the north of another one. */
export function moved([lon, lat]: Place, east: number, north: number): Place {
  const degrees = (metres: number) => (metres / EARTH) * (180 / Math.PI);
  return [lon + degrees(east) / Math.cos(radians(lat)), lat + degrees(north)];
}

export const sum = <T>(rows: T[], of: (row: T) => number | undefined) => rows.reduce((all, row) => all + (of(row) ?? 0), 0);

/** `19450` as people write it in Colombia. */
export const written = (value: number) => String(value).replace(/\B(?=(\d{3})+$)/g, ".");

/** What the census has to say about some blocks. */
export const people = (blocks: Block[]) =>
  `vivían ${written(sum(blocks, (block) => block.persons))} personas en 2018, en ` +
  `${written(sum(blocks, (block) => block.households))} hogares y ${blocks.length} manzanas`;

/** The part of the address that asks for a circle. */
export const around = ({ place, radius }: Circle) => `lon=${place[0]}&lat=${place[1]}&radius_m=${radius}`;

/** Without a screen, the processor draws the map, and it may have much else to do. */
export const expect = patient.configure({ timeout: 30_000 });
const PATIENCE = 240_000;

/** A page that never leaves Traza and never breaks. */
export const test = base.extend({
  page: async ({ page, baseURL }, use, info) => {
    info.setTimeout(PATIENCE);
    const wrong: string[] = [];
    page.on("request", (request) => {
      const { origin, protocol } = new URL(request.url());
      if (protocol.startsWith("http") && origin !== new URL(baseURL!).origin) wrong.push(`asked ${origin}`);
    });
    page.on("pageerror", (error) => wrong.push(error.message));
    await use(page);
    expect(wrong).toEqual([]);
  },
});

const middle = async (locator: Locator): Promise<Spot> => {
  const box = (await locator.boundingBox())!;
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
};

/** The map, used with what a person sees and touches. */
export class CityMap {
  readonly stage: Locator;
  readonly reading: Locator;
  /** The handles of the circle. */
  readonly center: Locator;
  readonly rim: Locator;

  constructor(readonly page: Page) {
    this.stage = page.getByRole("region", { name: "Mapa", exact: true });
    this.reading = page.locator("#lectura");
    this.center = this.stage.getByRole("button", { name: /^Centro del círculo/ });
    this.rim = this.stage.getByRole("slider", { name: "Radio del círculo" });
  }

  static async open(page: Page, query: string): Promise<CityMap> {
    await page.goto(`/geo?${query}`);
    const map = new CityMap(page);
    await map.drawn();
    return map;
  }

  /** Waits until the first drawing is complete. */
  async drawn() {
    await expect(this.page.locator("#mapa[data-ready]")).toBeVisible({ timeout: 90_000 });
    await expect(this.stage.getByText("Cargando el mapa…")).toBeHidden();
  }

  /** The circle that the address of the page asks for. */
  circle(): Circle {
    const asked = new URL(this.page.url()).searchParams;
    const number = (name: string) => Number(asked.get(name));
    return { place: [number("lon"), number("lat")], radius: number("radius_m") };
  }

  /** How to go from a place to the screen, measured on the circle that is drawn. */
  async ruler(): Promise<(place: Place) => Spot> {
    const { place, radius } = this.circle();
    await this.page.locator("#mapa").scrollIntoViewIfNeeded();
    // Until its handles stop, the map is still moving to its place.
    let [from, to]: Spot[] = [];
    await expect(async () => {
      const before = JSON.stringify([from, to]);
      [from, to] = [await middle(this.center), await middle(this.rim)];
      expect(JSON.stringify([from, to])).toBe(before);
    }).toPass({ intervals: [100, 150] });
    const metre = Math.hypot(to.x - from.x, to.y - from.y) / radius;
    return ([lon, lat]) => ({
      x: from.x + radians(lon - place[0]) * Math.cos(radians(place[1])) * EARTH * metre,
      y: from.y - radians(lat - place[1]) * EARTH * metre,
    });
  }

  /** Which of these spots are on the drawing, with nothing over them. */
  async uncovered(spots: Spot[]): Promise<boolean[]> {
    return this.page.evaluate(
      (spots) => spots.map(({ x, y }) => document.elementFromPoint(x, y) instanceof HTMLCanvasElement),
      spots,
    );
  }

  /** The classes of the legend with the colour of each one. */
  async legend(): Promise<{ label: string; colour: Colour }[]> {
    const items = this.stage.getByRole("list").first().getByRole("listitem");
    const read = await items.evaluateAll((items) =>
      items.map((item) => ({
        label: item.textContent!.trim(),
        colour: getComputedStyle(item.querySelector("i")!).backgroundColor.match(/\d+/g)!.map(Number),
      })),
    );
    return read as { label: string; colour: Colour }[];
  }

  /** Waits for the reading of another circle and compares its figures with the ones of the file. */
  async says(blocks: Block[], wanted: Circle, near = 6) {
    await expect(async () => {
      const circle = this.circle();
      expect(circle.radius).toBe(wanted.radius);
      expect(apart(circle.place, wanted.place)).toBeLessThan(near);
      await expect(this.reading).toContainText(people(inside(blocks, circle)), { timeout: 1_000 });
    }).toPass({ timeout: 60_000 });
  }

  async drag(from: Spot, to: Spot) {
    const { mouse } = this.page;
    await mouse.move(from.x, from.y);
    await mouse.down();
    await mouse.move((from.x + to.x) / 2, (from.y + to.y) / 2, { steps: 5 });
    await mouse.move(to.x, to.y, { steps: 5 });
    await mouse.up();
  }

  async press(name: string) {
    await this.stage.getByRole("button", { name, exact: true }).click();
  }
}

/** The colours that some spots of the screen were painted with. */
export async function painted(page: Page, spots: Spot[]): Promise<Colour[]> {
  const picture = (await page.screenshot({ scale: "css" })).toString("base64");
  // Any empty page can open a picture. This one has rules against it.
  const easel = await page.context().newPage();
  const colours = await easel.evaluate(
    async ([picture, spots]) => {
      const image = new Image();
      image.src = `data:image/png;base64,${picture}`;
      await image.decode();
      const pen = new OffscreenCanvas(image.width, image.height).getContext("2d")!;
      pen.drawImage(image, 0, 0);
      return spots.map(({ x, y }) => [...pen.getImageData(Math.round(x), Math.round(y), 1, 1).data.slice(0, 3)]);
    },
    [picture, spots] as const,
  );
  await easel.close();
  return colours as Colour[];
}

/** How far a colour is from another one. */
export const unlike = (one: Colour, other: Colour) => Math.hypot(...one.map((part, at) => part - other[at]));

/** Presses Tab as many times as it takes to arrive somewhere. */
export async function tabTo(page: Page, target: Locator) {
  for (let presses = 0; presses < 80; presses += 1) {
    if (await target.evaluate((element) => element === document.activeElement)) return;
    await page.keyboard.press("Tab");
  }
  throw new Error("the keyboard never got there");
}

let used = 0;
/** A title nobody else writes, so a spec finds its own case among everyone's. */
export function unique(title: string): string {
  used += 1;
  return `${title} ${Date.now().toString(36)}${process.pid.toString(36)}${used}`;
}

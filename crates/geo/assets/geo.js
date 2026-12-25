// Draws the map of a layer and moves the circle that is being read. Every new place is asked
// through the form of the page, so whatever the map can read is also read without it.

import { EAST, NORTH, SOUTH, WEST, apart, away, box, ring, toward } from "./geo-ground.js";
import { counted, hatch, none, style } from "./geo-style.js";
import { tips } from "./geo-tip.js";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const host = $("#mapa");
const set = JSON.parse(host.dataset.map);
const controls = $("#controles");
const search = $(".geo-find form");
const says = $(".geo-says");
const calm = matchMedia("(prefers-reduced-motion: reduce)");

const STEP = 50;
const [least, most] = set.radii;
const allowed = (radius) => Math.min(most, Math.max(least, Math.round(radius / STEP) * STEP));
const six = (value) => Math.round(value * 1e6) / 1e6;
const kilometres = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 });
const distance = (metres) => (metres < 1000 ? `${metres} m` : `${kilometres.format(metres / 1000)} km`);

/* What the page says now --------------------------------------------------- */

let region = $("#lectura");
let now = JSON.parse(region.dataset.reading);
// The circle on the map. It runs ahead of the reading while somebody moves it.
let circle = { place: now.place, radius: now.radius };
let whole = now.whole;
let moving = false;

function circles() {
  if (whole) return [];
  if (!now.from) return [circle];
  const first = { place: now.from, radius: circle.radius, first: true };
  // Until somebody moves it, the circle is still the first place of the comparison.
  return String(now.from) === String(circle.place) ? [first] : [circle, first];
}

const around = () => (whole ? set.drawn : box(circles()));

const polygon = (rings, properties = {}) => ({
  type: "Feature",
  properties,
  geometry: { type: "Polygon", coordinates: rings },
});

async function readJson(address) {
  const reply = await fetch(address, { headers: { accept: "application/json" } }).catch(() => null);
  return reply?.ok ? reply.json() : null;
}

/* The map ------------------------------------------------------------------ */

const locale = {
  "Map.Title": "Mapa. Las flechas lo mueven, más y menos cambian la escala y Entrar pone el círculo en el centro.",
  "ScaleControl.Meters": "m",
  "ScaleControl.Kilometers": "km",
  "CooperativeGesturesHandler.WindowsHelpText": "Usa Ctrl y la rueda para cambiar la escala",
  "CooperativeGesturesHandler.MacHelpText": "Usa ⌘ y la rueda para cambiar la escala",
  "CooperativeGesturesHandler.MobileHelpText": "Usa dos dedos para mover el mapa",
};

function fail(text) {
  const link = Object.assign(document.createElement("a"), { textContent: "Leer lo mismo sin el mapa" });
  link.href = now.links.table;
  link.dataset.place = "table";
  says.replaceChildren(text, " ", link);
  says.classList.add("failed");
  says.hidden = false;
}

// Waits for the first drawing. Returns the parts that failed, to ask for them again.
async function drawn(map) {
  const failures = [];
  let note;
  try {
    await new Promise((done, failed) => {
      note = (event) => (event.sourceId ? failures.push(event) : failed(event.error));
      map.on("error", note);
      map.once("load", done);
    });
  } finally {
    map.off("error", note);
  }
  return failures;
}

async function start() {
  if (!document.createElement("canvas").getContext("webgl2")) throw new Error("no webgl2");
  const [lib] = await Promise.all([import("./maplibre-gl.mjs"), document.fonts.load('500 14px "Archivo"')]);
  const map = new lib.Map({
    container: host,
    style: style(set),
    locale,
    bounds: around(),
    fitBoundsOptions: { padding: 48, maxZoom: 17 },
    // Below this scale there would be nothing to see.
    minZoom: set.points ? 9 : Math.min(set.zooms[0], 11),
    maxZoom: 19,
    maxPitch: 60,
    attributionControl: false,
    renderWorldCopies: false,
    cooperativeGestures: matchMedia("(pointer: coarse)").matches,
  });
  map.addControl(new lib.ScaleControl({ maxWidth: 110 }), "bottom-left");
  run(map, lib, await drawn(map));
}

start().catch((error) => {
  console.error(error);
  fail("Este navegador no pudo dibujar el mapa.");
});

function run(map, lib, failures) {
  // The legend may have taken another height while the letters were loading.
  map.resize();
  if (set.blank) hatch(map, set);
  const data = (id, value) => map.getSource(id).setData(value);
  let drawing = false;
  let relief = false;
  let cut = false;
  let lost = false;
  let again = 0;

  /* Messages over the map */

  const far = () => map.getZoom() < set.zooms[0];
  function message() {
    if (drawing) return "Presiona donde va el centro y arrastra hasta el borde. Con Escape sales sin cambiar nada.";
    if (again) return "Falta una parte del dibujo. Traza la está pidiendo otra vez.";
    if (far() && set.points) return "Acerca el mapa para ver cada punto.";
    if (far()) return `Acerca el mapa para ver esta capa. Las cifras ya incluyen ${whole ? "toda la capa" : "todo el círculo"}.`;
    if (cut) return "Hay demasiados elementos para resaltarlos todos. Las cifras sí los cuentan todos.";
    return "";
  }
  function hint() {
    if (lost) return;
    const text = message();
    if (says.textContent !== text) says.textContent = text;
    says.hidden = !text;
  }

  // A part that failed for a moment is asked again. A layer that is gone is not.
  async function trouble({ error, sourceId }) {
    if (lost || (sourceId !== "layer" && sourceId !== "base")) return;
    const reply = await error?.body?.text().then(JSON.parse).catch(() => null);
    const gone = error?.status === 404 || reply?.error?.code?.startsWith("CAPABILITY");
    if (gone && sourceId === "base") return;
    if (gone) {
      lost = true;
      return fail("Esta capa dejó de estar disponible. Vuelve a cargar la página para saber por qué.");
    }
    clearTimeout(again);
    again = setTimeout(() => {
      again = 0;
      map.once("idle", hint);
      map.refreshTiles(sourceId);
    }, 4000);
    hint();
  }

  /* Handles of the circle */

  function handle(tag, name, label) {
    const element = document.createElement(tag);
    element.className = `geo-handle ${name}`;
    element.setAttribute("aria-label", label);
    return element;
  }
  const middle = handle("button", "middle", "Centro del círculo. Las flechas lo mueven 50 metros, y con Mayúsculas 250.");
  middle.type = "button";
  const rim = handle("div", "rim", "Radio del círculo");
  rim.tabIndex = 0;
  rim.setAttribute("role", "slider");
  rim.setAttribute("aria-valuemin", least);
  rim.setAttribute("aria-valuemax", most);
  const origin = handle("span", "origin", "Lugar A");
  origin.setAttribute("role", "img");
  origin.textContent = "A";
  const center = new lib.Marker({ element: middle, draggable: true });
  const edge = new lib.Marker({ element: rim, draggable: true });
  const first = new lib.Marker({ element: origin });
  let bearing = EAST;

  // Putting a handle again while it is on the map would let go of it in the middle of a drag.
  function show(marker, visible) {
    if (visible === marker.getElement().isConnected) return;
    visible ? marker.addTo(map) : marker.remove();
  }

  function draw() {
    const all = circles();
    data("circle", { ...none, features: all.map((one) => polygon([ring(one)], one.first ? { first: true } : {})) });
    // Features that count whole are marked one by one. The rest fade outside the line.
    const veil = all.length && !(set.whole && !set.points);
    const world = [[-85, -12], [-60, -12], [-60, 20], [-85, 20], [-85, -12]];
    data("veil", veil ? { ...none, features: [polygon([world, ...all.map(ring)])] } : none);
    if (set.points) {
      const inside = { type: "MultiPolygon", coordinates: all.map((one) => [ring(one)]) };
      const opacity = all.length ? ["case", ["within", inside], 1, 0.28] : 1;
      map.setPaintProperty("points", "circle-opacity", opacity);
      map.setPaintProperty("points", "circle-stroke-opacity", opacity);
    }
    const still = Boolean(all[0]?.first);
    middle.textContent = now.from && (still ? "A" : "B");
    middle.classList.toggle("first", still);
    show(center.setLngLat(circle.place), !whole);
    show(edge.setLngLat(away(circle.place, circle.radius, bearing)), !whole);
    show(first.setLngLat(now.from ?? circle.place), all.length > 1);
    rim.setAttribute("aria-valuenow", circle.radius);
    rim.setAttribute("aria-valuetext", distance(circle.radius));
    $("#radio").value = circle.radius;
    $("output", controls).textContent = distance(circle.radius);
  }

  /* Asking for another place */

  let timer;
  // Whether the last question came from the map, so that it stays where the person left it.
  let asked = false;
  function ask(delay = 0) {
    moving = true;
    clearTimeout(timer);
    timer = setTimeout(() => {
      moving = false;
      [controls.elements.lon.value, controls.elements.lat.value] = circle.place.map(six);
      $("#radio").value = circle.radius;
      $('[name="alcance"][value="circulo"]', controls).checked = true;
      asked = true;
      controls.requestSubmit();
    }, delay);
  }

  function put(place, radius = circle.radius) {
    circle = { place, radius: allowed(radius) };
    whole = false;
    draw();
  }

  map.on("click", (event) => {
    if (drawing || event.originalEvent.target.closest(".geo-handle")) return;
    put(event.lngLat.toArray());
    ask();
  });
  center.on("drag", () => {
    moving = true;
    put(center.getLngLat().toArray());
  });
  center.on("dragend", () => ask());
  edge.on("drag", () => {
    moving = true;
    const to = edge.getLngLat().toArray();
    bearing = toward(circle.place, to);
    put(circle.place, apart(circle.place, to));
  });
  edge.on("dragend", () => ask());

  // Runs what a key means and keeps the map from moving with it.
  const keys = (element, work) =>
    element.addEventListener("keydown", (event) => {
      if (work(event) === false) return;
      event.preventDefault();
      event.stopPropagation();
    });
  const WAYS = { ArrowUp: NORTH, ArrowRight: EAST, ArrowDown: SOUTH, ArrowLeft: WEST };
  keys(middle, ({ key, shiftKey }) => {
    if (!(key in WAYS)) return false;
    put(away(circle.place, shiftKey ? 5 * STEP : STEP, WAYS[key]));
    ask(400);
  });
  const TURNS = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 5, PageDown: -5 };
  keys(rim, ({ key }) => {
    const end = { Home: least, End: most }[key];
    if (!end && !(key in TURNS)) return false;
    put(circle.place, end ?? circle.radius + TURNS[key] * STEP);
    ask(400);
  });
  keys(map.getCanvas(), ({ key }) => {
    if (key !== "Enter") return false;
    put(map.getCenter().toArray());
    ask();
  });
  controls.addEventListener("input", (event) => {
    if (event.target.id !== "radio") return;
    circle = { ...circle, radius: Number(event.target.value) };
    draw();
  });

  /* Drawing a circle from its centre */

  const surface = map.getCanvasContainer();
  function under({ clientX, clientY }) {
    const { left, top } = surface.getBoundingClientRect();
    return map.unproject([clientX - left, clientY - top]).toArray();
  }
  function mode(on) {
    drawing = on;
    $('[data-geo="draw"]').setAttribute("aria-pressed", on);
    host.classList.toggle("drawing", on);
    hint();
  }
  for (const kind of ["mousedown", "touchstart", "touchmove"]) {
    const stop = (event) => drawing && (event.preventDefault(), event.stopPropagation());
    surface.addEventListener(kind, stop, { capture: true, passive: false });
  }
  surface.addEventListener("pointerdown", (event) => {
    if (!drawing || event.button || !event.isPrimary) return;
    const before = { circle, whole };
    const from = under(event);
    const start = [event.clientX, event.clientY];
    const quit = new AbortController();
    const listen = (target, kind, work) => target.addEventListener(kind, work, { signal: quit.signal });
    surface.setPointerCapture(event.pointerId);
    moving = true;
    listen(surface, "pointermove", (event) => put(from, apart(from, under(event))));
    listen(surface, "pointerup", (event) => {
      quit.abort();
      // A press without moving is a click, and keeps the radius.
      const still = Math.hypot(event.clientX - start[0], event.clientY - start[1]) < 6;
      put(from, still ? before.circle.radius : apart(from, under(event)));
      mode(false);
      ask();
    });
    const undo = () => {
      quit.abort();
      moving = false;
      ({ circle, whole } = before);
      draw();
    };
    listen(surface, "pointercancel", undo);
    listen(window, "keydown", (event) => event.key === "Escape" && undo());
  });
  addEventListener("keydown", (event) => event.key === "Escape" && drawing && mode(false));

  /* Which features were counted */

  let marked = new Set();
  let turn = 0;
  function dim(on) {
    if (set.points) return;
    map.setPaintProperty("areas", "fill-opacity", on ? ["case", counted, 0.95, 0.3] : 0.92);
    if (set.blank) map.setPaintProperty("blank", "fill-opacity", on ? ["case", counted, 1, 0.3] : 1);
    if (!set.relief) return;
    const color = on ? ["case", counted, set.color, "#dfe7e3"] : set.color;
    map.setPaintProperty("relief", "fill-extrusion-color", color);
  }
  async function count() {
    const mine = ++turn;
    const replies = await Promise.all(now.ids.map(readJson));
    if (mine !== turn) return;
    const known = !replies.includes(null);
    const next = new Set(known ? replies.flatMap((reply) => reply.feature_ids ?? []) : []);
    const mark = (id, counted) => map.setFeatureState({ source: "layer", sourceLayer: set.part, id }, { counted });
    for (const id of marked) if (!next.has(id)) mark(id, false);
    for (const id of next) if (!marked.has(id)) mark(id, true);
    marked = next;
    cut = replies.some((reply) => reply?.feature_ids_truncated);
    dim(known && now.ids.length > 0);
    hint();
  }

  /* Hexagons from afar */

  let shown;
  function explain(key, title, classes) {
    $("p", key).textContent = title;
    const items = classes.map(({ label, color }) => {
      const swatch = document.createElement("i");
      swatch.style.setProperty("--c", color);
      const item = document.createElement("li");
      item.append(swatch, label);
      return item;
    });
    $("ul", key).replaceChildren(...items);
  }
  async function hexagons() {
    const key = $('[data-key="hexagons"]');
    if (!key) return;
    $('[data-key="layer"]').hidden = far();
    key.hidden = !far();
    if (!far()) return;
    const scale = set.scales.findLast((from) => map.getZoom() >= from) ?? 0;
    const address = `${now.hexagons}&zoom=${scale}`;
    if (address === shown) return;
    shown = address;
    const reply = await readJson(address);
    if (address !== shown) return;
    if (!reply) return void (shown = null);
    const { title, classes, ...found } = reply;
    const steps = classes.slice(1).flatMap(({ from, color }) => [from, color]);
    const color = steps.length ? ["step", ["get", "count"], classes[0].color, ...steps] : classes[0].color;
    map.setPaintProperty("hexagons", "fill-color", color);
    if (set.relief) map.setPaintProperty("relief", "fill-extrusion-color", color);
    data("hexagons", found);
    explain(key, title, classes);
  }

  /* A new reading */

  function read() {
    for (const id of ["areas", "edges", "points"]) if (map.getLayer(id)) map.setFilter(id, now.keep);
    if (set.blank) map.setFilter("blank", now.keep ? ["all", set.blank, now.keep] : set.blank);
    if (set.relief && !set.points) map.setFilter("relief", now.keep);
    const spots = now.spots.map(([name, place]) => ({
      type: "Feature",
      properties: { name },
      geometry: { type: "Point", coordinates: place },
    }));
    data("spots", { ...none, features: spots });
    draw();
    count();
    hexagons();
  }

  const fit = (to) => map.fitBounds(to, { padding: 48, maxZoom: 17, animate: !calm.matches });
  // Moves the map only when the circle is out of sight or too small to see.
  function reveal() {
    const [west, south, east, north] = around();
    const view = map.getBounds();
    const inside = view.contains([west, south]) && view.contains([east, north]);
    const wide = (east - west) / (view.getEast() - view.getWest());
    if (whole ? !asked : !inside || (!asked && wide < 0.2)) fit([west, south, east, north]);
  }

  let followed;
  addEventListener(
    "click",
    (event) => {
      if (!event.target.closest?.('a[data-swap="#lectura"]')) return;
      followed = event.target.closest(".geo-find") ? "find" : "read";
    },
    true,
  );

  // The fields of both forms follow the reading, whoever changed it.
  function carry() {
    if (moving) return;
    [controls.elements.lon.value, controls.elements.lat.value] = now.place;
    controls.elements.a.value = now.from ? now.from.join(",") : "";
    $(`[name="alcance"][value="${now.whole ? "capa" : "circulo"}"]`, controls).checked = true;
    for (const field of $$("input[type=hidden]", search)) field.remove();
    for (const [name, value] of new URLSearchParams(now.query)) {
      search.prepend(Object.assign(document.createElement("input"), { type: "hidden", name, value }));
    }
    const words = search.elements.buscar;
    // The places on the list lead to the circle as it was, so they are asked again.
    if (words.value && words === document.activeElement) return search.requestSubmit();
    words.value = "";
    tidy();
  }
  // A list that answers after its field was cleared has nothing left to say.
  const tidy = () => search.elements.buscar.value || $("#lugares").replaceChildren();
  new MutationObserver(tidy).observe($(".geo-find"), { childList: true });

  function answer() {
    const fresh = $("#lectura");
    if (!fresh?.dataset.reading || fresh === region) return;
    region = fresh;
    now = JSON.parse(fresh.dataset.reading);
    if (!moving) {
      circle = { place: now.place, radius: now.radius };
      whole = now.whole;
    }
    for (const link of $$("[data-place]")) link.href = now.links[link.dataset.place] ?? link.href;
    carry();
    read();
    reveal();
    asked = false;
    $("#geo-dicho").textContent = now.said;
    if (!followed) return;
    const title = $("h2", fresh);
    title.focus({ preventScroll: true });
    if (followed === "read" && title.getBoundingClientRect().top < 60) title.scrollIntoView();
    followed = null;
  }
  new MutationObserver(answer).observe($(".geo-read"), { childList: true });

  /* Buttons */

  function stand(on) {
    relief = on;
    $('[data-geo="relief"]').setAttribute("aria-pressed", on);
    $('[data-key="relief"]').hidden = !on;
    const visible = (id, on) => map.getLayer(id) && map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
    visible("relief", on);
    for (const id of ["areas", "edges", "blank", "hexagons"]) visible(id, !on);
    for (const turn of [map.dragRotate, map.touchPitch]) on ? turn.enable() : turn.disable();
    map.easeTo({ pitch: on ? 50 : 0, bearing: on ? -12 : 0, duration: calm.matches ? 0 : 450 });
  }
  const buttons = {
    in: () => map.zoomIn({ animate: !calm.matches }),
    out: () => map.zoomOut({ animate: !calm.matches }),
    center: () => fit(around()),
    draw: () => mode(!drawing),
    relief: () => stand(!relief),
  };
  $(".geo-stage").addEventListener("click", (event) => buttons[event.target.closest("[data-geo]")?.dataset.geo]?.());

  map.dragRotate.disable();
  map.touchPitch.disable();
  map.on("zoom", hint);
  map.on("zoomend", hexagons);
  map.on("error", trouble);
  failures.forEach(trouble);
  tips(map, set.tip, () => drawing);
  for (const tools of $$(".geo-tools, .geo-zoom")) tools.hidden = false;
  read();
  hint();
  map.once("idle", () => (host.dataset.ready = ""));
}

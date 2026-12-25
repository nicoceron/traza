// Draws the layer around the circle that is being read: which features were counted, hexagons from
// afar, the relief, and what has to be said over all of it.

import { circles, steer } from "./geo-circle.js";
import { box } from "./geo-ground.js";
import { parts } from "./geo-parts.js";
import { counted, hatch, none, style } from "./geo-style.js";
import { tips } from "./geo-tip.js";

const stage = document.querySelector(".geo-stage");
const $ = (selector, root = stage) => root.querySelector(selector);
const host = $("#mapa");
const says = $(".geo-says");
const calm = matchMedia("(prefers-reduced-motion: reduce)");

const locale = {
  "Map.Title": "Mapa. Las flechas lo mueven, más y menos cambian la escala y Entrar pone el círculo en el centro.",
  "ScaleControl.Meters": "m",
  "ScaleControl.Kilometers": "km",
  "CooperativeGesturesHandler.WindowsHelpText": "Usa Ctrl y la rueda para cambiar la escala",
  "CooperativeGesturesHandler.MacHelpText": "Usa ⌘ y la rueda para cambiar la escala",
  "CooperativeGesturesHandler.MobileHelpText": "Usa dos dedos para mover el mapa",
};

export async function start(set, view) {
  try {
    run(await open(set, view));
  } catch (error) {
    console.error(error);
    const table = link("Leer lo mismo sin el mapa", view.now.links.table);
    table.dataset.place = "table";
    fail("Este navegador no pudo dibujar el mapa.", table);
  }
}

const around = ({ set, view }) => (view.whole ? set.drawn : box(circles(view)));

async function open(set, view) {
  if (!document.createElement("canvas").getContext("webgl2")) throw new Error("no webgl2");
  const [lib] = await Promise.all([import("./maplibre-gl.mjs"), document.fonts.load('500 14px "Archivo"')]);
  const pieces = parts(lib);
  const map = new lib.Map({
    container: host,
    style: style(set),
    locale,
    bounds: around({ set, view }),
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
  await new Promise((done, failed) => {
    map.on("error", ({ error }) => (console.error(error), failed(error)));
    map.once("style.load", done);
  });
  // The legend may have taken another height while the letters were loading.
  map.resize();
  if (set.blank) hatch(map, set);
  return { lib, map, host, set, view, pieces, drawing: false, complete: false, cut: false };
}

function run(sheet) {
  const { map, set, view, pieces } = sheet;
  sheet.hint = () => hint(sheet);
  const { draw, mode } = steer(sheet);
  const count = counting(sheet);
  const look = looking(sheet);
  function read() {
    keep(sheet);
    draw();
    count();
    look();
  }
  view.draw = draw;
  view.read = () => {
    read();
    if (!view.moving) reveal(sheet);
    view.asked = false;
  };
  pieces.changed = sheet.hint;
  map.on("zoom", sheet.hint);
  map.on("zoomend", look);
  map.once("idle", () => {
    sheet.complete = true;
    host.dataset.ready = "";
    sheet.hint();
  });
  tips(map, set.tip, () => sheet.drawing);
  buttons(sheet, mode);
  read();
  sheet.hint();
}

/* Messages over the map ---------------------------------------------------- */

const link = (textContent, href) => Object.assign(document.createElement("a"), { textContent, href });

// The drawing cannot go on, and the link says where a person can.
function fail(text, way) {
  says.replaceChildren(text, " ", way);
  says.classList.add("failed");
  says.hidden = false;
}

const far = ({ map, set }) => map.getZoom() < set.zooms[0];

function message(sheet) {
  const { drawing, pieces, complete, set, view, cut } = sheet;
  if (drawing) return "Presiona donde va el centro y arrastra hasta el borde. Con Escape sales sin cambiar nada.";
  if (pieces.late) return "Falta una parte del dibujo. Traza la está pidiendo otra vez.";
  if (!complete) return "Cargando el mapa…";
  if (far(sheet) && set.points) return "Acerca el mapa para ver cada punto.";
  if (far(sheet)) {
    const read = view.whole ? "toda la capa" : "todo el círculo";
    return `Acerca el mapa para ver esta capa. Las cifras ya incluyen ${read}.`;
  }
  if (cut) return "Hay demasiados elementos para resaltarlos todos. Las cifras sí los cuentan todos.";
  return "";
}

function hint(sheet) {
  if (says.classList.contains("failed")) return;
  if (sheet.pieces.gone) {
    // An empty address is always the one of the page, which then says why.
    return fail("Esta capa cambió o ya no se puede leer.", link("Volver a cargar la página", ""));
  }
  const text = message(sheet);
  if (says.textContent !== text) says.textContent = text;
  says.hidden = !text;
}

/* What is drawn ------------------------------------------------------------ */

// Leaves out what the filters leave out, and names the nearest places.
function keep({ map, set, view }) {
  const { keep, spots } = view.now;
  for (const id of ["areas", "edges", "points"]) if (map.getLayer(id)) map.setFilter(id, keep);
  if (set.blank) map.setFilter("blank", keep ? ["all", set.blank, keep] : set.blank);
  if (set.relief && !set.points) map.setFilter("relief", keep);
  const named = spots.map(([name, place]) => ({
    type: "Feature",
    properties: { name },
    geometry: { type: "Point", coordinates: place },
  }));
  map.getSource("spots").setData({ ...none, features: named });
}

// Marks what was counted. The server says which features, so the drawing and the figures agree.
function counting(sheet) {
  const { map, set, view, pieces } = sheet;
  const mark = (id, counted) => map.setFeatureState({ source: "layer", sourceLayer: set.part, id }, { counted });
  let marked = new Set();
  let asking = new AbortController();

  function dim(on) {
    if (set.points) return;
    map.setPaintProperty("areas", "fill-opacity", on ? ["case", counted, 0.95, 0.3] : 0.92);
    if (set.blank) map.setPaintProperty("blank", "fill-opacity", on ? ["case", counted, 1, 0.3] : 1);
    if (!set.relief) return;
    const color = on ? ["case", counted, set.color, "#dfe7e3"] : set.color;
    map.setPaintProperty("relief", "fill-extrusion-color", color);
  }

  return async () => {
    asking.abort();
    const { signal } = (asking = new AbortController());
    const replies = await Promise.all(view.now.ids.map((address) => pieces.json(address, signal)));
    if (signal.aborted || !replies.every(Boolean)) return;
    const next = new Set(replies.flatMap((reply) => reply.feature_ids ?? []));
    for (const id of marked) if (!next.has(id)) mark(id, false);
    for (const id of next) if (!marked.has(id)) mark(id, true);
    marked = next;
    sheet.cut = replies.some((reply) => reply.feature_ids_truncated);
    dim(replies.length > 0);
    sheet.hint();
  };
}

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

// Hexagons from afar, for the layers with more points than anybody can tell apart.
function looking(sheet) {
  const { map, set, view, pieces } = sheet;
  const key = $('[data-key="hexagons"]');
  let shown;
  let asking = new AbortController();
  return async () => {
    if (!key) return;
    $('[data-key="layer"]').hidden = far(sheet);
    key.hidden = !far(sheet);
    const scale = set.scales.findLast((from) => map.getZoom() >= from) ?? 0;
    const address = `${view.now.hexagons}&zoom=${scale}`;
    if (key.hidden || address === shown) return;
    shown = address;
    asking.abort();
    const { signal } = (asking = new AbortController());
    const reply = await pieces.json(address, signal);
    if (!reply || signal.aborted) return;
    const { title, classes, ...found } = reply;
    const steps = classes.slice(1).flatMap(({ from, color }) => [from, color]);
    const color = steps.length ? ["step", ["get", "count"], classes[0].color, ...steps] : classes[0].color;
    map.setPaintProperty("hexagons", "fill-color", color);
    if (set.relief) map.setPaintProperty("relief", "fill-extrusion-color", color);
    map.getSource("hexagons").setData(found);
    explain(key, title, classes);
  };
}

/* What the map shows ------------------------------------------------------- */

const fit = ({ map }, to) => map.fitBounds(to, { padding: 48, maxZoom: 17, animate: !calm.matches });

// Moves the map only when the circle is out of sight or too small to see.
function reveal(sheet) {
  const { map, view } = sheet;
  const [west, south, east, north] = around(sheet);
  const seen = map.getBounds();
  const inside = seen.contains([west, south]) && seen.contains([east, north]);
  const wide = (east - west) / (seen.getEast() - seen.getWest());
  const lost = view.whole ? !view.asked : !inside || (!view.asked && wide < 0.2);
  if (lost) fit(sheet, [west, south, east, north]);
}

function stand({ map }, on) {
  $('[data-key="relief"]').hidden = !on;
  const visible = (id, on) => map.getLayer(id) && map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
  visible("relief", on);
  for (const id of ["areas", "edges", "blank", "hexagons"]) visible(id, !on);
  for (const turn of [map.dragRotate, map.touchPitch]) on ? turn.enable() : turn.disable();
  map.easeTo({ pitch: on ? 50 : 0, bearing: on ? -12 : 0, duration: calm.matches ? 0 : 450 });
}

function buttons(sheet, mode) {
  const { map } = sheet;
  const animate = !calm.matches;
  const work = {
    in: () => map.zoomIn({ animate }),
    out: () => map.zoomOut({ animate }),
    center: () => fit(sheet, around(sheet)),
    draw: () => mode(!sheet.drawing),
    relief: (button) => {
      const on = button.getAttribute("aria-pressed") !== "true";
      button.setAttribute("aria-pressed", on);
      stand(sheet, on);
    },
  };
  stage.addEventListener("click", (event) => {
    const button = event.target.closest("[data-geo]");
    if (button) work[button.dataset.geo](button);
  });
  map.dragRotate.disable();
  map.touchPitch.disable();
  for (const tools of stage.querySelectorAll(".geo-tools, .geo-zoom")) tools.hidden = false;
}

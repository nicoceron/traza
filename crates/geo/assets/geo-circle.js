// The circle on the map: its line, its handles and every way of moving it, with a pointer, with a
// finger or with the keyboard.

import { EAST, NORTH, SOUTH, WEST, apart, away, distance, ring, toward } from "./geo-ground.js";
import { none } from "./geo-style.js";

const STEP = 50;

// The circles to draw. The first place of a comparison keeps the radius of the other.
export function circles({ now, circle, whole }) {
  if (whole) return [];
  if (!now.from) return [circle];
  const first = { place: now.from, radius: circle.radius, first: true };
  // Until somebody moves it, the circle is still the first place of the comparison.
  return String(now.from) === String(circle.place) ? [first] : [circle, first];
}

const polygon = (rings, properties = {}) => ({
  type: "Feature",
  properties,
  geometry: { type: "Polygon", coordinates: rings },
});

function lines({ map, set }, all) {
  const data = (id, features) => map.getSource(id).setData({ ...none, features });
  data("circle", all.map((one) => polygon([ring(one)], one.first ? { first: true } : {})));
  // Features that count whole are marked one by one. The rest fade outside the line.
  const veil = all.length > 0 && !(set.whole && !set.points);
  const world = [[-85, -12], [-60, -12], [-60, 20], [-85, 20], [-85, -12]];
  data("veil", veil ? [polygon([world, ...all.map(ring)])] : []);
  if (!set.points) return;
  const inside = { type: "MultiPolygon", coordinates: all.map((one) => [ring(one)]) };
  const opacity = all.length ? ["case", ["within", inside], 1, 0.28] : 1;
  map.setPaintProperty("points", "circle-opacity", opacity);
  map.setPaintProperty("points", "circle-stroke-opacity", opacity);
}

function handle(tag, name, label, attributes) {
  const element = document.createElement(tag);
  element.className = `geo-handle ${name}`;
  element.setAttribute("aria-label", label);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  return element;
}

// The centre, a point of the rim for the radius, and the letter of the first place.
function handles({ lib, map, set, view }) {
  const [least, most] = set.radii;
  const help = "Centro del círculo. Las flechas lo mueven 50 metros, y con Mayúsculas 250.";
  const slider = { role: "slider", tabindex: 0, "aria-valuemin": least, "aria-valuemax": most };
  const marker = (element, draggable) => new lib.Marker({ element, draggable });
  const center = marker(handle("button", "middle", help, { type: "button" }), true);
  const edge = marker(handle("div", "rim", "Radio del círculo", slider), true);
  const origin = marker(handle("span", "origin", "Lugar A", { role: "img" }), false);
  origin.getElement().textContent = "A";

  // Putting a handle again while it is on the map would let go of it in the middle of a drag.
  function show(marker, place, visible) {
    marker.setLngLat(place);
    if (visible === marker.getElement().isConnected) return;
    visible ? marker.addTo(map) : marker.remove();
  }
  function follow(all, bearing) {
    const { circle, now, whole } = view;
    const still = Boolean(all[0]?.first);
    const middle = center.getElement();
    middle.textContent = now.from && (still ? "A" : "B");
    middle.classList.toggle("first", still);
    show(center, circle.place, !whole);
    show(edge, away(circle.place, circle.radius, bearing), !whole);
    show(origin, now.from ?? circle.place, all.length > 1);
    edge.getElement().setAttribute("aria-valuenow", circle.radius);
    edge.getElement().setAttribute("aria-valuetext", distance(circle.radius));
  }
  return { center, edge, follow };
}

// Runs what a key means and keeps the map from moving with it.
const keys = (element, work) =>
  element.addEventListener("keydown", (event) => {
    if (work(event) === false) return;
    event.preventDefault();
    event.stopPropagation();
  });

const WAYS = { ArrowUp: NORTH, ArrowRight: EAST, ArrowDown: SOUTH, ArrowLeft: WEST };
const TURNS = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1, PageUp: 5, PageDown: -5 };

function keyboard({ map, set, view }, { center, edge }, put, ask) {
  const [least, most] = set.radii;
  keys(center.getElement(), ({ key, shiftKey }) => {
    if (!(key in WAYS)) return false;
    put(away(view.circle.place, shiftKey ? 5 * STEP : STEP, WAYS[key]));
    ask(400);
  });
  keys(edge.getElement(), ({ key }) => {
    const end = { Home: least, End: most }[key];
    if (!end && !(key in TURNS)) return false;
    put(view.circle.place, end ?? view.circle.radius + TURNS[key] * STEP);
    ask(400);
  });
  keys(map.getCanvas(), ({ key }) => {
    if (key !== "Enter") return false;
    put(map.getCenter().toArray());
    ask();
  });
}

// Drawing a circle from its centre to its rim. Returns how to begin and to leave.
function tracing(sheet, put, ask, undo) {
  const { map, host, view } = sheet;
  const surface = map.getCanvasContainer();
  const under = ({ clientX, clientY }) => {
    const { left, top } = surface.getBoundingClientRect();
    return map.unproject([clientX - left, clientY - top]).toArray();
  };
  function mode(on) {
    sheet.drawing = on;
    host.classList.toggle("drawing", on);
    document.querySelector('[data-geo="draw"]').setAttribute("aria-pressed", on);
    sheet.hint();
  }
  for (const kind of ["mousedown", "touchstart", "touchmove"]) {
    const stop = (event) => sheet.drawing && (event.preventDefault(), event.stopPropagation());
    surface.addEventListener(kind, stop, { capture: true, passive: false });
  }
  surface.addEventListener("pointerdown", (event) => {
    if (!sheet.drawing || event.button || !event.isPrimary) return;
    const { radius } = view.circle;
    const from = under(event);
    const start = [event.clientX, event.clientY];
    const quit = new AbortController();
    const listen = (target, kind, work) => target.addEventListener(kind, work, { signal: quit.signal });
    const leave = () => (quit.abort(), undo());
    surface.setPointerCapture(event.pointerId);
    view.moving = true;
    listen(surface, "pointermove", (event) => put(from, apart(from, under(event))));
    listen(surface, "pointerup", (event) => {
      quit.abort();
      // A press without moving is a click, and keeps the radius.
      const still = Math.hypot(event.clientX - start[0], event.clientY - start[1]) < 6;
      put(from, still ? radius : apart(from, under(event)));
      mode(false);
      ask();
    });
    listen(surface, "pointercancel", leave);
    listen(window, "keydown", (event) => event.key === "Escape" && leave());
  });
  addEventListener("keydown", (event) => event.key === "Escape" && sheet.drawing && mode(false));
  return mode;
}

// Puts the circle on the map. Returns how to draw it and how to change the mode of drawing one.
export function steer(sheet) {
  const { map, set, view } = sheet;
  const [least, most] = set.radii;
  const grips = handles(sheet);
  let bearing = EAST;
  let timer;

  function draw() {
    const all = circles(view);
    lines(sheet, all);
    grips.follow(all, bearing);
  }
  function put(place, radius = view.circle.radius) {
    const allowed = Math.min(most, Math.max(least, Math.round(radius / STEP) * STEP));
    Object.assign(view, { circle: { place, radius: allowed }, whole: false, moving: true });
    view.fields();
    draw();
  }
  function ask(delay = 0) {
    clearTimeout(timer);
    timer = setTimeout(view.ask, delay);
  }

  map.on("click", (event) => {
    if (sheet.drawing || event.originalEvent.target.closest(".geo-handle")) return;
    put(event.lngLat.toArray());
    ask();
  });
  grips.center.on("drag", () => put(grips.center.getLngLat().toArray()));
  grips.edge.on("drag", () => {
    const { place } = view.circle;
    const to = grips.edge.getLngLat().toArray();
    bearing = toward(place, to);
    put(place, apart(place, to));
  });
  for (const grip of [grips.center, grips.edge]) grip.on("dragend", () => ask());
  keyboard(sheet, grips, put, ask);
  const mode = tracing(sheet, put, ask, () => (view.settle(), draw()));
  return { draw, mode };
}

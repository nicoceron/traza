// Follows what a person reads on the page of the map: the fields, the links and the sentence under
// the drawing. The map asks for every place through the form of the page, so whatever it can read
// is also read without it.

import { distance } from "./geo-ground.js";
import { start } from "./geo-map.js";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const set = JSON.parse($("#mapa").dataset.map);
const controls = $("#controles");
const search = $(".geo-find form");
const said = $("#geo-dicho");
const narrow = matchMedia("(max-width: 56rem)");
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const { lon, lat, a: first, radius_m: radius, alcance: scope } = controls.elements;
const six = (value) => Math.round(value * 1e6) / 1e6;

let region = $("#lectura");

// What is read now and the circle, which runs ahead of it while somebody moves it. The map says
// what to do when either changes.
const view = {
  now: JSON.parse(region.dataset.reading),
  // Whether the last question came from the map, so that it stays where the person left it.
  asked: false,
  draw() {},
  read() {},

  // Takes the circle back to what was read.
  settle() {
    const { place, radius, whole } = view.now;
    Object.assign(view, { circle: { place, radius }, whole, moving: false });
    view.fields();
  },
  fields() {
    radius.value = view.circle.radius;
    $("output", controls).textContent = distance(view.circle.radius);
  },
  ask() {
    view.asked = true;
    [lon.value, lat.value] = view.circle.place.map(six);
    scope.value = "circulo";
    controls.requestSubmit();
  },
};
view.settle();

// Until it is asked, no answer may move the circle that somebody is moving.
radius.addEventListener("input", () => {
  Object.assign(view, { circle: { ...view.circle, radius: Number(radius.value) }, moving: true });
  view.fields();
  view.draw();
});
controls.addEventListener("submit", () => (view.moving = false));

/* A new reading ------------------------------------------------------------ */

// The link that was followed to the new reading, which decides where the page goes.
let followed;
addEventListener(
  "click",
  (event) => {
    if (!event.target.closest?.('a[data-swap="#lectura"]')) return;
    followed = event.target.closest(".geo-find") ? "find" : "read";
  },
  true,
);

// A list that answers after its field was cleared has nothing left to say.
const tidy = () => search.elements.buscar.value || $("#lugares").replaceChildren();

// The fields of both forms follow the reading, whoever changed it.
function carry() {
  const { place, from, whole, query } = view.now;
  [lon.value, lat.value] = place;
  first.value = from ? from.join(",") : "";
  scope.value = whole ? "capa" : "circulo";
  for (const field of $$("input[type=hidden]", search)) field.remove();
  for (const [name, value] of new URLSearchParams(query)) {
    search.prepend(Object.assign(document.createElement("input"), { type: "hidden", name, value }));
  }
  const words = search.elements.buscar;
  // The places on the list lead to the circle as it was, so they are asked again.
  if (words.value && words === document.activeElement) return search.requestSubmit();
  words.value = "";
  tidy();
}

function answer() {
  const fresh = $("#lectura");
  if (!fresh?.dataset.reading || fresh === region) return;
  region = fresh;
  view.now = JSON.parse(fresh.dataset.reading);
  // The figures and the drawing have to come from the same edition.
  if (view.now.revision !== set.revision) return location.reload();
  if (!view.moving) {
    view.settle();
    carry();
  }
  for (const link of $$("[data-place]")) link.href = view.now.links[link.dataset.place] ?? link.href;
  said.textContent = view.now.said;
  // On a phone, whoever touched the map may have the answer just out of sight.
  if (view.asked && narrow.matches) said.scrollIntoView({ block: "nearest", behavior: calm.matches ? "auto" : "smooth" });
  view.read();
  if (!followed) return;
  const title = $("h2", fresh);
  title.focus({ preventScroll: true });
  if (followed === "read" && title.getBoundingClientRect().top < 60) title.scrollIntoView();
  followed = null;
}

new MutationObserver(answer).observe($(".geo-read"), { childList: true });
new MutationObserver(tidy).observe($(".geo-find"), { childList: true });

start(set, view);

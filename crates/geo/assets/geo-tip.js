// What is under the pointer, in a few words beside it.

const number = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 1 });

// Sources write many names in capitals.
function title(text) {
  if (/\p{Ll}/u.test(text)) return text;
  const words = /(^|\s)(?!(?:de|del|la|las|el|los|y|en|al)\s)(\p{L})/gu;
  return text.toLocaleLowerCase("es").replace(words, (_, gap, letter) => gap + letter.toLocaleUpperCase("es"));
}

// One line of the server's recipe filled with the values of a feature. `null` leaves it out.
function line({ of, text, one, names, blank, above, title: raised, plain }, values) {
  if (!of) return text;
  const value = values[of];
  if (value === undefined || value === null) return blank;
  if (names) return names[value];
  if (raised) return title(String(value));
  if (above !== undefined && !(value > above)) return null;
  if (one && value === 1) return one;
  return text.replaceAll("{}", plain ? value : number.format(value));
}

const box = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });

// Shows the tip while the pointer is over something, except when it is busy with the circle.
export function tips(map, recipe, busy) {
  const tip = Object.assign(document.createElement("div"), { className: "tip" });
  const layers = ["points", "relief", "hexagons", "areas"].filter((id) => map.getLayer(id));

  function place({ clientX: x, clientY: y }) {
    const { width, height } = tip.getBoundingClientRect();
    tip.style.left = `${Math.max(8, Math.min(x + 14, innerWidth - width - 8))}px`;
    tip.style.top = `${y - height - 14 < 8 ? y + 20 : y - height - 14}px`;
  }

  map.on("mousemove", ({ point, originalEvent }) => {
    const [found] = busy() || originalEvent.buttons ? [] : map.queryRenderedFeatures(point, { layers });
    if (!found) return tip.remove();
    const values = found.properties;
    const [first, ...rest] =
      found.source === "hexagons"
        ? [number.format(values.count), "En este hexágono"]
        : recipe.map((part) => line(part, values)).filter(Boolean);
    tip.replaceChildren(box("b", first), ...rest.map((text) => box("div", text)));
    document.body.append(tip);
    place(originalEvent);
  });
  for (const kind of ["mouseout", "movestart"]) map.on(kind, () => tip.remove());
}

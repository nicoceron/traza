// What the map draws, from the ground up. The colours of a layer come from the server, which also
// writes its legend.

export const none = { type: "FeatureCollection", features: [] };
export const counted = ["boolean", ["feature-state", "counted"], false];

const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const absolute = (path) => location.origin + path;
// Tiles are asked through geo-parts.js, which knows what to do when one fails.
const vector = (name, { tiles, zooms: [minzoom, maxzoom] }) => ({ type: "vector", tiles: [`${name}:/${tiles}`], minzoom, maxzoom });
const shapes = (data = none) => ({ type: "geojson", data });
const LAND = "#f8faf9";

function ground(set) {
  const base = (layer) => ({ source: "base", "source-layer": set.base.part, ...layer });
  return [
    { id: "sea", type: "background", paint: { "background-color": token("--mist") } },
    { id: "land", type: "fill", source: "outlines", paint: { "fill-color": LAND } },
    { id: "limits", type: "line", source: "outlines", paint: { "line-color": token("--rule"), "line-width": 1.2 } },
    ...(set.base && !set.base.above
      ? [
          base({ id: "blocks", type: "fill", paint: { "fill-color": "#e4ece7" } }),
          base({ id: "streets", type: "line", paint: { "line-color": LAND, "line-width": 1 } }),
        ]
      : []),
  ];
}

function areas(set) {
  const width = (usual, marked) => ["case", counted, marked, usual];
  return [
    { id: "areas", type: "fill", paint: { "fill-color": set.color, "fill-opacity": 0.92 } },
    {
      id: "edges",
      type: "line",
      paint: {
        "line-color": ["case", counted, token("--ink"), token("--paper")],
        "line-width": ["interpolate", ["linear"], ["zoom"], 11, 0.2, 14, width(0.6, 0.9), 17, width(1, 1.6)],
      },
    },
  ].map((layer) => ({ source: "layer", "source-layer": set.part, ...layer }));
}

// From afar there would be more points than anybody can tell apart, so hexagons count them.
const hexagons = (set) => ({
  id: "hexagons",
  type: "fill",
  source: "hexagons",
  maxzoom: set.zooms[0],
  paint: { "fill-opacity": 0.85, "fill-outline-color": token("--paper") },
});

function points(set) {
  const { size, order } = set.rank;
  return {
    id: "points",
    type: "circle",
    source: "layer",
    "source-layer": set.part,
    minzoom: set.zooms[0],
    layout: { "circle-sort-key": order },
    paint: {
      "circle-color": set.color,
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 12, ["*", 2.6, size], 14, ["*", 3.6, size], 18, ["*", 8, size]],
      "circle-stroke-color": token("--paper"),
      "circle-stroke-width": 1,
    },
  };
}

function relief(set) {
  const from = set.points
    ? { source: "hexagons", maxzoom: set.zooms[0] }
    : { source: "layer", "source-layer": set.part };
  return {
    ...from,
    id: "relief",
    type: "fill-extrusion",
    layout: { visibility: "none" },
    paint: {
      "fill-extrusion-color": set.points ? token("--r3") : set.color,
      "fill-extrusion-base": set.relief.base,
      "fill-extrusion-height": set.relief.height,
      "fill-extrusion-opacity": 0.94,
    },
  };
}

function circles() {
  const line = (color) => ({ "line-color": token(color), "line-width": 2.5 });
  return [
    { id: "circle", type: "line", source: "circle", filter: ["!", ["has", "first"]], paint: line("--boundary") },
    {
      id: "circle-first",
      type: "line",
      source: "circle",
      filter: ["has", "first"],
      paint: { ...line("--river"), "line-dasharray": [2.4, 1.4] },
    },
  ];
}

function names() {
  const text = { "text-field": ["get", "name"], "text-font": ["Archivo"], "text-max-width": 9 };
  const paint = { "text-color": token("--ink"), "text-halo-color": token("--paper"), "text-halo-width": 1.6 };
  return [
    {
      id: "names",
      type: "symbol",
      source: "names",
      layout: { ...text, "text-size": ["interpolate", ["linear"], ["zoom"], 11, 11, 15, 15], "text-padding": 8 },
      paint,
    },
    {
      id: "spots",
      type: "symbol",
      source: "spots",
      minzoom: 14,
      layout: {
        ...text,
        "text-size": 12,
        "text-variable-anchor": ["left", "right", "top", "bottom"],
        "text-radial-offset": 0.9,
        "text-justify": "auto",
      },
      paint,
    },
  ];
}

export function style(set) {
  const over = { "line-color": token("--ink"), "line-opacity": 0.22, "line-width": 0.7 };
  return {
    version: 8,
    sources: {
      outlines: shapes(absolute(set.outlines)),
      ...(set.base && { base: vector("base", set.base) }),
      layer: vector("layer", set),
      hexagons: shapes(),
      veil: shapes(),
      circle: shapes(),
      names: shapes(set.names ? absolute(set.names) : none),
      spots: shapes(),
    },
    layers: [
      ...ground(set),
      ...(set.points ? [hexagons(set)] : areas(set)),
      // Zones cover the ground, so the streets go over them.
      ...(set.base?.above
        ? [{ id: "streets", type: "line", source: "base", "source-layer": set.base.part, paint: over }]
        : []),
      { id: "veil", type: "fill", source: "veil", paint: { "fill-color": token("--paper"), "fill-opacity": 0.66 } },
      ...(set.points ? [points(set)] : []),
      ...(set.relief ? [relief(set)] : []),
      ...circles(),
      ...names(),
    ],
  };
}

// Lines across what the source left without a value, so that it never looks like a low value.
export function hatch(map, set) {
  const side = 16;
  const canvas = Object.assign(document.createElement("canvas"), { width: side, height: side });
  const pen = canvas.getContext("2d");
  pen.strokeStyle = "#a9b8b0";
  pen.lineWidth = 2;
  for (const start of [-side, 0, side]) {
    pen.moveTo(start, side);
    pen.lineTo(start + side, 0);
  }
  pen.stroke();
  map.addImage("hatch", pen.getImageData(0, 0, side, side), { pixelRatio: 2 });
  const paint = { "fill-pattern": "hatch" };
  const layer = { id: "blank", type: "fill", source: "layer", "source-layer": set.part, filter: set.blank, paint };
  map.addLayer(layer, "edges");
}

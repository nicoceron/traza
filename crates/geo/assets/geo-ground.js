// Places, distances and circles, on the same sphere the server measures them on.

const EARTH = 6371008.8;
const RAD = Math.PI / 180;
const SIDES = 128;

export const NORTH = 0;
export const EAST = Math.PI / 2;
export const SOUTH = Math.PI;
export const WEST = -Math.PI / 2;

// The place at some metres from another one, in the direction of an angle from the north.
export function away([lon, lat], metres, bearing) {
  const reach = metres / EARTH;
  const from = lat * RAD;
  const to = Math.asin(Math.sin(from) * Math.cos(reach) + Math.cos(from) * Math.sin(reach) * Math.cos(bearing));
  const across = Math.sin(bearing) * Math.sin(reach) * Math.cos(from);
  const turn = Math.atan2(across, Math.cos(reach) - Math.sin(from) * Math.sin(to));
  return [lon + turn / RAD, to / RAD];
}

export function apart([lonA, latA], [lonB, latB]) {
  const lat = Math.sin(((latB - latA) * RAD) / 2);
  const lon = Math.sin(((lonB - lonA) * RAD) / 2);
  const h = lat * lat + Math.cos(latA * RAD) * Math.cos(latB * RAD) * lon * lon;
  return 2 * EARTH * Math.asin(Math.min(1, Math.sqrt(h)));
}

const kilometres = new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 });

// `450 m` or `1,5 km`.
export const distance = (metres) => (metres < 1000 ? `${metres} m` : `${kilometres.format(metres / 1000)} km`);

export const toward = ([lonA, latA], [lonB, latB]) =>
  Math.atan2((lonB - lonA) * Math.cos(latA * RAD), latB - latA);

// The line of a circle, against the clock and closed.
export const ring = ({ place, radius }) =>
  Array.from({ length: SIDES + 1 }, (_, side) => away(place, radius, (-2 * Math.PI * (side % SIDES)) / SIDES));

// The box that holds some circles.
export function box(circles) {
  const ends = circles.flatMap(({ place, radius }) =>
    [NORTH, EAST, SOUTH, WEST].map((bearing) => away(place, radius, bearing)),
  );
  const [lons, lats] = [0, 1].map((axis) => ends.map((end) => end[axis]));
  return [Math.min(...lons), Math.min(...lats), Math.max(...lons), Math.max(...lats)];
}

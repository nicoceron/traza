//! Distances and areas on the ground.
//!
//! Distances follow the great circle. Areas are measured on the plane of MAGNA-SIRGAS origen
//! nacional (EPSG:9377), the official projection of Colombia, and the part of a polygon inside a
//! circle is exact: the circle is never replaced by a polygon of many sides.

use std::{f64::consts::PI, sync::LazyLock};

/// Longitude and latitude in degrees.
pub type Place = [f64; 2];
/// Metres to the east and to the north.
pub type Metres = [f64; 2];

const EARTH_RADIUS: f64 = 6_371_008.8;

/// Great-circle distance in metres.
pub fn distance(a: Place, b: Place) -> f64 {
    let (lat_a, lat_b) = (a[1].to_radians(), b[1].to_radians());
    let half_lat = ((lat_b - lat_a) / 2.0).sin();
    let half_lon = ((b[0] - a[0]).to_radians() / 2.0).sin();
    let h = half_lat * half_lat + lat_a.cos() * lat_b.cos() * half_lon * half_lon;
    2.0 * EARTH_RADIUS * h.sqrt().min(1.0).asin()
}

/// Constants of the transverse Mercator series on the GRS80 ellipsoid.
struct Projection {
    eccentricity: f64,
    /// Radius of the rectifying sphere times the scale at the central meridian.
    radius: f64,
    series: [f64; 4],
    origin_north: f64,
}

const CENTRAL_MERIDIAN: f64 = -73.0;
const ORIGIN_LATITUDE: f64 = 4.0;
const SCALE: f64 = 0.9992;
const FALSE_EAST: f64 = 5_000_000.0;
const FALSE_NORTH: f64 = 2_000_000.0;

static PROJECTION: LazyLock<Projection> = LazyLock::new(|| {
    let flattening: f64 = 1.0 / 298.257_222_101;
    let n = flattening / (2.0 - flattening);
    let (n2, n3, n4) = (n * n, n * n * n, n * n * n * n);
    let mut projection = Projection {
        eccentricity: (flattening * (2.0 - flattening)).sqrt(),
        radius: SCALE * 6_378_137.0 / (1.0 + n) * (1.0 + n2 / 4.0 + n4 / 64.0),
        series: [
            n / 2.0 - 2.0 * n2 / 3.0 + 5.0 * n3 / 16.0 + 41.0 * n4 / 180.0,
            13.0 * n2 / 48.0 - 3.0 * n3 / 5.0 + 557.0 * n4 / 1440.0,
            61.0 * n3 / 240.0 - 103.0 * n4 / 140.0,
            49_561.0 * n4 / 161_280.0,
        ],
        origin_north: 0.0,
    };
    projection.origin_north = projection.apply([CENTRAL_MERIDIAN, ORIGIN_LATITUDE])[1];
    projection
});

impl Projection {
    fn apply(&self, [lon, lat]: Place) -> Metres {
        let (sin_lat, turn) = (lat.to_radians().sin(), (lon - CENTRAL_MERIDIAN).to_radians());
        let conformal =
            (sin_lat.atanh() - self.eccentricity * (self.eccentricity * sin_lat).atanh()).sinh();
        let xi = conformal.atan2(turn.cos());
        let eta = (turn.sin() / conformal.hypot(turn.cos())).asinh();
        let (mut north, mut east) = (xi, eta);
        for (term, order) in self.series.iter().zip([2.0, 4.0, 6.0, 8.0]) {
            north += term * (order * xi).sin() * (order * eta).cosh();
            east += term * (order * xi).cos() * (order * eta).sinh();
        }
        [self.radius * east, self.radius * north]
    }
}

/// Official plane coordinates of a place.
pub fn plane(place: Place) -> Metres {
    let projection = &*PROJECTION;
    let [east, north] = projection.apply(place);
    [FALSE_EAST + east, FALSE_NORTH + north - projection.origin_north]
}

fn cross(a: Metres, b: Metres) -> f64 {
    a[0] * b[1] - a[1] * b[0]
}

/// Pairs of consecutive vertices, closing the ring.
fn edges(ring: &[Metres]) -> impl Iterator<Item = (Metres, Metres)> + '_ {
    let next = ring.iter().cycle().skip(1);
    ring.iter().zip(next).map(|(a, b)| (*a, *b))
}

/// Area of a ring, positive when it turns to the left.
pub fn signed_area(ring: &[Metres]) -> f64 {
    let Some(origin) = ring.first().copied() else { return 0.0 };
    let near = |p: Metres| [p[0] - origin[0], p[1] - origin[1]];
    edges(ring).map(|(a, b)| cross(near(a), near(b))).sum::<f64>() / 2.0
}

/// Area of the part of a ring inside a circle, with the sign of the ring.
pub fn signed_area_inside(ring: &[Metres], center: Metres, radius: f64) -> f64 {
    let near = |p: Metres| [p[0] - center[0], p[1] - center[1]];
    edges(ring).map(|(a, b)| slice(near(a), near(b), radius)).sum()
}

/// Signed area shared by a circle at the origin and the triangle it forms with one edge.
fn slice(a: Metres, b: Metres, radius: f64) -> f64 {
    let wedge = |from: Metres, to: Metres| {
        let along = from[0] * to[0] + from[1] * to[1];
        radius * radius / 2.0 * cross(from, to).atan2(along)
    };
    let step = [b[0] - a[0], b[1] - a[1]];
    let length = step[0] * step[0] + step[1] * step[1];
    if length == 0.0 {
        return 0.0;
    }
    let toward = a[0] * step[0] + a[1] * step[1];
    let outside = a[0] * a[0] + a[1] * a[1] - radius * radius;
    let reach = toward * toward - length * outside;
    if reach <= 0.0 {
        return wedge(a, b);
    }
    let root = reach.sqrt();
    let (enter, leave) = ((-toward - root) / length, (-toward + root) / length);
    if enter >= 1.0 || leave <= 0.0 {
        return wedge(a, b);
    }
    let at = |t: f64| [a[0] + step[0] * t, a[1] + step[1] * t];
    let (first, last) = (at(enter.max(0.0)), at(leave.min(1.0)));
    let before = if enter > 0.0 { wedge(a, first) } else { 0.0 };
    let after = if leave < 1.0 { wedge(last, b) } else { 0.0 };
    before + cross(first, last) / 2.0 + after
}

/// Area of a whole circle, the reference for coverage.
pub fn disc(radius: f64) -> f64 {
    PI * radius * radius
}

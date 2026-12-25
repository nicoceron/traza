//! Outlines: reading them from a source, repairing them, storing them as short text and asking
//! what they hold.
//!
//! A vertex is kept at a ten-millionth of a degree, about one centimetre, which is what the
//! sources are asked for. As text, every vertex is its difference from the previous one in the
//! compact letters of an encoded polyline. A comma starts another ring and a semicolon another
//! polygon, neither of which those letters use.

use i_overlay::{
    core::{
        fill_rule::FillRule,
        overlay::{ContourDirection, IntOverlayOptions},
        simplify::Simplify,
    },
    i_float::int::point::IntPoint,
};
use serde_json::Value;

use crate::{
    grid::Bounds,
    ground::{self, Metres, Place},
};

const UNITS: f64 = 1e7;

/// Longitude and latitude in ten-millionths of a degree.
pub type Vertex = [i32; 2];
/// A closed line. The first vertex is not repeated at the end.
pub type Ring = Vec<Vertex>;
/// An outline followed by its holes.
pub type Polygon = Vec<Ring>;

/// One or more polygons. Outlines turn left and holes turn right.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Shape(pub Vec<Polygon>);

/// Why a published geometry cannot be used.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Flaw {
    /// Absent, empty or not readable.
    Unreadable,
    /// A point where an area was expected, or the opposite.
    WrongKind,
    /// Nothing is left of it once it is repaired.
    Collapsed,
}

pub fn degrees([lon, lat]: Vertex) -> Place {
    [f64::from(lon) / UNITS, f64::from(lat) / UNITS]
}

fn vertex(position: &Value) -> Option<Vertex> {
    let unit = |index: usize, most: f64| {
        let degree = position.get(index)?.as_f64()?;
        (degree.abs() <= most).then(|| (degree * UNITS).round() as i32)
    };
    Some([unit(0, 180.0)?, unit(1, 90.0)?])
}

/// The place of a published point.
pub fn point(geometry: &Value) -> Result<Place, Flaw> {
    let kind = geometry.get("type").and_then(Value::as_str).ok_or(Flaw::Unreadable)?;
    if kind != "Point" {
        return Err(Flaw::WrongKind);
    }
    let position = geometry.get("coordinates").and_then(vertex).ok_or(Flaw::Unreadable)?;
    Ok(degrees(position))
}

impl Shape {
    /// Reads a published area. The answer also says whether it had to be repaired.
    pub fn published(geometry: &Value) -> Result<(Self, bool), Flaw> {
        let kind = geometry.get("type").and_then(Value::as_str).ok_or(Flaw::Unreadable)?;
        let parts = geometry.get("coordinates").and_then(Value::as_array);
        let parts = parts.filter(|parts| !parts.is_empty()).ok_or(Flaw::Unreadable)?;
        let mut polygons = match kind {
            "Polygon" => vec![polygon(parts)?],
            "MultiPolygon" => parts
                .iter()
                .map(|part| polygon(part.as_array().ok_or(Flaw::Unreadable)?))
                .collect::<Result<_, _>>()?,
            _ => return Err(Flaw::WrongKind),
        };
        polygons.retain(|polygon| !polygon.is_empty());
        Self::repaired(polygons)
    }

    /// Resolves lines that cross themselves and parts that overlap.
    fn repaired(polygons: Vec<Polygon>) -> Result<(Self, bool), Flaw> {
        let bounds = polygons
            .iter()
            .flatten()
            .flatten()
            .copied()
            .reduce(|a, b| [a[0].min(b[0]), a[1].min(b[1])]);
        let Some(origin) = bounds else { return Err(Flaw::Collapsed) };
        let several = polygons.len() > 1;
        let mut found: Vec<Vec<Vec<IntPoint<i32>>>> = Vec::new();
        for polygon in &polygons {
            let rings: Vec<Vec<IntPoint<i32>>> = polygon
                .iter()
                .map(|ring| {
                    let near = |v: &Vertex| IntPoint::new(v[0] - origin[0], v[1] - origin[1]);
                    ring.iter().map(near).collect()
                })
                .collect();
            found.extend(rings.simplify(FillRule::EvenOdd, options()));
        }
        if several {
            found = found.simplify(FillRule::NonZero, options());
        }
        let shape = Self(
            found
                .into_iter()
                .map(|rings| {
                    let far = |p: IntPoint<i32>| [p.x + origin[0], p.y + origin[1]];
                    rings.into_iter().map(|ring| ring.into_iter().map(far).collect()).collect()
                })
                .collect(),
        );
        if shape.0.is_empty() {
            return Err(Flaw::Collapsed);
        }
        let given = Self(polygons).turned();
        let same = given.weight() == shape.weight();
        Ok(if same { (given, false) } else { (shape, true) })
    }

    /// Outlines to the left and holes to the right.
    fn turned(mut self) -> Self {
        for polygon in &mut self.0 {
            for (index, ring) in polygon.iter_mut().enumerate() {
                if (twice_area(ring) > 0) != (index == 0) {
                    ring.reverse();
                }
            }
        }
        self
    }

    /// Rings, vertices and area: equal when a repair changed nothing.
    fn weight(&self) -> (usize, usize, i128) {
        let rings = || self.0.iter().flatten();
        (rings().count(), rings().map(Vec::len).sum(), rings().map(|ring| twice_area(ring)).sum())
    }

    pub fn write(&self) -> String {
        let mut out = String::new();
        let mut last = [0_i32; 2];
        for (index, polygon) in self.0.iter().enumerate() {
            if index > 0 {
                out.push(';');
            }
            for (index, ring) in polygon.iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                for vertex in ring {
                    push(&mut out, i64::from(vertex[0]) - i64::from(last[0]));
                    push(&mut out, i64::from(vertex[1]) - i64::from(last[1]));
                    last = *vertex;
                }
            }
        }
        out
    }

    /// Reads the stored text. `None` when it is not one that [`Shape::write`] made.
    pub fn read(text: &str) -> Option<Self> {
        let mut polygons = Vec::new();
        let mut last = [0_i64; 2];
        for part in text.split(';') {
            let mut polygon = Vec::new();
            for line in part.split(',') {
                let mut letters = line.bytes();
                let mut ring = Vec::with_capacity(line.len() / 5);
                while letters.len() > 0 {
                    last[0] += pull(&mut letters)?;
                    last[1] += pull(&mut letters)?;
                    ring.push([i32::try_from(last[0]).ok()?, i32::try_from(last[1]).ok()?]);
                }
                if ring.len() < 3 {
                    return None;
                }
                polygon.push(ring);
            }
            polygons.push(polygon);
        }
        Some(Self(polygons))
    }

    pub fn rings(&self) -> impl Iterator<Item = &Ring> {
        self.0.iter().flatten()
    }

    pub fn bounds(&self) -> Option<Bounds> {
        Bounds::of(self.rings().flatten().map(|vertex| degrees(*vertex)))
    }

    /// Whether a place falls inside, holes excluded.
    pub fn holds(&self, place: Place) -> bool {
        self.0.iter().any(|polygon| {
            let crossings = polygon.iter().map(|ring| crossings(ring, place)).sum::<usize>();
            !crossings.is_multiple_of(2)
        })
    }

    /// A place that is surely inside: the middle of the widest stretch of the line that crosses
    /// each polygon halfway up, between vertices.
    pub fn interior(&self) -> Option<Place> {
        let best = self.0.iter().filter_map(widest).max_by(|a, b| a.0.total_cmp(&b.0));
        best.map(|(_, place)| place)
    }

    /// Every ring on the official plane, in metres.
    pub fn plane(&self) -> Vec<Vec<Metres>> {
        self.rings()
            .map(|ring| ring.iter().map(|vertex| ground::plane(degrees(*vertex))).collect())
            .collect()
    }

    /// Square metres on the official plane.
    pub fn area(&self) -> f64 {
        self.plane().iter().map(|ring| ground::signed_area(ring)).sum()
    }
}

fn options() -> IntOverlayOptions<u64> {
    IntOverlayOptions {
        preserve_input_collinear: true,
        output_direction: ContourDirection::CounterClockwise,
        preserve_output_collinear: true,
        min_output_area: 0,
        ogc: true,
    }
}

fn polygon(rings: &[Value]) -> Result<Polygon, Flaw> {
    let mut out = Polygon::new();
    for (index, ring) in rings.iter().enumerate() {
        let positions = ring.as_array().ok_or(Flaw::Unreadable)?;
        let mut line: Ring =
            positions.iter().map(vertex).collect::<Option<_>>().ok_or(Flaw::Unreadable)?;
        line.dedup();
        if line.len() > 1 && line.first() == line.last() {
            line.pop();
        }
        if !is_flat(&line) {
            out.push(line);
        } else if index == 0 {
            // Without an outline its holes mean nothing.
            return Ok(Polygon::new());
        }
    }
    Ok(out)
}

/// Whether every vertex lies on one line, so it encloses nothing.
fn is_flat(ring: &[Vertex]) -> bool {
    ring.len() < 3 || ring.iter().all(|c| turn(ring[0], ring[1], *c) == 0)
}

fn turn(a: Vertex, b: Vertex, c: Vertex) -> i128 {
    let far = |p: Vertex, axis: usize| i128::from(p[axis]) - i128::from(a[axis]);
    far(b, 0) * far(c, 1) - far(b, 1) * far(c, 0)
}

fn twice_area(ring: &[Vertex]) -> i128 {
    let Some(first) = ring.first() else { return 0 };
    ring.windows(2).map(|pair| turn(*first, pair[0], pair[1])).sum()
}

fn edges(ring: &[Vertex]) -> impl Iterator<Item = (Place, Place)> + '_ {
    let next = ring.iter().cycle().skip(1);
    ring.iter().zip(next).map(|(a, b)| (degrees(*a), degrees(*b)))
}

/// Edges of a ring to the east of a place, on its same latitude.
fn crossings(ring: &[Vertex], [lon, lat]: Place) -> usize {
    edges(ring)
        .filter(|(a, b)| {
            (a[1] > lat) != (b[1] > lat)
                && lon < (b[0] - a[0]) * (lat - a[1]) / (b[1] - a[1]) + a[0]
        })
        .count()
}

/// Width and middle of the widest stretch inside a polygon.
fn widest(polygon: &Polygon) -> Option<(f64, Place)> {
    let lats = || polygon.iter().flatten().map(|vertex| degrees(*vertex)[1]);
    let (low, high) = (lats().reduce(f64::min)?, lats().reduce(f64::max)?);
    let middle = f64::midpoint(low, high);
    let below = lats().filter(|lat| *lat <= middle).fold(low, f64::max);
    let above = lats().filter(|lat| *lat > middle).fold(high, f64::min);
    let line = f64::midpoint(below, above);
    let mut hits: Vec<f64> = polygon
        .iter()
        .flat_map(|ring| edges(ring))
        .filter(|(a, b)| (a[1] > line) != (b[1] > line))
        .map(|(a, b)| a[0] + (line - a[1]) * (b[0] - a[0]) / (b[1] - a[1]))
        .collect();
    hits.sort_by(f64::total_cmp);
    hits.chunks_exact(2)
        .map(|pair| (pair[1] - pair[0], [f64::midpoint(pair[0], pair[1]), line]))
        .max_by(|a, b| a.0.total_cmp(&b.0))
}

/// Appends one number in groups of five bits, the smallest group first.
fn push(out: &mut String, value: i64) {
    let mut rest = ((value << 1) ^ (value >> 63)) as u64;
    while rest >= 0x20 {
        out.push(char::from((0x20 | (rest & 0x1f)) as u8 + 63));
        rest >>= 5;
    }
    out.push(char::from(rest as u8 + 63));
}

fn pull(letters: &mut impl Iterator<Item = u8>) -> Option<i64> {
    let (mut value, mut shift) = (0_u64, 0_u32);
    loop {
        let group = u64::from(letters.next()?.checked_sub(63)?);
        if group > 0x3f || shift > 60 {
            return None;
        }
        value |= (group & 0x1f) << shift;
        if group < 0x20 {
            return Some((value >> 1) as i64 ^ -((value & 1) as i64));
        }
        shift += 5;
    }
}

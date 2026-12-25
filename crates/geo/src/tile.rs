//! Drawings for the map: Mapbox vector tiles, written here.
//!
//! A shape is thinned on the whole world plane before it is cut, so two neighbouring tiles always
//! agree on the line they share. Cutting leaves a margin around the tile, wide enough to hide the
//! cut itself. A feature too small to show at a scale becomes a dot of one unit instead of
//! vanishing: what is drawn is exactly what is counted.

use std::{collections::HashMap, io::Write as _};

use flate2::{Compression, write::GzEncoder};
use traza_kit::{Error, Result};

use crate::{
    grid,
    ground::Place,
    shape::{Shape, degrees},
};

/// Units along the side of a tile.
const SIDE: f64 = 4096.0;
/// Units drawn beyond each side.
const MARGIN: f64 = 64.0;
/// The margin as a part of the side, for the question to the index.
pub const MARGIN_PART: f64 = MARGIN / SIDE;
/// A tile heavier than this fails the build.
pub const HEAVIEST: usize = 4_000_000;

/// A value that travels with a feature.
#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Text(String),
    Whole(i64),
    Decimal(f64),
}

/// A finished tile.
#[derive(Debug, Clone)]
pub struct Tile {
    /// The tile as it travels, compressed with gzip.
    pub packed: Vec<u8>,
    /// Size before compressing.
    pub size: usize,
    pub features: usize,
}

type Position = [f64; 2];

/// A tile while it is being drawn.
pub struct Canvas<'a> {
    /// Units along the side of the world at this scale.
    scale: f64,
    origin: Position,
    /// Names of the values that travel with each feature.
    names: &'a [&'a str],
    values: HashMap<Vec<u8>, u64>,
    listed: Vec<Vec<u8>>,
    body: Vec<u8>,
    features: usize,
}

impl<'a> Canvas<'a> {
    pub fn new(z: u8, x: u32, y: u32, names: &'a [&'a str]) -> Self {
        Self {
            scale: SIDE * f64::from(1_u32 << z),
            origin: [f64::from(x) * SIDE, f64::from(y) * SIDE],
            names,
            values: HashMap::new(),
            listed: Vec::new(),
            body: Vec::new(),
            features: 0,
        }
    }

    fn at(&self, place: Place) -> Position {
        grid::world(place).map(|part| part * self.scale)
    }

    fn near(&self, position: Position) -> Position {
        [position[0] - self.origin[0], position[1] - self.origin[1]]
    }

    /// Adds a point when it falls in this tile. Each point belongs to one tile only.
    pub fn point(&mut self, id: i64, place: Place, values: &[Option<Value>]) {
        let [x, y] = self.near(self.at(place));
        if !(0.0..SIDE).contains(&x) || !(0.0..SIDE).contains(&y) {
            return;
        }
        let mut pen = Pen::default();
        pen.move_to([x.floor() as i64, y.floor() as i64]);
        self.feature(id, 1, &pen.line, values);
    }

    /// Adds the part of an area that falls in this tile. `anchor` marks where to leave a dot
    /// when nothing of it is wide enough to draw.
    pub fn area(&mut self, id: i64, shape: &Shape, anchor: Place, values: &[Option<Value>]) {
        let mut pen = Pen::default();
        let mut seen = false;
        for polygon in &shape.0 {
            for (index, ring) in polygon.iter().enumerate() {
                let world: Vec<Position> =
                    ring.iter().map(|vertex| self.at(degrees(*vertex))).collect();
                let line: Vec<Position> =
                    thin(&world).into_iter().map(|position| self.near(position)).collect();
                let drawn = pen.ring(&cut(line), index == 0);
                seen |= drawn;
                if index == 0 && !drawn {
                    break;
                }
            }
        }
        if !seen {
            let [x, y] = self.near(self.at(anchor)).map(f64::floor);
            if !(0.0..SIDE).contains(&x) || !(0.0..SIDE).contains(&y) {
                return;
            }
            let dot = [[x, y], [x + 1.0, y], [x + 1.0, y + 1.0], [x, y + 1.0]];
            pen.ring(&dot, true);
        }
        self.feature(id, 3, &pen.line, values);
    }

    fn feature(&mut self, id: i64, kind: u64, line: &[u64], values: &[Option<Value>]) {
        let mut tags = Vec::new();
        for (key, value) in (0_u64..).zip(values) {
            if let Some(value) = value {
                let bytes = value.encode();
                let next = self.listed.len() as u64;
                let index = *self.values.entry(bytes).or_insert_with_key(|bytes| {
                    self.listed.push(bytes.clone());
                    next
                });
                tags.extend([key, index]);
            }
        }
        let mut out = Vec::new();
        number(&mut out, 1, id.unsigned_abs());
        packed(&mut out, 2, &tags);
        number(&mut out, 3, kind);
        packed(&mut out, 4, line);
        bytes(&mut self.body, 2, &out);
        self.features += 1;
    }

    /// Closes the tile. `None` when nothing was drawn.
    pub fn finish(self, layer: &str) -> Result<Option<Tile>> {
        if self.features == 0 {
            return Ok(None);
        }
        let mut inner = Vec::with_capacity(self.body.len() + 256);
        number(&mut inner, 15, 2);
        bytes(&mut inner, 1, layer.as_bytes());
        inner.extend(self.body);
        for name in self.names {
            bytes(&mut inner, 3, name.as_bytes());
        }
        for value in &self.listed {
            bytes(&mut inner, 4, value);
        }
        number(&mut inner, 5, SIDE as u64);
        let mut raw = Vec::with_capacity(inner.len() + 8);
        bytes(&mut raw, 3, &inner);
        if raw.len() > HEAVIEST {
            return Err(Error::too_large(
                "GEO_TILE_TOO_LARGE",
                "Esta parte del mapa tiene demasiado detalle para dibujarla.",
            ));
        }
        let mut gzip = GzEncoder::new(Vec::new(), Compression::new(6));
        gzip.write_all(&raw)?;
        Ok(Some(Tile { packed: gzip.finish()?, size: raw.len(), features: self.features }))
    }
}

/// Drawing commands relative to the last position.
#[derive(Default)]
struct Pen {
    line: Vec<u64>,
    last: [i64; 2],
}

impl Pen {
    fn step(&mut self, to: [i64; 2]) {
        for (axis, last) in self.last.iter_mut().enumerate() {
            let step = to[axis] - *last;
            self.line.push(((step << 1) ^ (step >> 63)) as u64);
            *last = to[axis];
        }
    }

    fn move_to(&mut self, to: [i64; 2]) {
        self.line.push(1 << 3 | 1);
        self.step(to);
    }

    /// Draws a closed line on whole units. An outline turns clockwise on the screen and a hole
    /// the other way. Answers false when it is too thin to enclose anything.
    fn ring(&mut self, line: &[Position], outline: bool) -> bool {
        let mut dots: Vec<[i64; 2]> =
            line.iter().map(|position| position.map(|unit| unit.round() as i64)).collect();
        dots.dedup();
        while dots.len() > 1 && dots.first() == dots.last() {
            dots.pop();
        }
        let twice: i64 = (0..dots.len())
            .map(|index| {
                let (a, b) = (dots[index], dots[(index + 1) % dots.len()]);
                a[0] * b[1] - b[0] * a[1]
            })
            .sum();
        if twice == 0 {
            return false;
        }
        if (twice > 0) != outline {
            dots.reverse();
        }
        self.move_to(dots[0]);
        self.line.push(((dots.len() as u64 - 1) << 3) | 2);
        for dot in &dots[1..] {
            self.step(*dot);
        }
        self.line.push(1 << 3 | 7);
        true
    }
}

/// Drops the vertices of a closed line that lie within one unit of the line without them. The
/// two ends of each half are its first vertex and the farthest one from it, so the result does
/// not depend on the tile.
fn thin(ring: &[Position]) -> Vec<Position> {
    let Some(first) = ring.first() else { return Vec::new() };
    let gap = |p: &Position| (p[0] - first[0]).hypot(p[1] - first[1]);
    let far = (1..ring.len()).max_by(|a, b| gap(&ring[*a]).total_cmp(&gap(&ring[*b])));
    let Some(far) = far else { return ring.to_vec() };
    let mut closed = ring.to_vec();
    closed.push(*first);
    let mut keep = vec![false; closed.len()];
    keep[0] = true;
    keep[far] = true;
    let mut open = vec![(0, far), (far, closed.len() - 1)];
    while let Some((from, to)) = open.pop() {
        let farthest = (from + 1..to)
            .map(|index| (index, away(closed[index], closed[from], closed[to])))
            .max_by(|a, b| a.1.total_cmp(&b.1));
        if let Some((index, gap)) = farthest
            && gap > 1.0
        {
            keep[index] = true;
            open.extend([(from, index), (index, to)]);
        }
    }
    // The last position repeats the first one and is never kept.
    closed.into_iter().zip(keep).filter_map(|(position, keep)| keep.then_some(position)).collect()
}

/// Distance from a position to a stretch of line.
fn away(p: Position, a: Position, b: Position) -> f64 {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let length = dx * dx + dy * dy;
    let along = if length == 0.0 {
        0.0
    } else {
        (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length).clamp(0.0, 1.0)
    };
    (p[0] - a[0] - along * dx).hypot(p[1] - a[1] - along * dy)
}

/// Keeps the part of a closed line inside the tile and its margin, side by side.
fn cut(mut line: Vec<Position>) -> Vec<Position> {
    let (low, high) = (-MARGIN, SIDE + MARGIN);
    let inside = |p: &Position| (low..=high).contains(&p[0]) && (low..=high).contains(&p[1]);
    if line.iter().all(inside) {
        return line;
    }
    for (axis, limit, below) in [(0, low, false), (0, high, true), (1, low, false), (1, high, true)]
    {
        let keeps = |p: Position| if below { p[axis] <= limit } else { p[axis] >= limit };
        let mut out = Vec::with_capacity(line.len() + 4);
        for index in 0..line.len() {
            let (from, to) = (line[(index + line.len() - 1) % line.len()], line[index]);
            if keeps(from) != keeps(to) {
                let part = (limit - from[axis]) / (to[axis] - from[axis]);
                let mut edge = [0.0; 2];
                edge[axis] = limit;
                edge[1 - axis] = from[1 - axis] + part * (to[1 - axis] - from[1 - axis]);
                out.push(edge);
            }
            if keeps(to) {
                out.push(to);
            }
        }
        line = out;
    }
    line
}

impl Value {
    fn encode(&self) -> Vec<u8> {
        let mut out = Vec::new();
        match self {
            Self::Text(text) => bytes(&mut out, 1, text.as_bytes()),
            Self::Decimal(number) => {
                out.push(3 << 3 | 1);
                out.extend(number.to_le_bytes());
            }
            Self::Whole(value) if *value >= 0 => number(&mut out, 5, value.unsigned_abs()),
            Self::Whole(value) => number(&mut out, 6, ((value << 1) ^ (value >> 63)) as u64),
        }
        out
    }
}

fn varint(out: &mut Vec<u8>, mut value: u64) {
    while value >= 0x80 {
        out.push(value as u8 | 0x80);
        value >>= 7;
    }
    out.push(value as u8);
}

fn number(out: &mut Vec<u8>, field: u64, value: u64) {
    varint(out, field << 3);
    varint(out, value);
}

fn bytes(out: &mut Vec<u8>, field: u64, value: &[u8]) {
    varint(out, field << 3 | 2);
    varint(out, value.len() as u64);
    out.extend(value);
}

fn packed(out: &mut Vec<u8>, field: u64, values: &[u64]) {
    let mut inner = Vec::with_capacity(values.len());
    for value in values {
        varint(&mut inner, *value);
    }
    if !inner.is_empty() {
        bytes(out, field, &inner);
    }
}

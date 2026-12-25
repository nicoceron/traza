//! The square grid of Web Mercator. Drawings are cut along it and the index uses the same squares.
//!
//! Every feature is filed under the smallest square, down to level 20, that holds its whole box.
//! Squares are numbered so that a square and everything inside it are consecutive numbers: the
//! bits of its column and row interleaved, then a one, then zeros. A question about an area
//! therefore becomes a few ranges of one ordinary index, plus the exact numbers of the larger
//! squares around it.

use std::f64::consts::PI;

use traza_net::{
    Expr,
    lake::{all, any, between, gte, lte, one_of},
};

use crate::ground::Place;

const DEEPEST: u32 = 20;
/// Length of one degree of latitude in metres, a little short so boxes never miss anything.
const DEGREE: f64 = 110_500.0;

/// Position in the world square: 0 to 1 from west to east and from north to south.
pub fn world([lon, lat]: Place) -> [f64; 2] {
    let sine = lat.to_radians().sin().clamp(-0.9999, 0.9999);
    [lon / 360.0 + 0.5, 0.5 - ((1.0 + sine) / (1.0 - sine)).ln() / (4.0 * PI)]
}

/// Longitude and latitude of a position in the world square.
pub fn place([x, y]: [f64; 2]) -> Place {
    [(x - 0.5) * 360.0, (PI * (1.0 - 2.0 * y)).sinh().atan().to_degrees()]
}

/// A box in degrees.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Bounds {
    pub west: f64,
    pub south: f64,
    pub east: f64,
    pub north: f64,
}

impl Bounds {
    pub fn of(places: impl IntoIterator<Item = Place>) -> Option<Self> {
        places.into_iter().fold(None, |bounds: Option<Self>, [lon, lat]| {
            Some(bounds.map_or(Self { west: lon, south: lat, east: lon, north: lat }, |b| Self {
                west: b.west.min(lon),
                south: b.south.min(lat),
                east: b.east.max(lon),
                north: b.north.max(lat),
            }))
        })
    }

    pub fn from_array([west, south, east, north]: [f64; 4]) -> Self {
        Self { west, south, east, north }
    }
    pub fn to_array(self) -> [f64; 4] {
        [self.west, self.south, self.east, self.north]
    }

    /// Box that holds a whole circle.
    pub fn around([lon, lat]: Place, radius_m: f64) -> Self {
        let tall = radius_m / DEGREE;
        let wide = tall / (lat.abs() + tall).to_radians().cos().max(0.01);
        Self { west: lon - wide, south: lat - tall, east: lon + wide, north: lat + tall }
    }

    /// Box of a tile and a margin around it, given as a part of its side.
    pub fn of_tile(z: u8, x: u32, y: u32, margin: f64) -> Self {
        let side = f64::from(1_u32 << z).recip();
        let at = |x: f64, y: f64| place([x * side, y * side]);
        let [west, north] = at(f64::from(x) - margin, f64::from(y) - margin);
        let [east, south] = at(f64::from(x) + 1.0 + margin, f64::from(y) + 1.0 + margin);
        Self { west, south, east, north }
    }

    pub fn join(self, other: Self) -> Self {
        Self {
            west: self.west.min(other.west),
            south: self.south.min(other.south),
            east: self.east.max(other.east),
            north: self.north.max(other.north),
        }
    }

    pub fn holds(&self, [lon, lat]: Place) -> bool {
        (self.west..=self.east).contains(&lon) && (self.south..=self.north).contains(&lat)
    }

    /// Condition that keeps the rows whose box may touch this one, answered by one index. A
    /// point has no box, only its place.
    pub fn touching(&self, points: bool) -> Expr {
        let cover = Cover::of(self);
        let inside = cover.ranges.iter().map(|(low, high)| between("cell", *low, *high));
        let [west, south, east, north] =
            if points { ["lon", "lat", "lon", "lat"] } else { ["west", "south", "east", "north"] };
        all([
            any(inside.chain([one_of("cell", cover.around.iter().copied())])),
            lte(west, number(self.east)),
            gte(east, number(self.west)),
            lte(south, number(self.north)),
            gte(north, number(self.south)),
        ])
    }

    /// Range of columns and rows, at the deepest level, that the box covers.
    fn squares(&self) -> [u32; 4] {
        let last = (1_u32 << DEEPEST) - 1;
        let index = |part: f64| ((part * f64::from(1_u32 << DEEPEST)) as i64).clamp(0, last.into());
        let [left, top] = world([self.west, self.north]);
        let [right, bottom] = world([self.east, self.south]);
        [index(left), index(top), index(right), index(bottom)].map(|value| value as u32)
    }
}

fn number(value: f64) -> rust_decimal::Decimal {
    rust_decimal::Decimal::from_f64_retain(value).unwrap_or_default()
}

/// One square of the grid.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Square {
    level: u32,
    x: u32,
    y: u32,
}

impl Square {
    /// The smallest one that holds the whole range.
    fn holding([left, top, right, bottom]: [u32; 4]) -> Self {
        let apart = (left ^ right) | (top ^ bottom);
        let level = DEEPEST - (u32::BITS - apart.leading_zeros()).min(DEEPEST);
        let shift = DEEPEST - level;
        Self { level, x: left >> shift, y: top >> shift }
    }

    fn number(self) -> i64 {
        let mut bits = 0_i64;
        for bit in (0..self.level).rev() {
            bits = bits << 2 | i64::from(self.y >> bit & 1) << 1 | i64::from(self.x >> bit & 1);
        }
        (bits << 1 | 1) << (2 * (DEEPEST - self.level))
    }

    /// First and last number of the square and everything inside it.
    fn span(self) -> (i64, i64) {
        let (number, half) = (self.number(), (1_i64 << (2 * (DEEPEST - self.level))) - 1);
        (number - half, number + half)
    }

    fn parent(self) -> Option<Self> {
        (self.level > 0).then(|| Self { level: self.level - 1, x: self.x / 2, y: self.y / 2 })
    }

    fn children(self) -> [Self; 4] {
        [(0, 0), (1, 0), (0, 1), (1, 1)].map(|(right, down)| Self {
            level: self.level + 1,
            x: self.x * 2 + right,
            y: self.y * 2 + down,
        })
    }

    fn sides(self) -> [u32; 4] {
        let shift = DEEPEST - self.level;
        let (left, top) = (self.x << shift, self.y << shift);
        let side = (1_u32 << shift) - 1;
        [left, top, left + side, top + side]
    }

    fn touches(self, [left, top, right, bottom]: [u32; 4]) -> bool {
        let [west, north, east, south] = self.sides();
        west <= right && east >= left && north <= bottom && south >= top
    }

    fn within(self, [left, top, right, bottom]: [u32; 4]) -> bool {
        let [west, north, east, south] = self.sides();
        west >= left && east <= right && north >= top && south <= bottom
    }
}

/// Number under which a feature with this box is filed.
pub fn cell(bounds: &Bounds) -> i64 {
    Square::holding(bounds.squares()).number()
}

/// What to look up to find every feature whose box may touch an area.
struct Cover {
    /// Squares that lie over the area, with everything inside them.
    ranges: Vec<(i64, i64)>,
    /// Larger squares, for the features that cross the borders between smaller ones.
    around: Vec<i64>,
}

impl Cover {
    const MOST: usize = 10;

    fn of(bounds: &Bounds) -> Self {
        let area = bounds.squares();
        let start = Square::holding(area);
        let mut around: Vec<i64> = std::iter::successors(start.parent(), |square| square.parent())
            .map(Square::number)
            .collect();
        let mut open = vec![start];
        while open.len() < Self::MOST {
            let coarsest = open
                .iter()
                .enumerate()
                .filter(|(_, square)| square.level < DEEPEST && !square.within(area))
                .min_by_key(|(_, square)| square.level)
                .map(|(index, _)| index);
            let Some(index) = coarsest else { break };
            let square = open.swap_remove(index);
            around.push(square.number());
            open.extend(square.children().into_iter().filter(|child| child.touches(area)));
        }
        let mut spans: Vec<_> = open.into_iter().map(Square::span).collect();
        spans.sort_unstable();
        let mut ranges: Vec<(i64, i64)> = Vec::with_capacity(spans.len());
        for (low, high) in spans {
            match ranges.last_mut() {
                // The one number between two neighbours is a larger square, asked for anyway.
                Some(last) if low <= last.1 + 2 => last.1 = high,
                _ => ranges.push((low, high)),
            }
        }
        Self { ranges, around }
    }
}

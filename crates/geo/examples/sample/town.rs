//! The street plan of an invented neighbourhood: crooked streets, a diagonal avenue, a stream with
//! its park and a square in the middle. Every layer of the sample is drawn over the same plan.

use serde_json::{Value, json};

use crate::random::Random;

/// Metres to the east and north of the centre, before the plan is bent and turned.
pub type Spot = [f64; 2];

/// Longitude and latitude.
pub type Place = [f64; 2];

/// A column or a row of blocks, without the streets on its sides.
#[derive(Clone, Copy)]
pub struct Strip {
    pub from: f64,
    pub to: f64,
    /// Whether the street after it is a wide one.
    pub avenue: bool,
}

pub struct Block {
    pub id: i64,
    /// Corners on the plan, turning left.
    pub outline: Vec<Spot>,
    /// Whether the diagonal avenue left it without its four sides.
    pub cut: bool,
    pub middle: Spot,
    /// Square metres.
    pub ground: f64,
    pub usage: &'static str,
    pub stratum: &'static str,
    /// Usual number of floors of its buildings.
    pub floors: f64,
}

pub struct Town {
    center: Place,
    turn: f64,
    pub columns: Vec<Strip>,
    pub rows: Vec<Strip>,
    /// Column where the stream runs.
    pub stream: Option<usize>,
    /// Whether the diagonal avenue crosses it.
    diagonal: bool,
    pub blocks: Vec<Block>,
}

/// Direction across the diagonal avenue, and how far from the centre it passes.
const ACROSS: Spot = [0.529, -0.848];
const PASSES_AT: f64 = 96.0;
const HALF_AVENUE: f64 = 13.0;

impl Town {
    pub fn new(
        center: Place,
        turn: f64,
        size: (usize, usize),
        stream: Option<usize>,
        diagonal: bool,
        random: &mut Random,
    ) -> Self {
        let columns = strips(size.0, 60.0, 104.0, 10.0, random);
        let rows = strips(size.1, 44.0, 74.0, 9.0, random);
        let mut town = Self { center, turn, columns, rows, stream, diagonal, blocks: Vec::new() };
        town.build(random);
        town
    }

    /// Where a spot of the plan falls on the ground.
    pub fn place(&self, [x, y]: Spot) -> Place {
        let (x, y) = (x + 17.0 * (y / 230.0).sin(), y + 13.0 * (x / 290.0).sin());
        let (sin, cos) = self.turn.to_radians().sin_cos();
        let (east, north) = (x * cos - y * sin, x * sin + y * cos);
        let [lon, lat] = self.center;
        [lon + east / (111_320.0 * lat.to_radians().cos()), lat + north / 110_574.0]
    }

    /// A published area. The first line is its outline and the others are holes.
    pub fn area(&self, lines: &[Vec<Spot>]) -> Value {
        json!({"type": "Polygon", "coordinates": self.rings(lines)})
    }

    pub fn rings(&self, lines: &[Vec<Spot>]) -> Value {
        lines
            .iter()
            .map(|line| {
                let closed = line.iter().chain(line.first());
                json!(closed.map(|spot| self.place(*spot)).collect::<Vec<_>>())
            })
            .collect()
    }

    /// The published area of one block.
    pub fn block(&self, block: &Block) -> Value {
        self.area(std::slice::from_ref(&block.outline))
    }

    pub fn point(&self, spot: Spot) -> Value {
        json!({"type": "Point", "coordinates": self.place(spot)})
    }

    fn build(&mut self, random: &mut Random) {
        for (column, across) in self.columns.clone().into_iter().enumerate() {
            if self.stream == Some(column) {
                continue;
            }
            for (row, along) in self.rows.clone().into_iter().enumerate() {
                let whole = vec![
                    [across.from, along.from],
                    [across.to, along.from],
                    [across.to, along.to],
                    [across.from, along.to],
                ];
                let near_avenue = across.avenue || along.avenue;
                let pieces = if self.diagonal { divided(&whole) } else { vec![whole.clone()] };
                for piece in pieces.into_iter().filter(|piece| ground(piece) > 500.0) {
                    let cut = piece != whole;
                    self.settle(piece, cut, near_avenue || cut, (column, row), random);
                }
            }
        }
    }

    fn settle(
        &mut self,
        outline: Vec<Spot>,
        cut: bool,
        busy: bool,
        (column, row): (usize, usize),
        random: &mut Random,
    ) {
        let count = outline.len() as f64;
        let middle = outline
            .iter()
            .fold([0.0; 2], |sum, spot| [sum[0] + spot[0] / count, sum[1] + spot[1] / count]);
        let square = self.stream.is_some() && middle[0].hypot(middle[1]) < 45.0;
        let usage = if square {
            "Dotacional"
        } else if self.stream.is_some() && column < 2 {
            random.pick(&[("Industrial", 45.0), ("Bodegas", 32.0), ("Residencial", 23.0)])
        } else if busy {
            random.pick(&[("Comercio y oficinas", 62.0), ("Residencial", 34.0), ("Otros", 4.0)])
        } else {
            random.pick(&[
                ("Residencial", 87.0),
                ("Dotacional", 6.0),
                ("Comercio y oficinas", 3.0),
                ("Depósitos y parqueaderos", 2.5),
                ("Otros", 1.5),
            ])
        };
        let side = middle[0] * 0.6 + middle[1] + random.between(-90.0, 90.0);
        let usual = if side > 260.0 {
            "4"
        } else if side < -240.0 {
            "2"
        } else {
            "3"
        };
        let stratum = match usage {
            "Residencial" | "Comercio y oficinas" => {
                random.pick(&[(usual, 95.0), ("7", 2.0), ("0", 3.0)])
            }
            _ => random.pick(&[("0", 60.0), ("9", 40.0)]),
        };
        let tall = usage == "Residencial" && random.chance(0.16);
        let floors = match usage {
            _ if square => 0.0,
            _ if tall => random.between(9.0, 16.0),
            "Industrial" | "Bodegas" => 1.4,
            "Comercio y oficinas" => random.between(3.0, 7.0),
            _ => random.between(1.8, 3.6),
        };
        self.blocks.push(Block {
            id: (self.blocks.len() + 1) as i64 * 10 + (row % 7) as i64,
            ground: ground(&outline),
            outline: corners_cut(&outline),
            cut,
            middle,
            usage,
            stratum,
            floors,
        });
    }
}

/// Columns or rows from side to side, with a wider street every so often, centred on zero.
fn strips(count: usize, low: f64, high: f64, street: f64, random: &mut Random) -> Vec<Strip> {
    let mut at = 0.0;
    let mut strips: Vec<Strip> = (0..count)
        .map(|index| {
            let avenue = index % 7 == 4;
            let from = at;
            let to = from + random.between(low, high);
            at = to + if avenue { street * 2.6 } else { street };
            Strip { from, to, avenue }
        })
        .collect();
    let half = at / 2.0;
    for strip in &mut strips {
        strip.from -= half;
        strip.to -= half;
    }
    strips
}

/// The two sides that the diagonal avenue leaves of a block.
fn divided(block: &[Spot]) -> Vec<Vec<Spot>> {
    let far = |spot: Spot| spot[0] * ACROSS[0] + spot[1] * ACROSS[1] - PASSES_AT;
    let after = kept(block, |spot| far(spot) - HALF_AVENUE);
    let before = kept(block, |spot| -far(spot) - HALF_AVENUE);
    vec![after, before]
}

/// The part of a convex outline where the measure is not negative.
fn kept(outline: &[Spot], measure: impl Fn(Spot) -> f64) -> Vec<Spot> {
    let mut out = Vec::new();
    for (index, to) in outline.iter().enumerate() {
        let from = outline[(index + outline.len() - 1) % outline.len()];
        let (a, b) = (measure(from), measure(*to));
        if (a < 0.0) != (b < 0.0) {
            let part = a / (a - b);
            out.push([from[0] + part * (to[0] - from[0]), from[1] + part * (to[1] - from[1])]);
        }
        if b >= 0.0 {
            out.push(*to);
        }
    }
    out
}

/// Corners in this country are cut so that drivers can see who comes.
fn corners_cut(outline: &[Spot]) -> Vec<Spot> {
    let count = outline.len();
    (0..count)
        .flat_map(|index| {
            let here = outline[index];
            let toward = |other: Spot| {
                let (dx, dy) = (other[0] - here[0], other[1] - here[1]);
                let part = 4.0 / dx.hypot(dy).max(12.0);
                [here[0] + dx * part, here[1] + dy * part]
            };
            [toward(outline[(index + count - 1) % count]), toward(outline[(index + 1) % count])]
        })
        .collect()
}

/// Square metres of an outline.
pub fn ground(outline: &[Spot]) -> f64 {
    let next = outline.iter().cycle().skip(1);
    let twice: f64 = outline.iter().zip(next).map(|(a, b)| a[0] * b[1] - b[0] * a[1]).sum();
    twice / 2.0
}

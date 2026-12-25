//! What threatens the ground of the invented neighbourhood, and the zones of its city.

use std::f64::consts::TAU;

use serde_json::{Map, Value, json};
use traza_geo::layers::{AGES, total_of};

use crate::{
    random::Random,
    town::{Place, Spot, Town},
};

type Row = (Map<String, Value>, Value);

fn zone(level: &str, shape: Value) -> Row {
    let mut values = Map::new();
    values.insert("categorizacion_amenaza".into(), level.into());
    values.insert("clase_suelo".into(), "URBANO".into());
    (values, shape)
}

const HIGH: &str = "3";
const MIDDLE: &str = "2";
const LOW: &str = "1";
const NOT_ZONED: &str = "13";

/// A strip that follows the plan from south to north between two sides.
fn ribbon(from: f64, to: f64, left: impl Fn(f64) -> f64, right: impl Fn(f64) -> f64) -> Vec<Spot> {
    const PARTS: usize = 10;
    let at = |index: usize| from + (to - from) * index as f64 / PARTS as f64;
    let up = (0..=PARTS).map(|index| [right(at(index)), at(index)]);
    let down = (0..=PARTS).rev().map(|index| [left(at(index)), at(index)]);
    up.chain(down).collect()
}

/// A round stain with an uneven border.
fn stain(center: Spot, radius: f64, random: &mut Random) -> Vec<Spot> {
    const CORNERS: usize = 26;
    let (first, second) = (random.between(0.0, TAU), random.between(0.0, TAU));
    (0..CORNERS)
        .map(|index| {
            let turn = TAU * index as f64 / CORNERS as f64;
            let uneven = 1.0 + 0.2 * (2.0 * turn + first).sin() + 0.1 * (5.0 * turn + second).sin();
            let far = radius * uneven;
            [center[0] + far * turn.cos(), center[1] + 0.8 * far * turn.sin()]
        })
        .collect()
}

/// Strips on both sides of the stream, the most severe one along the water.
pub fn flood(town: &Town, middle: f64, [south, north]: [f64; 2]) -> Vec<Row> {
    const STRETCHES: usize = 6;
    let high = |y: f64| 18.0 + 6.0 * (y / 90.0).sin();
    let mid = |y: f64| 52.0 + 40.0 * (y / 210.0 + 0.6).sin().powi(2);
    let low = |y: f64| 104.0 + 70.0 * (y / 260.0 - 0.4).sin().powi(2);
    let tall = (north - south) / STRETCHES as f64;
    let mut rows = Vec::new();
    for stretch in 0..STRETCHES {
        let from = south + tall * stretch as f64;
        let to = from + tall;
        let mut add = |level, line| rows.push(zone(level, town.area(&[line])));
        add(HIGH, ribbon(from, to, |y| middle - high(y), |y| middle + high(y)));
        add(MIDDLE, ribbon(from, to, |y| middle - mid(y), |y| middle - high(y)));
        add(MIDDLE, ribbon(from, to, |y| middle + high(y), |y| middle + mid(y)));
        add(LOW, ribbon(from, to, |y| middle - low(y), |y| middle - mid(y)));
        add(LOW, ribbon(from, to, |y| middle + mid(y), |y| middle + low(y)));
    }
    // The axis of the stream came mixed with the areas. A line covers no ground.
    let axis = json!([town.place([middle, south]), town.place([middle, north])]);
    rows.push(zone(HIGH, json!({"type": "LineString", "coordinates": axis})));
    rows
}

pub fn ponding(town: &Town, random: &mut Random) -> Vec<Row> {
    let stains = [
        ([-360.0, 210.0], 92.0, HIGH),
        ([-150.0, -260.0], 118.0, MIDDLE),
        ([240.0, 60.0], 84.0, LOW),
        ([60.0, 330.0], 74.0, MIDDLE),
        ([430.0, -330.0], 105.0, LOW),
        ([-560.0, -120.0], 96.0, LOW),
        ([-40.0, 40.0], 58.0, HIGH),
        ([560.0, 260.0], 66.0, MIDDLE),
    ];
    let mut rows: Vec<Row> = stains
        .into_iter()
        .map(|(center, radius, level)| {
            let mut lines = vec![stain(center, radius, random)];
            if radius > 100.0 {
                // Higher ground in the middle stays dry.
                let mut dry = stain(center, radius * 0.35, random);
                dry.reverse();
                lines.push(dry);
            }
            zone(level, town.area(&lines))
        })
        .collect();
    // A line that goes and comes back encloses nothing.
    rows.push(zone(LOW, town.area(&[vec![[300.0, 300.0], [340.0, 320.0], [300.0, 300.0]]])));
    rows
}

/// Slopes to the east of the neighbourhood.
pub fn landslide(town: &Town, edge: f64, [south, north]: [f64; 2]) -> Vec<Row> {
    const STRETCHES: usize = 5;
    let side = |shift: f64| move |y: f64| edge + shift + 34.0 * (y / 130.0 + shift).sin();
    let tall = (north - south) / STRETCHES as f64;
    let mut rows = Vec::new();
    for stretch in 0..STRETCHES {
        let from = south + tall * stretch as f64;
        let to = from + tall;
        let mut add = |level, line| rows.push(zone(level, town.area(&[line])));
        add(LOW, ribbon(from, to, side(-250.0), side(-95.0)));
        add(MIDDLE, ribbon(from, to, side(-95.0), side(70.0)));
        add(HIGH, ribbon(from, to, side(70.0), side(330.0)));
    }
    // The source drew this one crossing over itself.
    let [x, y] = [edge + 420.0, 0.0];
    let crossed = vec![[x, y], [x + 80.0, y + 90.0], [x + 80.0, y], [x, y + 90.0]];
    rows.push(zone(MIDDLE, town.area(&[crossed])));
    let quarry = stain([edge + 430.0, -260.0], 70.0, &mut Random(5));
    rows.push(zone(NOT_ZONED, town.area(&[quarry])));
    rows
}

/// The fan that a sudden flood of the stream would leave, in several pieces of the same record.
pub fn torrential(town: &Town, middle: f64, north: f64, random: &mut Random) -> Vec<Row> {
    let fans = [
        (HIGH, 60.0, [[0.0, -40.0], [-20.0, -170.0]]),
        (MIDDLE, 74.0, [[-95.0, -150.0], [100.0, -110.0]]),
        (LOW, 96.0, [[-150.0, -330.0], [135.0, -300.0]]),
    ];
    fans.into_iter()
        .map(|(level, radius, places)| {
            let parts: Vec<Value> = places
                .into_iter()
                .map(|[x, y]| town.rings(&[stain([middle + x, north + y], radius, random)]))
                .collect();
            zone(level, json!({"type": "MultiPolygon", "coordinates": parts}))
        })
        .collect()
}

const COLUMNS: usize = 8;
const ROWS: usize = 14;
const NAMES: [&str; ROWS] = [
    "Alfareros",
    "Arrayán",
    "Caracolí",
    "Cerezo",
    "Colibrí",
    "Copetón",
    "Frailejón",
    "Laguna Clara",
    "Mirla",
    "Molino Viejo",
    "Puente Largo",
    "Sauce",
    "Sietecueros",
    "Tres Esquinas",
];
const SIDES: [&str; COLUMNS] =
    ["Occidental", "del Río", "Bajo", "Sur", "Central", "Norte", "Alto", "Oriental"];
/// West, south, east and north of the invented city.
const CITY: [f64; 4] = [-74.200, 4.500, -74.030, 4.795];
/// Weights of the eighteen age groups of the projection.
const PEOPLE: [f64; 18] =
    [5.2, 5.6, 6.0, 6.9, 8.2, 9.1, 8.9, 8.1, 7.6, 6.7, 6.1, 5.8, 5.1, 4.1, 3.0, 1.9, 1.1, 0.7];

/// Zones that share every border, with their projected population.
pub fn zones(random: &mut Random) -> Vec<Row> {
    let corners = corners(random);
    let across: Vec<Vec<Vec<Place>>> = (0..COLUMNS)
        .map(|x| (0..=ROWS).map(|y| border(corners[x][y], corners[x + 1][y], random)).collect())
        .collect();
    let along: Vec<Vec<Vec<Place>>> = (0..=COLUMNS)
        .map(|x| (0..ROWS).map(|y| border(corners[x][y], corners[x][y + 1], random)).collect())
        .collect();
    let mut rows = Vec::new();
    for x in 0..COLUMNS {
        for y in 0..ROWS {
            let back = |line: &[Place]| line.iter().rev().copied().collect::<Vec<_>>();
            let outline = [
                vec![corners[x][y]],
                across[x][y].clone(),
                vec![corners[x + 1][y]],
                along[x + 1][y].clone(),
                vec![corners[x + 1][y + 1]],
                back(&across[x][y + 1]),
                vec![corners[x][y + 1]],
                back(&along[x][y]),
                vec![corners[x][y]],
            ]
            .concat();
            let away = (x as f64 - 3.4).abs() / 4.0 + (y as f64 - 6.0).abs() / 9.0;
            let people = (118_000.0 * (1.25 - away) * random.between(0.35, 1.9)).max(4_200.0);
            let mut values = Map::new();
            let code = (x * ROWS + y + 1) as i64;
            values.insert("Código UPZ".into(), code.to_string().into());
            values.insert("Nombre UPZ".into(), format!("{} {}", NAMES[y], SIDES[x]).into());
            let ages = random.split(people as i64, &PEOPLE);
            let people: i64 = ages.iter().sum();
            for (age, count) in AGES.iter().zip(ages) {
                values.insert(total_of(age), count.into());
            }
            let sex = random.split(people, &[47.8, 52.2]);
            values.insert("Total_Hombres".into(), sex[0].into());
            values.insert("Total_Mujeres".into(), sex[1].into());
            values.insert("Total".into(), people.into());
            rows.push((values, json!({"type": "Polygon", "coordinates": [outline]})));
        }
    }
    rows
}

fn corners(random: &mut Random) -> Vec<Vec<Place>> {
    let [west, south, east, north] = CITY;
    let (wide, tall) = ((east - west) / COLUMNS as f64, (north - south) / ROWS as f64);
    (0..=COLUMNS)
        .map(|x| {
            (0..=ROWS)
                .map(|y| {
                    let bend = 0.018 * (y as f64 / 3.1).sin();
                    [
                        west + wide * (x as f64 + random.between(-0.24, 0.24)) + bend,
                        south + tall * (y as f64 + random.between(-0.24, 0.24)),
                    ]
                })
                .collect()
        })
        .collect()
}

/// The places between two corners, each one a little off the straight line.
fn border(from: Place, to: Place, random: &mut Random) -> Vec<Place> {
    let mut line = vec![from, to];
    for _ in 0..3 {
        let mut finer = vec![line[0]];
        for pair in line.windows(2) {
            let (dx, dy) = (pair[1][0] - pair[0][0], pair[1][1] - pair[0][1]);
            let off = random.between(-0.14, 0.14);
            let middle = [pair[0][0] + dx / 2.0 - dy * off, pair[0][1] + dy / 2.0 + dx * off];
            finer.extend([middle, pair[1]]);
        }
        line = finer;
    }
    line[1..line.len() - 1].to_vec()
}

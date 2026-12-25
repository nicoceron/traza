//! The departments of Colombia drawn on the server. A map never stands alone: the page that
//! shows it lists the same figures.

use std::{collections::BTreeMap, fmt::Write as _, sync::LazyLock};

use traza_web::{Html, html, ui::chart::RAMP};

use crate::{data, places::Place};

/// Who drew the outlines. Their licence asks for this credit beside every map.
pub const CREDIT: &str = "Límites del IGAC (2024), publicados por geoBoundaries, CC BY 4.0";

const WIDTH: f64 = 800.0;
/// Most that a simplified outline may move, in the units of the drawing.
const TOLERANCE: f64 = 0.7;
/// San Andrés y Providencia, which would be three dots at the scale of the rest.
const ISLANDS: &str = "88";
/// How much bigger the islands are drawn, and where the center of each outline goes.
const ENLARGED: f64 = 14.0;
const ISLAND_CENTERS: [(f64, f64); 3] = [(45.0, 145.0), (100.0, 48.0), (106.0, 12.0)];

type Point = (f64, f64);

struct Outline {
    code: String,
    path: String,
}

struct Sheet {
    outlines: Vec<Outline>,
    height: f64,
}

static SHEET: LazyLock<Sheet> = LazyLock::new(|| {
    let text = data::text(data::DEPARTMENTS);
    let departments: BTreeMap<String, Vec<Vec<Point>>> = data::json(&text);
    let mainland = departments.iter().filter(|(code, _)| *code != ISLANDS);
    let (mut west, mut east, mut south, mut north) = (180.0_f64, -180.0_f64, 90.0_f64, -90.0_f64);
    for (x, y) in mainland.flat_map(|(_, rings)| rings.iter().flatten()) {
        (west, east) = (west.min(*x), east.max(*x));
        (south, north) = (south.min(*y), north.max(*y));
    }
    let scale = WIDTH / (east - west);
    let outlines = departments
        .iter()
        .map(|(code, rings)| {
            let path = rings.iter().enumerate().map(|(index, ring)| {
                if code == ISLANDS {
                    return outline(&island(ring, scale, ISLAND_CENTERS[index.min(2)]));
                }
                let place = |(x, y): &Point| ((x - west) * scale, (north - y) * scale);
                outline(&ring.iter().map(place).collect::<Vec<_>>())
            });
            Outline { code: code.clone(), path: path.collect() }
        })
        .collect();
    Sheet { outlines, height: ((north - south) * scale).ceil() }
});

fn island(ring: &[Point], scale: f64, center: Point) -> Vec<Point> {
    let count = ring.len().max(1) as f64;
    let (x, y) = ring.iter().fold((0.0, 0.0), |sum, point| (sum.0 + point.0, sum.1 + point.1));
    let middle = (x / count, y / count);
    let enlarged = scale * ENLARGED;
    let place = |(x, y): &Point| {
        (center.0 + (x - middle.0) * enlarged, center.1 - (y - middle.1) * enlarged)
    };
    ring.iter().map(place).collect()
}

/// A closed outline in whole units, without the points nobody would notice.
fn outline(ring: &[Point]) -> String {
    let half = ring.len() / 2;
    let mut points = simplified(&ring[..=half.min(ring.len() - 1)]);
    points.pop();
    points.extend(simplified(&ring[half..]));
    let mut path = String::new();
    let mut before: Option<(i32, i32)> = None;
    for (x, y) in points {
        let here = (x.round() as i32, y.round() as i32);
        match before {
            Some(last) if last == here => continue,
            Some(last) => {
                let _ = write!(path, "l{} {}", here.0 - last.0, here.1 - last.1);
            }
            None => {
                let _ = write!(path, "M{} {}", here.0, here.1);
            }
        }
        before = Some(here);
    }
    path.push('z');
    path
}

/// Keeps the points that are farther than [`TOLERANCE`] from the line between their neighbours.
fn simplified(points: &[Point]) -> Vec<Point> {
    let [first, inner @ .., last] = points else { return points.to_vec() };
    let (across, down) = (last.0 - first.0, last.1 - first.1);
    let length = across.hypot(down);
    let distance = |point: &Point| {
        let (x, y) = (point.0 - first.0, point.1 - first.1);
        if length > 0.0 { (down * x - across * y).abs() / length } else { x.hypot(y) }
    };
    let farthest = inner
        .iter()
        .enumerate()
        .map(|(index, point)| (index + 1, distance(point)))
        .max_by(|a, b| a.1.total_cmp(&b.1));
    match farthest {
        Some((index, away)) if away > TOLERANCE => {
            let mut kept = simplified(&points[..=index]);
            kept.pop();
            kept.extend(simplified(&points[index..]));
            kept
        }
        _ => vec![*first, *last],
    }
}

/// How a department is coloured.
pub enum Fill {
    /// Position in the ramp.
    Step(usize),
    /// There is nothing to count there, which is a fact.
    Nothing,
    /// The source does not say.
    Unknown,
}

/// What the map shows on one department: where it leads, its words and its colour.
pub struct Area {
    pub code: &'static str,
    pub href: Option<String>,
    /// The figure, and below it the name.
    pub tip: String,
    pub fill: Fill,
}

/// Departments coloured by a figure.
pub fn shaded(areas: &[Area]) -> Html {
    let fill = |area: &Area| match area.fill {
        Fill::Step(step) => format!("fill:{}", RAMP[step.min(RAMP.len() - 1)]),
        Fill::Nothing => "fill:var(--mist-2)".to_owned(),
        Fill::Unknown => "fill:url(#sin-dato)".to_owned(),
    };
    sheet(|code| {
        let area = areas.iter().find(|area| area.code == code)?;
        Some((area.href.clone(), area.tip.clone(), fill(area)))
    })
}

/// Where a department is within the country.
pub fn locator(place: &Place) -> Html {
    let department = place.department();
    sheet(|code| {
        let other = crate::places::get(code)?;
        let here = other.code == department.code;
        let color = if here { "fill:var(--s1)" } else { "fill:var(--mist-2)" };
        Some((Some(other.href()), other.name.clone(), color.to_owned()))
    })
}

/// Link, words on hover and style of each department by its code.
fn sheet(area: impl Fn(&str) -> Option<(Option<String>, String, String)>) -> Html {
    let box_ = format!("0 0 {WIDTH} {}", SHEET.height);
    html! {
        div.map aria-hidden="true" {
            svg viewBox=(box_) {
                defs {
                    pattern id="sin-dato" width="9" height="9" patternUnits="userSpaceOnUse"
                        patternTransform="rotate(45)" {
                        rect width="9" height="9" fill="var(--paper)" {}
                        path d="M0 0v9" stroke="var(--edge)" stroke-width="2" {}
                    }
                }
                @for outline in &SHEET.outlines {
                    @if let Some((href, tip, style)) = area(&outline.code) {
                        a href=[href] tabindex="-1" data-tip=(tip) {
                            path d=(outline.path) style=(style) {}
                        }
                    }
                }
            }
        }
    }
}

/// Lower bound of each colour, splitting the figures into groups of about the same size.
pub fn bounds(figures: &[f64]) -> Vec<f64> {
    let mut sorted = figures.to_vec();
    sorted.sort_by(f64::total_cmp);
    let groups = RAMP.len().min(sorted.len());
    let mut bounds: Vec<f64> =
        (0..groups).map(|group| sorted[group * sorted.len() / groups]).collect();
    bounds.dedup();
    bounds
}

/// The position in the ramp of a figure within `bounds`. Few groups use the whole ramp too, so
/// the highest one is always the darkest.
pub fn shade(bounds: &[f64], figure: f64) -> usize {
    let group = bounds.iter().rposition(|bound| *bound <= figure).unwrap_or_default();
    (group + 1) * RAMP.len() / bounds.len().max(1) - 1
}

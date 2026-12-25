//! The profile of the State: every table of the national catalogue drawn as a mountain range.
//! Each topic is a massif and each class of table one of its peaks. The height is the number of
//! rows and the width grows with the number of tables.

use std::{cmp::Reverse, collections::HashMap, fmt::Write as _, sync::LazyLock};

use traza_kit::fmt;
use traza_web::{
    Html, html,
    ui::{self, Column, cell},
};

use crate::{
    atlas::{Atlas, atlas},
    model::{Record, Topic, model},
};

/// The drawing measures a thousand by a hundred and stretches to the page.
const WIDTH: f32 = 1000.0;
/// Gap between two massifs.
const GAP: f32 = 12.0;
/// Power of ten at the top edge. The largest table has three hundred million rows.
const TOP: f32 = 9.0;
/// How much wider than its place a mountain is, so that a massif reads as one range.
const SPREAD: f32 = 7.0;
/// Heights with a line across the drawing: power of ten and name.
const LEVELS: [(f32, &str); 3] = [(3.0, "mil filas"), (6.0, "un millón"), (8.0, "cien millones")];
/// Peaks with their name above them.
const NAMED: usize = 6;
/// Half of the width that a letter of a name takes, in units of the drawing.
const LETTER: f32 = 3.2;

/// One class of table inside its topic.
struct Peak {
    record: &'static Record,
    /// Where its tables are.
    from: f32,
    width: f32,
    /// Where the mountain touches the ground.
    foot: (f32, f32),
    tables: usize,
    rows: i64,
    /// Rows of its largest table.
    largest: i64,
}

impl Peak {
    fn at(&self) -> f32 {
        self.from + self.width / 2.0
    }

    /// Outline of the mountain and of its side in the shade.
    fn slopes(&self) -> (String, String) {
        let (left, right) = self.foot;
        let (at, top) = (self.at(), 100.0 - height(self.largest));
        // The slope is gentle at the foot and steep near the summit.
        let bend = |foot: f32| at + (foot - at) * 0.42;
        let low = top + (100.0 - top) * 0.62;
        let whole = format!(
            "M{left:.1} 100Q{:.1} {low:.1} {at:.1} {top:.1}Q{:.1} {low:.1} {right:.1} 100Z",
            bend(left),
            bend(right)
        );
        let shade =
            format!("M{at:.1} {top:.1}Q{:.1} {low:.1} {right:.1} 100H{at:.1}Z", bend(right));
        (whole, shade)
    }
}

struct Massif {
    topic: &'static Topic,
    from: f32,
    width: f32,
    tables: usize,
    rows: i64,
    largest: i64,
    /// Row of its name under the drawing, so that names do not touch.
    line: usize,
}

struct Relief {
    massifs: Vec<Massif>,
    /// From the highest to the lowest, so that the ones in front never hide a summit.
    peaks: Vec<Peak>,
    /// Place and height of each table, in the order of the catalogue.
    tables: Vec<Option<(f32, f32)>>,
}

static RELIEF: LazyLock<Option<Relief>> = LazyLock::new(|| atlas().ok().map(Relief::new));

fn height(rows: i64) -> f32 {
    ((rows.max(0) + 1) as f32).log10() / TOP * 100.0
}

impl Relief {
    fn new(atlas: &Atlas) -> Self {
        let mut classes: HashMap<&str, Vec<usize>> = HashMap::new();
        for (at, reading) in atlas.readings.iter().enumerate() {
            if let Some(record) = reading.record {
                classes.entry(record.id).or_default().push(at);
            }
        }
        let rows = |at: &usize| atlas.tables[*at].rows;
        for tables in classes.values_mut() {
            tables.sort_by_key(|at| Reverse(rows(at)));
        }
        let of = |topic: &'static Topic| {
            let mut own: Vec<(&'static Record, &Vec<usize>)> = model()
                .records
                .iter()
                .filter(|record| record.topic == topic)
                .filter_map(|record| Some((record, classes.get(record.id)?)))
                .collect();
            own.sort_by_key(|(_, tables)| Reverse(tables.first().map_or(0, rows)));
            centred(own)
        };
        let topics: Vec<_> = model().topics.iter().map(|topic| (topic, of(topic))).collect();
        let size = |peaks: &[(&Record, &Vec<usize>)]| {
            peaks.iter().map(|(_, tables)| tables.len()).sum::<usize>()
        };
        let wide = |tables: usize| (tables as f32).sqrt();
        let whole: f32 = topics.iter().map(|(_, peaks)| wide(size(peaks))).sum();
        let scale = (WIDTH - GAP * (topics.len() - 1) as f32) / whole;

        let mut relief =
            Self { massifs: Vec::new(), peaks: Vec::new(), tables: vec![None; atlas.tables.len()] };
        let mut x = 0.0;
        for (topic, own) in topics {
            let tables = size(&own);
            let width = wide(tables) * scale;
            let whole: f32 = own.iter().map(|(_, tables)| wide(tables.len())).sum();
            let mut from = x;
            let mut largest = 0;
            let mut sum = 0;
            for (record, tables) in own {
                let place = width * wide(tables.len()) / whole;
                let half = place * SPREAD / 2.0;
                let at = from + place / 2.0;
                let peak = Peak {
                    record,
                    from,
                    width: place,
                    foot: (
                        (at - half).max(x - GAP * 0.45),
                        (at + half).min(x + width + GAP * 0.45),
                    ),
                    tables: tables.len(),
                    rows: tables.iter().map(rows).sum(),
                    largest: tables.first().map_or(0, rows),
                };
                relief.lay(atlas, tables, &peak);
                largest = largest.max(peak.largest);
                sum += peak.rows;
                relief.peaks.push(peak);
                from += place;
            }
            relief.massifs.push(Massif {
                topic,
                from: x,
                width,
                tables,
                rows: sum,
                largest,
                line: 0,
            });
            x += width + GAP;
        }
        relief.peaks.sort_by_key(|peak| Reverse(peak.largest));
        relief.place_names();
        relief
    }

    /// Lays the tables of a class along its width, the largest at the centre.
    fn lay(&mut self, atlas: &Atlas, tables: &[usize], peak: &Peak) {
        let step = peak.width / tables.len() as f32;
        for (index, table) in centred(tables.to_vec()).into_iter().enumerate() {
            let x = peak.from + step * (index as f32 + 0.5);
            self.tables[table] = Some((x, height(atlas.tables[table].rows)));
        }
    }

    /// Puts each name in the first line where it does not touch another.
    fn place_names(&mut self) {
        let mut ends = [f32::MIN; 3];
        for massif in &mut self.massifs {
            let half = massif.topic.label.chars().count() as f32 * 3.6 + 6.0;
            let centre = massif.from + massif.width / 2.0;
            massif.line = ends.iter().position(|end| centre - half > *end).unwrap_or(2);
            ends[massif.line] = centre + half;
        }
    }

    /// The highest peaks with room for their name: nothing under it is higher, and it touches
    /// neither another name nor an edge.
    fn summits(&self) -> Vec<&Peak> {
        let half = |peak: &Peak| peak.record.label.chars().count() as f32 * LETTER + 6.0;
        let mut named: Vec<&Peak> = Vec::new();
        for peak in &self.peaks {
            let (at, half_) = (peak.at(), half(peak));
            let inside = at - half_ > 0.0 && at + half_ < WIDTH;
            let apart = named.iter().all(|other| (other.at() - at).abs() > half(other) + half_);
            let highest = self
                .peaks
                .iter()
                .take_while(|other| other.largest > peak.largest)
                .all(|other| (other.at() - at).abs() > half_);
            if inside && apart && highest {
                named.push(peak);
            }
            if named.len() == NAMED {
                break;
            }
        }
        named
    }

    /// Where the tables of a search are, as lines up to their height.
    fn hits(&self, tables: &[usize]) -> String {
        let mut highest: HashMap<u16, f32> = HashMap::new();
        for (x, y) in tables.iter().filter_map(|at| self.tables[*at]) {
            let best = highest.entry((x * 2.0) as u16).or_default();
            *best = best.max(y);
        }
        let mut path = String::new();
        for (x, y) in highest {
            let _ = write!(path, "M{:.1} 100V{:.1}", f32::from(x) / 2.0 + 0.25, 100.0 - y.max(2.0));
        }
        path
    }
}

/// The first at the centre and the rest at one side and the other, as a mountain falls.
fn centred<T>(values: Vec<T>) -> Vec<T> {
    let mut row = std::collections::VecDeque::with_capacity(values.len());
    for (index, value) in values.into_iter().enumerate() {
        if index % 2 == 0 {
            row.push_back(value);
        } else {
            row.push_front(value);
        }
    }
    row.into()
}

/// The whole drawing. `found` are the tables of a search, which stand out over the rest.
pub fn profile(found: Option<&[usize]>) -> Html {
    let Some(relief) = RELIEF.as_ref() else { return html! {} };
    let share = |x: f32| x / WIDTH * 100.0;
    let tables = |count: usize| fmt::count(count as i64, "tabla", "tablas");
    html! {
        figure.relief data-found[found.is_some()] {
            figcaption {
                b { "Perfil del Estado" }
                span {
                    "Cada montaña es una clase de tabla. Su altura dice cuántas filas tiene la tabla más grande y su ancho crece con el número de tablas."
                }
            }
            div.range {
                (mountains(relief, found))
                @for (power, name) in LEVELS {
                    span.level style=(format!("--y:{:.2}", power / TOP * 100.0)) { (name) }
                }
                @for peak in &relief.peaks {
                    a.peak href=(format!("/sources?clase={}", peak.record.id)) tabindex="-1"
                        style=(format!("--x:{:.2};--w:{:.2}", share(peak.from), share(peak.width)))
                        data-tip=(format!("{}|{}, {} filas en total|La más grande tiene {}",
                            peak.record.label, tables(peak.tables), short(peak.rows), short(peak.largest)))
                        aria-label=(peak.record.label) {}
                }
                @for (rank, peak) in relief.summits().into_iter().enumerate() {
                    span.summit data-rank=(rank) aria-hidden="true"
                        style=(format!("--x:{:.2};--y:{:.2}", share(peak.at()), height(peak.largest))) {
                        b { (peak.record.label) } (short(peak.largest))
                    }
                }
            }
            ul.massifs {
                @for massif in &relief.massifs {
                    li data-line=(massif.line)
                        style=(format!("--x:{:.2}", share(massif.from + massif.width / 2.0))) {
                        a href=(format!("/sources?tema={}", massif.topic.id)) { (massif.topic.label) }
                    }
                }
            }
            @if found.is_none() { (figures(relief)) }
        }
    }
}

fn mountains(relief: &Relief, found: Option<&[usize]>) -> Html {
    let bounds = [0.0, LEVELS[0].0, LEVELS[1].0, LEVELS[2].0, TOP];
    html! {
        svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true" {
            defs {
                linearGradient id="alturas" gradientUnits="userSpaceOnUse" x1="0" y1="100" x2="0" y2="0" {
                    @for (tint, limits) in bounds.windows(2).enumerate() {
                        @for power in limits {
                            stop offset=(power / TOP) stop-color=(format!("var(--h{tint})")) {}
                        }
                    }
                }
            }
            g.land {
                @for peak in &relief.peaks {
                    @let (whole, shade) = peak.slopes();
                    path fill="url(#alturas)" d=(whole) {}
                    path.shade d=(shade) {}
                }
            }
            @if let Some(found) = found { path.hits d=(relief.hits(found)) {} }
        }
    }
}

/// The same figures as a table, for whoever cannot see the drawing.
fn figures(relief: &Relief) -> Html {
    let heads = [
        Column::new("Tema"),
        Column::num("Tablas"),
        Column::num("Filas"),
        Column::num("Filas de la más grande"),
    ];
    html! {
        details {
            summary { "Ver los datos" }
            (ui::table(heads).label("Tablas y filas por tema").rows(relief.massifs.iter().map(
                |massif| vec![
                    cell(massif.topic.label),
                    cell(fmt::int(massif.tables as i64)),
                    cell(fmt::int(massif.rows)),
                    cell(fmt::int(massif.largest)),
                ],
            )))
        }
    }
}

/// `165 millones`, `3,9 millones`, `802 mil` or `914`.
pub fn short(count: i64) -> String {
    let count = count.max(0);
    let scaled = |by: i64, name: &str| {
        let value = count as f64 / by as f64;
        format!("{} {name}", fmt::float(value, u32::from(value < 10.0)))
    };
    match count {
        1_000_000_000.. => scaled(1_000_000, "millones"),
        999_500.. if count < 1_050_000 => "1 millón".to_owned(),
        999_500.. => scaled(1_000_000, "millones"),
        10_000.. => scaled(1_000, "mil"),
        _ => fmt::int(count),
    }
}

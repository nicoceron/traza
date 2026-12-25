//! Charts drawn on the server with HTML, so their text keeps its size on any screen. Each one
//! has a title that says what it shows, values on hover and focus, and the same data as a
//! table.

use std::fmt::Write as _;

use maud::{Html, html};
use traza_kit::fmt::float;

use super::{Column, cell, table};

/// Series colours in fixed order. The order passes the colour-blind separation checks.
pub const SERIES: [&str; 5] = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)"];

/// Sequential ramp for maps, from less to more.
pub const RAMP: [&str; 6] =
    ["var(--r0)", "var(--r1)", "var(--r2)", "var(--r3)", "var(--r4)", "var(--r5)"];

/// Title, explanation and how to write a value.
pub struct Chart<'a> {
    pub title: &'a str,
    pub note: &'a str,
    /// Name of the category axis, used in the table.
    pub axis: &'a str,
    pub format: &'a dyn Fn(f64) -> String,
}

pub struct Series {
    pub name: String,
    /// One value per position. `None` leaves a gap, never a zero.
    pub values: Vec<Option<f64>>,
}

impl Chart<'_> {
    fn frame(&self, keys: &[&str], plot: Html, data: Html) -> Html {
        let data = html! { details { summary { "Ver los datos" } (data) } };
        self.figure(keys, html! { (plot) (data) })
    }

    fn figure(&self, keys: &[&str], body: Html) -> Html {
        html! {
            figure.chart aria-label=(self.title) {
                figcaption {
                    b { (self.title) }
                    @if !self.note.is_empty() { span { (self.note) } }
                }
                @if keys.len() > 1 {
                    ul.keys {
                        @for (index, name) in keys.iter().enumerate() {
                            li { i style=(format!("--c:{}", color(index))) {} (name) }
                        }
                    }
                }
                (body)
            }
        }
    }

    fn data(&self, labels: &[String], series: &[Series]) -> Html {
        let columns = std::iter::once(Column::new(self.axis))
            .chain(series.iter().map(|series| Column::num(series.name.clone())));
        let rows = labels.iter().enumerate().map(|(index, label)| {
            let values = series.iter().map(|series| {
                super::num(series.values.get(index).copied().flatten().map(self.format))
            });
            std::iter::once(cell(label.as_str())).chain(values).collect()
        });
        html! { (table(columns).label(self.title).rows(rows)) }
    }

    /// Axis, gridlines and labels shared by the charts with a vertical scale.
    fn plot(&self, labels: &[String], scale: &Scale, marks: Html, ends: Html) -> Html {
        let ticks: Vec<(f64, String)> =
            scale.ticks.iter().map(|tick| (scale.share(*tick), (self.format)(*tick))).collect();
        let widest = ticks.iter().map(|(_, text)| text.as_str()).max_by_key(|text| text.len());
        // Twelve years fit where only seven months do.
        let longest = labels.iter().map(|label| label.chars().count()).max().unwrap_or_default();
        let every = labels.len().div_ceil(60 / longest.clamp(5, 20)).max(1);
        html! {
            div.plot {
                div.ys aria-hidden="true" data-size=[widest] {
                    @for (at, text) in &ticks { span style=(format!("--y:{at:.2}")) { (text) } }
                }
                div.area {
                    @for (at, _) in &ticks { hr style=(format!("--y:{at:.2}")); }
                    (marks)
                }
                (ends)
                div.xs aria-hidden="true" {
                    @for (index, label) in labels.iter().enumerate() {
                        span.alt[index / every % 2 == 1] {
                            @if index % every == 0 { (label) }
                        }
                    }
                }
            }
        }
    }

    /// Values over time. At most five series. Up to four are named where their line ends, or
    /// in the list above when there is no room beside the lines.
    pub fn lines(&self, labels: &[String], series: &[Series]) -> Html {
        let scale = Scale::new(series.iter().flat_map(|s| s.values.iter().flatten().copied()));
        let count = labels.len().max(1) as f64;
        let x = |index: usize| (index as f64 + 0.5) / count * 100.0;
        let marks = html! {
            svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true" {
                @for (index, series) in series.iter().take(SERIES.len()).enumerate() {
                    @for run in runs(&series.values) {
                        path stroke=(color(index)) d=(path(&run, &x, &scale)) {}
                    }
                }
            }
            @for (index, series) in series.iter().take(SERIES.len()).enumerate() {
                @if let Some((at, value)) = last(&series.values) {
                    i.dot style=(format!("--x:{:.2};--y:{:.2};--c:{}", x(at), scale.share(value), color(index))) {}
                }
            }
            div.slots.cross {
                @for (index, label) in labels.iter().enumerate() {
                    @let tip = tip(label, series, index, self.format);
                    div tabindex="0" role="img" aria-label=(tip.replace('|', ", ")) data-tip=(tip) {}
                }
            }
        };
        let keys: Vec<&str> = series.iter().map(|series| series.name.as_str()).collect();
        let ends = names(series, &scale);
        self.frame(&keys, self.plot(labels, &scale, marks, ends), self.data(labels, series))
    }

    /// Amounts per period, from a zero baseline.
    pub fn columns(&self, labels: &[String], values: &[Option<f64>]) -> Html {
        let scale = Scale::new(values.iter().flatten().copied().chain([0.0]));
        let zero = scale.share(0.0);
        let marks = html! {
            div.slots {
                @for (label, value) in labels.iter().zip(values) {
                    @let text = value.map_or_else(|| "Sin dato".to_owned(), self.format);
                    div tabindex="0" role="img" aria-label={ (label) ", " (text) } data-tip={ (text) "|" (label) } {
                        @if let Some(value) = value {
                            @let share = scale.share(*value);
                            i.m.down[*value < 0.0]
                                style=(format!("--y:{:.2};--v:{:.2}", share.min(zero), (share - zero).abs())) {}
                        }
                    }
                }
            }
        };
        let series = [Series { name: "Valor".into(), values: values.to_vec() }];
        self.frame(&[], self.plot(labels, &scale, marks, html! {}), self.data(labels, &series))
    }

    /// Estimates with their confidence interval: label, low, estimate, high.
    pub fn intervals(&self, rows: &[(String, f64, f64, f64)]) -> Html {
        self.ranges(["Límite inferior", "Estimación", "Límite superior"], rows)
    }

    /// The intervals of a table that the page shows right below, so the chart does not repeat
    /// its data.
    pub fn intervals_above(&self, rows: &[(String, f64, f64, f64)]) -> Html {
        self.figure(&[], self.bands(rows))
    }

    fn bands(&self, rows: &[(String, f64, f64, f64)]) -> Html {
        let scale = Scale::new(rows.iter().flat_map(|row| [row.1, row.3]));
        html! {
            div.ranges {
                @for (name, low, middle, high) in rows {
                    @let tip = format!("{}|{name}|Entre {} y {}", (self.format)(*middle), (self.format)(*low), (self.format)(*high));
                    div tabindex="0" role="img" aria-label=(tip.replace('|', ", ")) data-tip=(tip) {
                        span { (name) }
                        div.band {
                            @for tick in &scale.ticks { hr style=(format!("--x:{:.2}", scale.share(*tick))); }
                            i.m style=(format!("--x:{:.2};--v:{:.2}", scale.share(*low), scale.share(*high) - scale.share(*low))) {}
                            b style=(format!("--x:{:.2}", scale.share(*middle))) {}
                        }
                    }
                }
                div.foot aria-hidden="true" {
                    span {}
                    div.band {
                        @for (index, tick) in scale.ticks.iter().enumerate() {
                            span.alt[index % 2 == 1] style=(format!("--x:{:.2}", scale.share(*tick))) { ((self.format)(*tick)) }
                        }
                    }
                }
            }
        }
    }

    /// The same drawing for ranges that are not estimates, with the names of their three values.
    pub fn ranges(&self, names: [&str; 3], rows: &[(String, f64, f64, f64)]) -> Html {
        let columns = std::iter::once(Column::new(self.axis)).chain(names.map(Column::num));
        let data =
            table(columns).label(self.title).rows(rows.iter().map(|(name, low, middle, high)| {
                vec![
                    cell(name.as_str()),
                    cell((self.format)(*low)),
                    cell((self.format)(*middle)),
                    cell((self.format)(*high)),
                ]
            }));
        self.frame(&[], self.bands(rows), html! { (data) })
    }

    /// Parts of one whole. Up to five parts.
    pub fn parts(&self, parts: &[(String, f64)]) -> Html {
        let total = parts.iter().map(|part| part.1).sum::<f64>().max(f64::EPSILON);
        let plot = html! {
            div.parts {
                @for (index, (name, value)) in parts.iter().enumerate().filter(|(_, part)| part.1 > 0.0) {
                    @let share = value / total * 100.0;
                    div.m tabindex="0" role="img" aria-label={ (name) ", " (float(share, 1)) " %" }
                        data-tip={ ((self.format)(*value)) "|" (name) "|" (float(share, 1)) " %" }
                        style=(format!("--v:{share:.3};--c:{}", color(index))) {
                        @if share >= 12.0 { (float(share, 0)) " %" }
                    }
                }
            }
        };
        let names: Vec<&str> = parts.iter().map(|part| part.0.as_str()).collect();
        let data = table([Column::new(self.axis), Column::num("Valor")]).rows(
            parts
                .iter()
                .map(|(name, value)| vec![cell(name.as_str()), cell((self.format)(*value))]),
        );
        self.frame(&names, plot, html! { (data) })
    }
}

fn color(index: usize) -> &'static str {
    SERIES[index % SERIES.len()]
}

/// The name of each line beside its last value, moved apart so that none covers another.
fn names(series: &[Series], scale: &Scale) -> Html {
    /// Height of a name in hundredths of the plot.
    const APART: f64 = 8.0;
    if !(2..=4).contains(&series.len()) {
        return html! {};
    }
    let end = |(index, series): (usize, &Series)| {
        last(&series.values).map(|(_, value)| (index, scale.share(value)))
    };
    let mut ends: Vec<(usize, f64)> = series.iter().enumerate().filter_map(end).collect();
    ends.sort_by(|a, b| a.1.total_cmp(&b.1));
    let mut floor = 0.0_f64;
    for (_, at) in &mut ends {
        *at = at.max(floor);
        floor = *at + APART;
    }
    let mut ceiling = 100.0_f64;
    for (_, at) in ends.iter_mut().rev() {
        *at = at.min(ceiling);
        ceiling = *at - APART;
    }
    let widest = series.iter().map(|series| &series.name).max_by_key(|name| name.chars().count());
    html! {
        div.ends aria-hidden="true" data-size=[widest] {
            @for (index, at) in ends {
                span style=(format!("--y:{at:.2};--c:{}", color(index))) { (series[index].name) }
            }
        }
    }
}

/// Linear scale with round ticks.
struct Scale {
    low: f64,
    high: f64,
    ticks: Vec<f64>,
}

impl Scale {
    fn new(values: impl Iterator<Item = f64>) -> Self {
        let (mut low, mut high) = values
            .filter(|value| value.is_finite())
            .fold((f64::INFINITY, f64::NEG_INFINITY), |(low, high), v| (low.min(v), high.max(v)));
        if !low.is_finite() {
            (low, high) = (0.0, 1.0);
        }
        // Keep zero in view when the data is near it, so small changes do not look dramatic.
        if low > 0.0 && low < high * 0.6 {
            low = 0.0;
        }
        if (high - low).abs() < f64::EPSILON {
            high = low + low.abs().max(1.0);
        }
        let raw = (high - low) / 4.0;
        let power = 10_f64.powf(raw.log10().floor());
        let step = [1.0, 2.0, 2.5, 5.0, 10.0]
            .into_iter()
            .map(|multiple| multiple * power)
            .find(|step| *step >= raw)
            .unwrap_or(raw);
        let first = (low / step).floor() as i64;
        let last = (high / step).ceil() as i64;
        let ticks: Vec<f64> = (first..=last).map(|index| index as f64 * step).collect();
        Self { low: ticks[0], high: ticks[ticks.len() - 1], ticks }
    }

    /// Position from 0 to 100.
    fn share(&self, value: f64) -> f64 {
        (value - self.low) / (self.high - self.low) * 100.0
    }
}

/// Consecutive runs of known values.
fn runs(values: &[Option<f64>]) -> Vec<Vec<(usize, f64)>> {
    let mut runs = vec![Vec::new()];
    for (index, value) in values.iter().enumerate() {
        match (value, runs.last_mut()) {
            (Some(value), Some(run)) => run.push((index, *value)),
            _ => runs.push(Vec::new()),
        }
    }
    runs.retain(|run| !run.is_empty());
    runs
}

fn last(values: &[Option<f64>]) -> Option<(usize, f64)> {
    values.iter().enumerate().rev().find_map(|(index, value)| value.map(|value| (index, value)))
}

fn path(points: &[(usize, f64)], x: &dyn Fn(usize) -> f64, scale: &Scale) -> String {
    let mut out = String::new();
    for (step, (index, value)) in points.iter().enumerate() {
        let verb = if step == 0 { 'M' } else { 'L' };
        let _ = write!(out, "{verb}{:.2} {:.2}", x(*index), 100.0 - scale.share(*value));
    }
    if points.len() == 1 {
        out.push_str("h.4");
    }
    out
}

fn tip(label: &str, series: &[Series], index: usize, format: &dyn Fn(f64) -> String) -> String {
    let value = |series: &Series| {
        let value = series.values.get(index).copied().flatten();
        value.map_or_else(|| "Sin dato".into(), format)
    };
    if let [only] = series {
        return format!("{}|{label}", value(only));
    }
    let rows = series.iter().map(|series| format!("{} {}", value(series), series.name));
    std::iter::once(label.to_owned()).chain(rows).collect::<Vec<_>>().join("|")
}

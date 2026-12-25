//! Figures drawn as bars, columns and tables.

use std::borrow::Cow;

use rust_decimal::prelude::ToPrimitive as _;
use traza_kit::fmt;
use traza_web::{
    Html, html,
    ui::{self, Column, cell, chart::Chart, num},
};

use super::{labels, legend::Legend, scene::Scene, view::Tab, words};
use crate::{
    briefs::{Row, exact},
    layers::{self, Layer, Reading},
    selection::{Distribution, Selection, Shape, Share, together},
};

/// A heading and the distributions under it, by the beginning of their names.
type Heading = (&'static str, &'static [&'static str]);

fn headings(reading: Reading) -> &'static [Heading] {
    match reading {
        Reading::CensusBlocks => &[
            ("Quiénes viven", &["sex", "age", "education"]),
            ("Qué amenazas hay", &["exposure_"]),
            ("Cómo son las viviendas", &["dwelling_type", "occupancy", "stratum", "services"]),
        ],
        Reading::PopulationZones => &[("Quiénes viven", &["sex", "age"])],
        Reading::Buildings => &[
            ("Qué tan altas son", &["floors"]),
            ("Sótanos, voladizos y mejoras", &["basements", "cantilever", "improvement"]),
        ],
        Reading::Events => &[
            ("Qué tan graves fueron", &["severity", "crash_class"]),
            ("Cuándo ocurren", &["hour", "weekday", "year"]),
            ("En qué localidad", &["locality"]),
        ],
        Reading::Sites => &[("Qué tipo de sitios son", &["group", "subgroup"])],
        Reading::Zones => &[("Cómo se reparte el suelo", &["area_"])],
    }
}

/// The main figures of one place.
pub fn totals(layer: Option<&Layer>, found: &Selection) -> Html {
    html! {
        dl.facts.geo-totals {
            @for total in &found.totals {
                div {
                    dt { (labels::total(layer, &total.name, &total.label)) }
                    dd {
                        @match total.value {
                            Some(value) => (words::figure(value, total.unit.as_deref())),
                            None => span.muted { "Sin dato publicado" },
                        }
                    }
                }
            }
        }
    }
}

/// From 0 to 100.
fn share(value: f64, of: f64) -> f64 {
    if of > 0.0 { 100.0 * value / of } else { 0.0 }
}

/// How the second place differs, in words.
fn gap(row: &Row) -> Option<String> {
    let difference = exact(row.difference.as_deref()?)?.to_f64()?;
    let size = |value: f64| match row.unit.as_deref() {
        Some("%") => words::points(value),
        unit => words::figure(value, unit),
    };
    let gap = size(difference.abs());
    Some(match difference {
        0.0 => "Igual en los dos".into(),
        _ if gap == size(0.0) => "Casi igual en los dos".into(),
        d if d > 0.0 => format!("{gap} más en B"),
        _ => format!("{gap} menos en B"),
    })
}

/// Both places figure by figure, as bars beside the map and as a table without it.
pub fn comparison(layer: Option<&Layer>, rows: &[Row], narrow: bool) -> Html {
    // The number of records repeats the first figure of every layer.
    let rows = rows.iter().filter(|row| row.name != "record_count");
    let show = |row: &Row, text: Option<&String>| {
        let value = text.and_then(|text| exact(text)?.to_f64())?;
        Some((value, words::figure(value, row.unit.as_deref())))
    };
    if !narrow {
        let numbers = ["A", "B", "Diferencia"].map(Column::num);
        let columns = [Column::new("Dato")].into_iter().chain(numbers);
        return html! {
            (ui::table(columns).caption("Los dos lugares").rows(rows.map(|row| vec![
                cell(labels::total(layer, &row.name, &row.label)),
                num(show(row, row.left.as_ref()).map(|(_, text)| text)),
                num(show(row, row.right.as_ref()).map(|(_, text)| text)),
                num(gap(row)),
            ])))
        };
    }
    html! {
        dl.geo-pairs {
            @for row in rows {
                @let ends = [show(row, row.left.as_ref()), show(row, row.right.as_ref())];
                @let most = ends.iter().flatten().map(|(value, _)| *value).fold(0.0, f64::max);
                div {
                    dt { (labels::total(layer, &row.name, &row.label)) }
                    @for (name, end) in ["A", "B"].into_iter().zip(&ends) {
                        dd {
                            span { (name) }
                            i style=(format!("--v:{:.2}", share(end.as_ref().map_or(0.0, |end| end.0), most))) {}
                            b { (end.as_ref().map_or("Sin dato", |end| end.1.as_str())) }
                        }
                    }
                    @if let Some(gap) = gap(row) { dd.muted { (gap) } }
                }
            }
        }
    }
}

/// The numbers that a part covers: `6-7` from 6 to 7, `31+` from 31 on.
fn covers(key: &str) -> Option<(i64, i64)> {
    if let Some(from) = key.strip_suffix('+') {
        return Some((from.parse().ok()?, i64::MAX));
    }
    let (from, to) = key.split_once('-').unwrap_or((key, key));
    Some((from.parse().ok()?, to.parse().ok()?))
}

/// The distributions of a reading. The parts that a filter leaves out were not read, so they are
/// not shown as zeros.
pub fn read(found: &Selection) -> impl Iterator<Item = Cow<'_, Distribution>> {
    found.distributions.iter().map(|distribution| {
        let kept = found.filters.get(&distribution.name).map(Vec::as_slice);
        let ends = |text: &String| text.parse::<i64>().ok();
        let Some([low, high]) = kept else { return Cow::Borrowed(distribution) };
        let Some((low, high)) = ends(low).zip(ends(high)) else {
            return Cow::Borrowed(distribution);
        };
        let mut distribution = distribution.clone();
        distribution
            .items
            .retain(|item| covers(&item.key).is_none_or(|(from, to)| from <= high && to >= low));
        Cow::Owned(distribution)
    })
}

pub fn distributions(scene: &Scene) -> Html {
    let layer = scene.view.layer;
    let narrow = scene.view.tab == Tab::Map;
    let first: Option<Vec<_>> = scene.first.as_ref().map(|(found, _)| read(found).collect());
    let draw = |distribution: &Distribution| {
        let same = |other: &&Cow<'_, Distribution>| other.name == distribution.name;
        match first.as_ref().and_then(|all| all.iter().find(same)) {
            Some(other) => side_by_side(layer, other, distribution),
            None if narrow => drawing(layer, distribution),
            None => listing(distribution),
        }
    };
    let all: Vec<_> = read(&scene.found).collect();
    let under = |names: &'static [&'static str]| {
        let fits = |d: &&Distribution| names.iter().any(|name| d.name.starts_with(name));
        all.iter().map(|distribution| &**distribution).filter(fits).collect::<Vec<_>>()
    };
    let groups = headings(layer.reading).iter().map(|(heading, names)| (heading, under(names)));
    let groups = groups.filter(|(_, group)| !group.is_empty());
    html! {
        div.stack[!narrow] {
            @for (index, (heading, group)) in groups.enumerate() {
                @if narrow {
                    details.more open[index == 0] {
                        summary { (heading) }
                        div.stack { @for distribution in group { (draw(distribution)) } }
                    }
                } @else {
                    section {
                        h2 { (heading) }
                        div.cols { @for distribution in group { (draw(distribution)) } }
                    }
                }
            }
            @if first.is_none() { (statistics(&scene.found, narrow)) }
        }
    }
}

/// Whether the parts add up to one whole, so that a percentage means something.
fn adds_up(distribution: &Distribution) -> bool {
    distribution.name != "services"
}

fn sum(distribution: &Distribution) -> f64 {
    distribution.items.iter().map(|item| item.value).sum()
}

/// Colours of the bars, when the map paints the same parts.
fn palette(layer: &Layer, distribution: &Distribution) -> Option<Legend> {
    match distribution.name.as_str() {
        "severity" | "area_by_category" | "area_by_value" => Some(Legend::of(layer)),
        name => layers::find(name.strip_prefix("exposure_")?).map(Legend::of),
    }
}

fn notes(distribution: &Distribution) -> Option<String> {
    let missing = distribution.missing.filter(|missing| *missing > 0.0);
    let missing = missing.map(|missing| format!("{} sin dato.", fmt::float(missing, 0)));
    let all: Vec<_> = labels::note(distribution).into_iter().chain(missing).collect();
    (!all.is_empty()).then(|| all.join(" "))
}

/// A distribution that could not be read. Its title and the reason, because a table without rows
/// would read as if there were nothing.
fn unread(distribution: &Distribution) -> Html {
    let title = labels::title(distribution);
    html! {
        figure.chart aria-label=(title) {
            figcaption {
                b { (title) }
                @if let Some(why) = notes(distribution) { span { (why) } }
            }
        }
    }
}

/// A distribution as bars, or as columns when its order is a scale with many steps.
pub fn drawing(layer: &Layer, distribution: &Distribution) -> Html {
    if distribution.unread().is_some() {
        return unread(distribution);
    }
    let unit = distribution.unit.as_deref();
    let items = &distribution.items;
    let note = notes(distribution).unwrap_or_default();
    let title = labels::title(distribution);
    let scale = distribution.kind == Shape::Histogram || distribution.name == "age";
    if items.len() > 10 && scale {
        let step = |item: &Share| labels::tick(&distribution.name, &item.label);
        let steps: Vec<String> = items.iter().map(step).collect();
        let values: Vec<Option<f64>> = items.iter().map(|item| Some(item.value)).collect();
        let format = |value: f64| words::figure(value, unit);
        let axis = labels::parts(&distribution.name);
        return Chart { title: &title, note: &note, axis, format: &format }
            .columns(&steps, &values);
    }
    let palette = palette(layer, distribution);
    let sum = sum(distribution);
    let most = items.iter().map(|item| item.value).fold(0.0, f64::max);
    let bar = |item: &Share| {
        let color = palette.as_ref().and_then(|legend| legend.color(&item.key, &item.label));
        let color = color.map(|color| format!(";--c:{color}")).unwrap_or_default();
        format!("--v:{:.2}{color}", share(item.value, most))
    };
    html! {
        figure.chart aria-label=(title) {
            figcaption {
                b { (title) }
                @if !note.is_empty() { span { (note) } }
            }
            div.rows {
                @for item in items {
                    div {
                        span.name { (labels::part(&distribution.name, &item.label)) }
                        span.track { i style=(bar(item)) {} }
                        span.num {
                            (words::figure(item.value, unit))
                            @if adds_up(distribution) && sum > 0.0 {
                                small { (words::percent(share(item.value, sum))) }
                            }
                        }
                    }
                }
            }
        }
    }
}

/// A distribution as a table.
pub fn listing(distribution: &Distribution) -> Html {
    if distribution.unread().is_some() {
        return unread(distribution);
    }
    let unit = distribution.unit.as_deref();
    let sum = sum(distribution);
    let parts = adds_up(distribution) && sum > 0.0;
    let mut columns = vec![
        Column::new(labels::parts(&distribution.name)),
        Column::num(unit.map_or_else(|| "Valor".into(), words::capital)),
    ];
    if parts {
        columns.push(Column::num("Proporción"));
    }
    let row = |item: &Share| {
        let name = labels::part(&distribution.name, &item.label);
        let mut row = vec![cell(name), cell(words::figure(item.value, unit))];
        if parts {
            row.push(cell(words::percent(share(item.value, sum))));
        }
        row
    };
    html! {
        div {
            (ui::table(columns).compact().caption(labels::title(distribution)).rows(distribution.items.iter().map(row)))
            @if let Some(note) = notes(distribution) { p.muted.geo-note { (note) } }
        }
    }
}

/// The same distribution in both places. People, dwellings and ground go as proportions, as one
/// place may have many more than the other. A few crashes or sites are too few for a percentage.
fn side_by_side(layer: &Layer, first: &Distribution, second: &Distribution) -> Html {
    if let Some(silent) = [first, second].into_iter().find(|one| one.unread().is_some()) {
        return unread(silent);
    }
    let sums = [sum(first), sum(second)];
    let unit = first.unit.as_deref();
    let few = matches!(layer.reading, Reading::Events | Reading::Sites | Reading::Buildings);
    let parts = !few && adds_up(first) && sums.iter().all(|sum| *sum > 0.0);
    let value = |distribution: &Distribution, sum: f64, label: &str| {
        let item = distribution.items.iter().find(|item| item.label == label);
        let value = item.map_or(0.0, |item| item.value);
        if parts { words::percent(share(value, sum)) } else { words::figure(value, unit) }
    };
    html! {
        (ui::table([Column::new(labels::parts(&first.name)), Column::num("A"), Column::num("B")])
            .compact()
            .caption(labels::title(first))
            .rows(together(layer, first, second).into_iter().map(|label| vec![
                cell(labels::part(&first.name, label)),
                cell(value(first, sums[0], label)),
                cell(value(second, sums[1], label)),
            ])))
    }
}

/// Least, most and middle values of the measured columns.
pub fn statistics(found: &Selection, narrow: bool) -> Html {
    let show = |value: Option<f64>| {
        html! { (value.map_or_else(|| "Sin dato".into(), |value| fmt::float(value, 1))) }
    };
    html! {
        @for statistic in &found.statistics {
            @let title = format!("Resumen de {}", statistic.label.to_lowercase());
            @let table = ui::facts([
                ("Con dato", html! { (fmt::int(statistic.count)) }),
                ("Sin dato", html! { (fmt::int(statistic.missing)) }),
                ("Mínimo", show(statistic.minimum)),
                ("Máximo", show(statistic.maximum)),
                ("Promedio", show(statistic.mean)),
                ("Mediana", show(statistic.median)),
            ]);
            @if narrow { (ui::more(&title, table)) } @else { section { h2 { (title) } (table) } }
        }
    }
}

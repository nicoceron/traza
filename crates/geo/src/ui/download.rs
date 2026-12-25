//! The figures of a view as a table for a spreadsheet.

use std::io;

use http::header;
use traza_kit::{Result, text, time};
use traza_web::{
    Caller, Out, Response,
    axum::{extract::RawQuery, response::IntoResponse},
};

use super::{
    figures, labels,
    pick::{self, Offers},
    reading,
    scene::Scene,
    view::{Asked, View},
    words,
};
use crate::{
    api::READ,
    layers::{Layer, Note},
    manifest::SAMPLE,
    selection::Selection,
    service::known,
};

/// One line: the place, what it belongs to, what it is, its value and its unit.
type Line = [String; 5];

const HEADER: [&str; 5] = ["lugar", "grupo", "dato", "valor", "unidad"];

pub async fn csv(caller: Caller, RawQuery(query): RawQuery) -> Out<Response> {
    caller.require(READ)?;
    let asked = Asked::read(query.as_deref());
    let layer = known(asked.one("layer").unwrap_or_default())?;
    let offers = Offers::read(&caller)?;
    let scene = Scene::read(&caller, &offers, View::read(&asked, layer)).await?;
    let place = text::slug(&pick::whereabouts(layer.city, scene.zone.as_deref()));
    let name = format!("attachment; filename=\"traza-{}-{place}.csv\"", layer.id);
    let kind = "text/csv; charset=utf-8".to_owned();
    let headers = [(header::CONTENT_TYPE, kind), (header::CONTENT_DISPOSITION, name)];
    Ok((headers, write(&scene)?).into_response())
}

/// Columns separated with a semicolon and decimals with a comma, as spreadsheets in Spanish
/// expect. The mark at the beginning tells them that the text is UTF-8.
fn write(scene: &Scene) -> Result<Vec<u8>> {
    let mut lines = vec![HEADER.map(str::to_owned)];
    about(scene, &mut lines);
    let [first, second] = reading::places(scene);
    match &scene.first {
        Some((found, _)) => {
            list(scene.view.layer, &format!("A, {first}"), found, &mut lines);
            list(scene.view.layer, &format!("B, {second}"), &scene.found, &mut lines);
        }
        None => list(scene.view.layer, &reading::title(scene), &scene.found, &mut lines),
    }
    for (named, metres) in &scene.near {
        let place = reading::title(scene);
        let value = decimal(metres.round());
        lines.push([place, named.kind.clone(), named.name.clone(), value, "m".into()]);
    }
    let mut out = csv::WriterBuilder::new().delimiter(b';').from_writer(Vec::from("\u{feff}"));
    for line in lines {
        out.write_record(line.map(harmless)).map_err(io::Error::from)?;
    }
    Ok(out.into_inner().map_err(csv::IntoInnerError::into_error)?)
}

/// A spreadsheet runs a cell that begins like a formula. A quote before it keeps it as text.
fn harmless(cell: String) -> String {
    let cell = cell.replace('\u{a0}', " ");
    let number = cell.replace(',', ".").parse::<f64>().is_ok();
    if !number && cell.starts_with(['=', '+', '-', '@', '\t', '\r']) {
        return format!("'{cell}");
    }
    cell
}

/// Six decimals are more than any source measures, and they leave out the noise of a long sum.
fn decimal(value: f64) -> String {
    ((value * 1e6).round() / 1e6).to_string().replace('.', ",")
}

/// What was read, from where and how.
fn about(scene: &Scene, lines: &mut Vec<Line>) {
    let view = &scene.view;
    let manifest = &scene.edition.manifest;
    let source = &manifest.source;
    let mut say = |name: &str, value: String| {
        lines.push([String::new(), "Lectura".into(), name.into(), value, String::new()]);
    };
    say("Capa", view.layer.name.clone());
    say("Ciudad", view.layer.city.name.into());
    if let Some(circle) = view.first() {
        say("Centro del círculo A", words::coordinates(circle.center()));
    }
    if let Some(circle) = view.circle() {
        let name =
            if view.from.is_some() { "Centro del círculo B" } else { "Centro del círculo" };
        say(name, words::coordinates(circle.center()));
        say("Radio", words::distance(circle.radius_m));
    }
    say("En una frase", reading::finding(scene));
    if scene.is_sample() {
        say("Aviso", SAMPLE.into());
    }
    say("Periodo de los datos", words::plain(&source.content_period));
    say("Fuente leída el", time::moment(manifest.acquisition.retrieved_to));
    say("Fuente", words::plain(&source.title));
    say("Quién publica", words::plain(&source.publisher));
    say("Página de la fuente", source.landing_page.clone());
    let terms = source.terms_url.clone();
    say("Condiciones de uso", terms.unwrap_or_else(|| "La fuente no las dice".into()));
    let notes = &scene.view.layer.notes;
    say("Cómo se leyó", Note::plainly(notes, &scene.found.method).to_owned());
    say("Edición", manifest.revision_id.clone());
}

/// The figures of one place with the words of the page. Written like the source does, a
/// spreadsheet would take the buildings of `6-7` floors for a date.
fn list(layer: &Layer, place: &str, found: &Selection, lines: &mut Vec<Line>) {
    let mut write = |group: &str, name: &str, value: String, unit: Option<&str>| {
        let unit = labels::unit(Some(layer), unit.unwrap_or_default()).to_owned();
        lines.push([place.to_owned(), group.into(), name.into(), value, unit]);
    };
    // What could not be read leaves a line too.
    for silent in found.distributions.iter().filter(|one| one.unread().is_some()) {
        write(&labels::title(silent), "Aviso", labels::note(silent).unwrap_or_default(), None);
    }
    let mut say = |group: &str, name: &str, value: Option<f64>, unit: Option<&str>| {
        write(group, name, value.map_or_else(|| "Sin dato publicado".into(), decimal), unit);
    };
    for total in &found.totals {
        let name = labels::total(Some(layer), &total.name, &total.label);
        say("Totales", name, total.value, total.unit.as_deref());
    }
    for distribution in figures::read(found) {
        let (title, unit) = (labels::title(&distribution), distribution.unit.as_deref());
        for item in &distribution.items {
            let part = labels::part(&distribution.name, &item.label);
            say(&title, &part, Some(item.value), unit);
        }
        if let Some(count) = distribution.missing {
            say(&title, "Sin dato", Some(count), unit);
        }
    }
    for statistic in &found.statistics {
        let unit = statistic.unit.as_deref();
        let group = format!("Resumen de {}", statistic.label.to_lowercase());
        say(&group, "Con dato", Some(statistic.count as f64), None);
        say(&group, "Sin dato", Some(statistic.missing as f64), None);
        say(&group, "Mínimo", statistic.minimum, unit);
        say(&group, "Máximo", statistic.maximum, unit);
        say(&group, "Promedio", statistic.mean, unit);
        say(&group, "Mediana", statistic.median, unit);
    }
}

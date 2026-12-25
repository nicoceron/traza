//! How the figures of an edition were obtained and where they come from.

use traza_kit::{fmt, time};
use traza_web::{
    Html, assets, html,
    ui::{self, Origin},
};

use super::words;
use crate::{
    layers::{self, Note},
    manifest::{Manifest, Quality},
};

/// Reasons for leaving a published record out, with how many there were.
fn left_out(manifest: &Manifest) -> Vec<String> {
    let quality = &manifest.quality;
    let reasons = [
        (quality.unparseable_geometry, "sin una ubicación que se pueda leer"),
        (quality.wrong_geometry_type, "con otro tipo de dibujo"),
        (quality.collapsed_geometry, "sin superficie"),
        (quality.outside_city_bounds, "fuera de la ciudad"),
    ];
    let reasons = reasons.into_iter().filter(|(count, _)| *count > 0);
    reasons.map(|(count, why)| format!("{} {why}", fmt::int(count as i64))).collect()
}

/// Values of a column that the source left out, and values that break the rules of the column.
pub fn gaps(quality: &Quality, field: &str) -> [u64; 2] {
    [&quality.values_missing, &quality.values_out_of_range]
        .map(|counts| counts.get(field).copied().unwrap_or_default())
}

/// `4 sin publicar y 2 fuera de rango`.
pub fn missing([absent, refused]: [u64; 2]) -> String {
    let parts = [(absent, "sin publicar"), (refused, "fuera de rango")];
    let parts = parts.into_iter().filter(|(count, _)| *count > 0);
    parts
        .map(|(count, why)| format!("{} {why}", fmt::int(count as i64)))
        .collect::<Vec<_>>()
        .join(" y ")
}

/// Where the source has gaps. Columns that miss the same are told together.
fn holes(manifest: &Manifest) -> Vec<String> {
    let mut groups: Vec<([u64; 2], Vec<&str>)> = Vec::new();
    for field in &manifest.fields {
        let gaps = gaps(&manifest.quality, &field.name);
        match groups.iter_mut().find(|(same, _)| *same == gaps) {
            _ if gaps == [0, 0] => {}
            Some((_, names)) => names.push(&field.label),
            None => groups.push((gaps, vec![&field.label])),
        }
    }
    let line = |(gaps, names): ([u64; 2], Vec<&str>)| match &names[..] {
        [name] => format!("{name}, {}", missing(gaps)),
        [first, second, ..] if names.len() > 4 => {
            let many = names.len();
            format!("{} en cada una de {many} columnas, como {first} y {second}", missing(gaps))
        }
        _ => format!("{}, {} en cada una", names.join(", "), missing(gaps)),
    };
    groups.into_iter().map(line).collect()
}

fn lines<T: AsRef<str>>(texts: &[T]) -> Html {
    html! { ul { @for text in texts { li { (text.as_ref()) } } } }
}

/// Method, period, source, what was left out and the exact edition.
pub fn facts(manifest: &Manifest, method: Option<&str>) -> Html {
    let source = &manifest.source;
    let quality = &manifest.quality;
    let layer = layers::find(&manifest.layer_id);
    let mut notes: Vec<&str> = Vec::new();
    for note in method.into_iter().chain(manifest.method_notes.iter().map(String::as_str)) {
        let note = layer.map_or(note, |layer| Note::plainly(&layer.notes, note));
        if !notes.contains(&note) {
            notes.push(note);
        }
    }
    let left_out = left_out(manifest);
    let holes = holes(manifest);
    ui::facts_lines([
        ("Cómo se leyó", lines(&notes)),
        (
            "De cuándo es",
            html! {
                (words::stop(&words::plain(&source.content_period))) " Traza leyó la fuente el "
                (time::moment(manifest.acquisition.retrieved_to))
                ". Esa lectura no cambia la fecha de los datos."
            },
        ),
        (
            "De dónde sale",
            html! {
                a href=(source.landing_page) target="_blank" rel="noopener noreferrer" {
                    (words::plain(&source.title))
                }
                ", " (words::stop(&words::plain(&source.publisher))) " "
                @match &source.terms_url {
                    Some(terms) => a href=(terms) target="_blank" rel="noopener noreferrer" { "Condiciones de uso" },
                    None => "La fuente no dice bajo qué condiciones se puede reutilizar.",
                }
            },
        ),
        (
            "Qué quedó por fuera",
            html! {
                @if left_out.is_empty() {
                    "Se conservaron todos los registros de la fuente, "
                    (fmt::int(quality.source_rows as i64)) "."
                } @else {
                    "Se conservaron " (fmt::int(quality.retained as i64)) " de "
                    (fmt::count(quality.source_rows as i64, "registro", "registros")) ". "
                    (if quality.left_out() == 1 { "Quedó" } else { "Quedaron" }) " por fuera "
                    (left_out.join(", ")) "."
                }
                @if quality.repaired_geometry > 0 {
                    " En " (fmt::count(quality.repaired_geometry as i64, "contorno", "contornos"))
                    " se corrigieron líneas que se cruzaban."
                }
                @if !holes.is_empty() { (lines(&holes)) }
            },
        ),
        ("Edición", html! { code { (manifest.revision_id) } }),
    ])
}

/// The source of a layer for the margin of the sheet.
pub fn origin(manifest: &Manifest) -> Origin {
    let source = &manifest.source;
    Origin::new(format!("{}, {}", words::plain(&source.title), words::plain(&source.publisher)))
        .href(&source.landing_page)
        .at(manifest.acquisition.retrieved_to)
        .note(words::plain(&source.content_period))
}

/// What the drawing itself uses besides the layers.
pub fn drawing() -> [Origin; 2] {
    [
        Origin::new("Contorno de los departamentos, IGAC, por geoBoundaries")
            .href("https://www.geoboundaries.org")
            .note("Licencia CC BY 4.0"),
        Origin::new("Programa que dibuja el mapa, MapLibre GL JS")
            .href(assets::url("maplibre-license.txt"))
            .note("Licencia BSD de tres cláusulas"),
    ]
}

//! How the figures of an edition were obtained and where they come from.

use std::collections::{BTreeMap, BTreeSet};

use traza_kit::{fmt, time};
use traza_web::{
    Html, assets, html,
    ui::{self, Origin},
};

use super::words;
use crate::manifest::Manifest;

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

/// How many values of each column are missing or break the rules of the column.
fn gaps(manifest: &Manifest) -> Vec<String> {
    let quality = &manifest.quality;
    let names: BTreeSet<&String> =
        quality.values_missing.keys().chain(quality.values_out_of_range.keys()).collect();
    let line = |name: &String| {
        let field = manifest.fields.iter().find(|field| field.name == *name);
        let label = field.map_or(name.as_str(), |field| field.label.as_str());
        let part = |counts: &BTreeMap<String, u64>, why: &str| {
            let count = counts.get(name).copied().filter(|count| *count > 0)?;
            Some(format!("{} {why}", fmt::int(count as i64)))
        };
        let missing = part(&quality.values_missing, "sin publicar");
        let refused = part(&quality.values_out_of_range, "fuera de rango");
        let parts: Vec<String> = missing.into_iter().chain(refused).collect();
        (!parts.is_empty()).then(|| format!("{label}, {}", parts.join(" y ")))
    };
    names.into_iter().filter_map(line).collect()
}

fn lines(texts: &[String]) -> Html {
    html! { ul { @for text in texts { li { (text) } } } }
}

/// Method, period, source, what was left out and the exact edition.
pub fn facts(manifest: &Manifest, method: Option<&str>) -> Html {
    let source = &manifest.source;
    let quality = &manifest.quality;
    let mut notes: Vec<String> = method.map(str::to_owned).into_iter().collect();
    for note in &manifest.method_notes {
        if !notes.contains(note) {
            notes.push(note.clone());
        }
    }
    let left_out = left_out(manifest);
    let gaps = gaps(manifest);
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
                "Se conservaron " (fmt::int(quality.retained as i64)) " de "
                (fmt::count(quality.source_rows as i64, "registro", "registros")) "."
                @if !left_out.is_empty() { " Quedaron por fuera " (left_out.join(", ")) "." }
                @if quality.repaired_geometry > 0 {
                    " En " (fmt::count(quality.repaired_geometry as i64, "contorno", "contornos"))
                    " se corrigieron líneas que se cruzaban."
                }
                @if !gaps.is_empty() { (lines(&gaps)) }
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

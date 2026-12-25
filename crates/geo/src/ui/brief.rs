//! A reading that a case keeps, drawn only from what was kept. It says the same years later,
//! even if the layer is gone.

use traza_cases::{Hook, work::Evidence};
use traza_kit::{Result, fmt, time};
use traza_web::{
    Html, html,
    ui::{self, Tone},
};

use super::{
    figures, sentences, sources,
    view::{Asked, View},
    words,
};
use crate::{
    briefs::{self, Chosen, LIMITS, Opened, Preview, Snapshot},
    ground::Place,
    layers::{self, Note},
};

/// What this slice adds to a case.
pub struct Hooks;

impl Hook for Hooks {
    fn show(&self, item: &Evidence) -> Option<Html> {
        (item.source_identity.as_str() == briefs::SOURCE).then(|| {
            draw(item).unwrap_or_else(|_| {
                ui::note(
                    Tone::Bad,
                    "Esta lectura no pasó la verificación",
                    "Su contenido no coincide con la huella que se guardó con ella. No la uses para \
                     decidir y haz la lectura de nuevo en el mapa.",
                )
            })
        })
    }
}

fn draw(item: &Evidence) -> Result<Html> {
    let brief = Preview::open(&item.payload)?;
    let places: Vec<(&Snapshot, Opened)> = brief
        .snapshots
        .iter()
        .map(|snapshot| Ok((snapshot, snapshot.open()?)))
        .collect::<Result<_>>()?;
    let limits = ui::more(
        "Qué no se puede concluir de esta lectura",
        html! { ul { @for limit in &brief.limitations { li { (Note::plainly(&LIMITS, limit)) } } } },
    );
    Ok(html! {
        div.stack {
            @if places.iter().any(|(_, opened)| opened.manifest.is_sample()) {
                (ui::note(Tone::Warn, "Son datos de muestra", "Están inventados para probar el mapa. No los uses para decidir."))
            }
            p { (brief.request.question) }
            @match &places[..] {
                [first, second] => {
                    (place(first, Some("A")))
                    (place(second, Some("B")))
                    (both(&brief, &first.1, second))
                    div {
                        (all("Todas las cifras de A", &first.1))
                        (all("Todas las cifras de B", &second.1))
                        // Two places are only compared inside one edition, read in one way.
                        (ui::more("Cómo se leyeron y de dónde salen", behind(&second.1)))
                        (limits)
                    }
                }
                [only, ..] => {
                    (place(only, None))
                    div {
                        (all("Todas las cifras", &only.1))
                        (ui::more("Cómo se leyó y de dónde sale", behind(&only.1)))
                        (limits)
                    }
                }
                [] => {}
            }
        }
    })
}

/// The name of one place of a comparison, with its letter unless it already begins with it.
pub fn lettered(letter: &str, label: &str) -> String {
    let name = format!("Lugar {letter}, ");
    if label.starts_with(&name) { label.to_owned() } else { format!("{name}{label}") }
}

/// What changes between the two places of a comparison.
fn both(brief: &Preview, before: &Opened, (second, after): &(&Snapshot, Opened)) -> Html {
    let layer = layers::find(&after.manifest.layer_id);
    let circles = before.selection.circle.zip(after.selection.circle);
    html! {
        section {
            h3 { "Qué cambia de A a B" }
            @if let Some(layer) = layer {
                p.big { (sentences::contrast(layer, &before.selection, &after.selection)) }
            }
            @if let Some((from, to)) = circles {
                p { (words::apart(from.center(), to.center())) }
            }
            @if before.selection.count + after.selection.count > 0 {
                (figures::comparison(layer, &brief.comparison, false))
            }
            @if let Some((layer, (from, _))) = layer.zip(circles) {
                p {
                    a href=(again(&second.selector, layer, Some(from.center()))) {
                        "Comparar estos lugares otra vez en el mapa"
                    }
                }
            }
        }
    }
}

/// One place in a sentence, with where it is and how to look at it again.
fn place((snapshot, opened): &(&Snapshot, Opened), letter: Option<&str>) -> Html {
    let chosen = &snapshot.selector;
    let (manifest, found) = (&opened.manifest, &opened.selection);
    let layer = layers::find(&manifest.layer_id);
    let name = layer.map_or_else(|| words::plain(&manifest.title), |layer| layer.name.clone());
    html! {
        section {
            h3 {
                @match letter {
                    Some(letter) => (lettered(letter, &chosen.label)),
                    None => (chosen.label),
                }
            }
            p {
                (name) ", " (words::stop(&manifest.city.name)) " "
                @match found.circle {
                    Some(circle) => {
                        "Círculo de " (words::distance(circle.radius_m)) " alrededor de "
                        (words::coordinates(circle.center())) "."
                    }
                    None => "Toda la capa de la ciudad.",
                }
            }
            @match layer {
                Some(layer) => p.big { (sentences::finding(layer, found)) },
                None => p { (fmt::count(found.count as i64, "registro", "registros")) " en esta lectura." },
            }
            @if letter.is_none() {
                @if found.count > 0 { (figures::totals(layer, found)) }
                @if let Some(layer) = layer {
                    p { a href=(again(chosen, layer, None)) { "Leer este lugar otra vez en el mapa" } }
                }
            }
        }
    }
}

/// The same place on the map of today, which may already say something else. `from` is the first
/// place of a comparison.
fn again(chosen: &Chosen, layer: &'static layers::Layer, from: Option<Place>) -> String {
    let opening = View::read(&Asked::read(None), layer);
    let filters = chosen
        .filters
        .iter()
        .map(|(name, values)| (name.clone(), values.iter().map(ToString::to_string).collect()));
    let filters = filters.collect();
    let view = match chosen.circle.map(|spot| spot.circle()) {
        Some(circle) => View {
            whole: false,
            place: circle.center(),
            radius_m: circle.radius_m as u32,
            filters,
            from,
            ..opening
        },
        None => View { whole: true, filters, ..opening },
    };
    view.address()
}

/// Every figure of a place, folded. Where nothing was found there are none.
fn all(title: &str, opened: &Opened) -> Html {
    let found = &opened.selection;
    let figures = html! {
        div.stack {
            div.cols {
                @for distribution in figures::read(found) { (figures::listing(&distribution)) }
            }
            (figures::statistics(found, true))
        }
    };
    if found.count > 0 {
        ui::more(title, figures)
    } else {
        html! {}
    }
}

/// Method, source and the exact editions behind one place.
fn behind(opened: &Opened) -> Html {
    let (manifest, method) = (&opened.manifest, opened.selection.method.as_str());
    html! {
        div.stack.tight {
            (sources::facts(manifest, Some(method)))
            @if !opened.related.is_empty() {
                p { "También se usaron estas capas." }
                ul {
                    @for related in &opened.related {
                        li {
                            (words::plain(&related.title)) ", leída el "
                            (time::moment(related.acquisition.retrieved_to)) ". Edición "
                            code { (related.revision_id) }
                        }
                    }
                }
            }
        }
    }
}

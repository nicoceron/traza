//! The controls that say which place to read. They stay outside the part of the page that
//! changes with every answer, so whoever is typing or moving the radius never loses the focus.

use traza_web::{
    Html, html,
    ui::{self, Choice},
};
use url::form_urlencoded;

use super::{
    reading::swap,
    scene::Scene,
    view::{STEP, Tab, View, pair, radii},
    words,
};
use crate::{
    layers::{Ask, Filter},
    names,
};

/// Longest range that is offered as a closed list.
const LISTED: i64 = 30;

/// Every parameter of a view as hidden fields.
pub fn hidden(view: &View) -> Html {
    let query = view.query();
    html! {
        @for (name, value) in form_urlencoded::parse(query.as_bytes()) {
            (ui::hidden(&name, value))
        }
    }
}

/// Goes to a place by its name or its coordinates.
pub fn search(scene: &Scene) -> Html {
    let view = &scene.view;
    let map = view.tab == Tab::Map;
    let [lon, lat] = view.layer.city.center;
    let example = format!("{lat}, {lon}");
    let field = ui::search("buscar", "Ir a un lugar").value(&view.search).max(80);
    let field = if names::any(view.layer.city) {
        field.placeholder("Una zona, un sitio o unas coordenadas")
    } else {
        field.placeholder(format!("Coordenadas, como {example}"))
    };
    html! {
        div.geo-find {
            form method="get" action="/geo" role="search" aria-label="Lugares de la ciudad"
                data-swap=[map.then_some("#lugares")] data-live[map] data-keep-address[map] {
                (hidden(view))
                (field)
                @if map { noscript { button.btn type="submit" { "Buscar" } } }
                @else { button.btn type="submit" { "Buscar" } }
            }
            div #lugares { @if !view.search.is_empty() { (matches(scene, &example)) } }
        }
    }
}

fn matches(scene: &Scene, example: &str) -> Html {
    html! {
        @if scene.matches.is_empty() && pair(&scene.view.search).is_some() {
            p data-say {
                "Esas coordenadas no están en Colombia. Escribe primero la latitud y después la "
                "longitud, como " (example) "."
            }
        } @else if scene.matches.is_empty() {
            p data-say {
                "No hay una zona ni un sitio de " (scene.view.layer.city.name) " que se llame «"
                (scene.view.search) "». También puedes pegar unas coordenadas, como " (example) "."
            }
        } @else {
            p.sr data-say {
                @if let [_] = scene.matches[..] { "Aparece un lugar" }
                @else { "Aparecen " (scene.matches.len()) " lugares" }
                " para «" (scene.view.search) "»."
            }
            ul aria-label={ "Lugares para «" (scene.view.search) "»" } {
                @for found in &scene.matches {
                    li {
                        a href=(scene.view.at(found.place).address()) data-swap=[swap(scene)] {
                            (found.name)
                        }
                        span.muted { (found.detail) }
                    }
                }
            }
        }
    }
}

/// What to read: a circle or the whole layer, how wide, and which part of the layer.
pub fn controls(scene: &Scene) -> Html {
    let view = &scene.view;
    let map = view.tab == Tab::Map;
    let from = view.from.map(|[lon, lat]| format!("{lon},{lat}")).unwrap_or_default();
    let scope = ui::radios(
        "alcance",
        "Qué quieres leer",
        &[Choice::new("circulo", "Un círculo"), Choice::new("capa", "Toda la capa")],
        if view.whole { "capa" } else { "circulo" },
    );
    html! {
        form #controles method="get" action="/geo" data-swap=[map.then_some("#lectura")] data-live[map] {
            @if !map { (ui::hidden("tab", view.tab)) }
            (ui::hidden("layer", &view.layer.id))
            (ui::hidden("a", from))
            (scope)
            @if map { p.hint.geo-whole { "Presiona un punto del mapa para leer solo un círculo." } }
            div.geo-circle {
                @if map { (slider(view)) } @else { (numbers(view)) }
            }
            (filters(view))
            @if map { noscript { (ui::submit("Actualizar la lectura")) } } @else { (ui::submit("Actualizar la lectura")) }
        }
    }
}

fn slider(view: &View) -> Html {
    let (least, most) = radii(view.layer);
    let [lon, lat] = view.place;
    html! {
        (ui::hidden("lon", lon))
        (ui::hidden("lat", lat))
        div.field {
            label for="radio" { "Radio del círculo" }
            input #radio type="range" name="radius_m" min=(least) max=(most) step=(STEP)
                value=(view.radius_m) aria-describedby="radio-ayuda";
            output for="radio" { (words::distance(f64::from(view.radius_m))) }
            span.hint #radio-ayuda { "Presiona un punto del mapa para leer otro lugar." }
        }
    }
}

fn numbers(view: &View) -> Html {
    let (least, most) = radii(view.layer);
    let [lon, lat] = view.place;
    let around = f64::from(view.radius_m);
    let moves = [
        ("Al norte", 0.0, around),
        ("Al sur", 0.0, -around),
        ("Al oriente", around, 0.0),
        ("Al occidente", -around, 0.0),
    ];
    html! {
        (ui::number("lat", "Latitud").value(lat).between(Some(-5), Some(14)))
        (ui::number("lon", "Longitud").value(lon).between(Some(-82), Some(-66)))
        (ui::number("radius_m", "Radio en metros").value(view.radius_m).between(Some(least), Some(most)))
        @if !view.whole {
            nav.row aria-label={ "Mover el círculo " (words::distance(around)) } {
                span.muted { "Mover " (words::distance(around)) }
                @for (name, east, north) in moves {
                    a.btn.small href=(view.moved(east, north).address()) { (name) }
                }
            }
        }
    }
}

fn filters(view: &View) -> Html {
    let filters = view.layer.filters();
    html! {
        @if !filters.is_empty() {
            details.more open[view.unfiltered().is_some()] {
                summary { "Leer solo una parte" }
                div.stack.tight { @for filter in &filters { (question(view, filter)) } }
            }
        }
    }
}

fn question(view: &View, filter: &Filter) -> Html {
    match filter.ask {
        Ask::Set(options) => {
            let marked = view.filters.get(filter.name).map(Vec::as_slice).unwrap_or_default();
            let marked: Vec<&str> = marked.iter().map(String::as_str).collect();
            let choices = ui::choices(options.iter().copied());
            html! {
                (ui::multi(filter.name, filter.label, &choices, &marked))
                p.muted { "Si no marcas nada, se leen todos." }
            }
        }
        Ask::Range(least, most) => {
            let (low, high) = view.span(filter, (least, most));
            let end = |name: &str, label: &str, value: i64| {
                let name = format!("{}_{name}", filter.name);
                if most - least > LISTED {
                    let number = ui::number(&name, label).value(value);
                    return html! { (number.between(Some(least), Some(most))) };
                }
                let minute = if label == "Desde" { "00" } else { "59" };
                let option = |value: i64| match filter.name {
                    "hour" => (value.to_string(), format!("{value}:{minute}")),
                    _ => (value.to_string(), value.to_string()),
                };
                let choices = ui::choices((least..=most).map(option));
                html! { (ui::select(&name, label, choices).value(value)) }
            };
            html! {
                fieldset {
                    legend { (filter.label) }
                    div.geo-ends { (end("from", "Desde", low)) (end("to", "Hasta", high)) }
                }
            }
        }
    }
}

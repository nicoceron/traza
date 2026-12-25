//! Where the section starts: a place to look up, a question to begin with and the departments
//! on a map. No department is chosen for anyone.

use http::HeaderMap;
use serde::Deserialize;
use traza_kit::{Str, unchecked};
use traza_source::capability;
use traza_web::{
    Caller, Html, Out, Page, Query, Response, Routes,
    axum::response::IntoResponse as _,
    html, redirect,
    ui::{self, Choice, Column, Item, Section, cell, chart::RAMP},
};

use super::{
    chosen, closed, map, origins,
    pick::{Picker, recent},
};
use crate::{
    address,
    brief::published::Family,
    measures::{INDICATORS, Indicator, Reading, brief, brief_unit, dated},
    places::Place,
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/markets", start)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    #[serde(default)]
    q: Str<0, 120>,
    indicador: Option<String>,
    // Names that saved links of the old application use.
    department: Option<String>,
    municipality: Option<String>,
    consumer_family: Option<Family>,
}
unchecked!(Wanted);

async fn start(caller: Caller, headers: HeaderMap, Query(q): Query<Wanted>) -> Out<Response> {
    caller.require("geography:read")?;
    if let Some(family) = q.consumer_family {
        return Ok(redirect(address("/markets/consumo", &[("familia", family.as_str())])));
    }
    if let Some(code) = q.municipality.or(q.department) {
        return Ok(redirect(chosen(&code)?.href()));
    }
    let indicator = q.indicador.as_deref().and_then(Indicator::get);
    let indicator = indicator.or(Indicator::get(Indicator::FIRST)).unwrap_or(&INDICATORS[0]);
    let picker = Picker {
        action: "/markets",
        label: "Departamento o municipio",
        typed: &q.q,
        chosen: &[],
        recent: recent(&headers),
        fits: &|_| true,
        link: &Place::href,
    };
    let page = Page::new("Territorio", Section::Territory)
        .lead("Busca un lugar para ver quién vive ahí y de qué vive, o empieza por una pregunta.")
        .origins(origins(&[indicator.table]))
        .origin(ui::Origin::new(map::CREDIT))
        .body(html! {
            div.cols style="--col:25rem" {
                div.stack {
                    (picker.draw())
                    section {
                        h2 { "O empieza por una pregunta" }
                        (ui::items(questions(&caller)))
                    }
                }
                @match closed(&caller, capability::PROFILES) {
                    Some(why) => (why),
                    None => (departments(indicator)),
                }
            }
        });
    Ok(page.into_response())
}

fn questions(caller: &Caller) -> Vec<Item> {
    let ask = |href: &str, title: &str, body: &str| Item::new(href, title).body(body);
    let mut questions = vec![
        ask(
            "/markets/dinero",
            "¿En qué gasta un municipio su dinero?",
            "Lo que comprometió y pagó cada alcaldía y cada gobernación, con sus contratos.",
        ),
        ask(
            "/markets/comparar",
            "¿En qué se diferencian estos lugares?",
            "Pon de dos a cuatro departamentos o municipios lado a lado.",
        ),
        ask(
            "/markets/consumo",
            "¿Qué hacen y en qué gastan las personas?",
            "Cifras publicadas de las encuestas del DANE, con su margen de error.",
        ),
        ask(
            "/markets/sectores",
            "¿Qué tan grande es un sector en un departamento?",
            "Compras del Estado, cultivos y prestadores turísticos, año por año.",
        ),
        ask(
            "/markets/respuestas",
            "¿Los datos públicos alcanzan para mi pregunta?",
            "Qué se puede saber de un mercado y qué tendrás que averiguar por tu cuenta.",
        ),
        ask(
            "/markets/encuestas",
            "¿Qué ha preguntado el DANE sobre mi tema?",
            "Busca entre sus encuestas y mira cuáles ya tienen cifras listas para usar.",
        ),
    ];
    if caller.can("case:read") {
        questions.push(ask(
            "/scenarios",
            "¿Y si mis supuestos no se cumplen?",
            "Calcula un escenario y mira cuánto cambia el resultado con cada supuesto.",
        ));
    }
    questions
}

/// The map coloured by one figure, with every department in a table.
fn departments(indicator: &Indicator) -> Html {
    let ranking = indicator.ranking();
    let figures: Vec<f64> =
        ranking.iter().filter_map(|(_, reading)| reading.as_ref().map(Reading::amount)).collect();
    let bounds = map::bounds(&figures);
    let areas: Vec<map::Area> = ranking
        .iter()
        .map(|(place, reading)| map::Area {
            code: place.code,
            href: Some(place.href()),
            tip: match reading {
                Some(reading) => format!("{}|{}", reading.text(), place.name),
                None => format!("Sin dato|{}", place.name),
            },
            fill: reading.as_ref().map_or(map::Fill::Unknown, |reading| {
                map::Fill::Step(map::shade(&bounds, reading.amount()))
            }),
        })
        .collect();
    let when = dated(indicator.table, &indicator.period());
    let choices = INDICATORS.iter().map(|other| Choice::new(other.key, other.name)).collect();
    let rows = ranking.iter().enumerate().map(|(index, (place, reading))| {
        vec![
            cell(html! { @if reading.is_some() { (index + 1) } }),
            cell(html! { a href=(place.href()) { (place.name) } }),
            ui::num(reading.as_ref().map(Reading::text)),
        ]
    });
    let columns = [
        Column::fit("Puesto"),
        Column::new("Departamento"),
        Column::num(format!("{}, {when}", indicator.name)),
    ];
    let unit = indicator.unit();
    html! {
        div id="departamentos" .stack.tight {
            (ui::swap_form("/markets", "#departamentos", html! {
                div.row.end {
                    (ui::select("indicador", "Colorear el mapa por", choices).value(indicator.key))
                    noscript { button.btn type="submit" { "Ver" } }
                }
            }))
            figure.chart aria-label={ (indicator.name) " por departamento" } {
                figcaption {
                    b { (indicator.name) ", " (when) }
                    span { (indicator.meaning) }
                }
                div style="max-width:32rem" { (map::shaded(&areas)) }
                div.stack.tight aria-hidden="true" {
                    div.scale {
                        @for bound in &bounds {
                            span style=(format!("--c:{}", RAMP[map::shade(&bounds, *bound)])) { (brief(unit, *bound)) }
                        }
                    }
                    span.muted {
                        (brief_unit(unit)) ". Cada color empieza en la cifra que lleva debajo."
                        @if figures.len() < ranking.len() { " Los departamentos con rayas no tienen dato." }
                    }
                }
                details {
                    summary { "Ver los datos" }
                    (ui::table(columns).label(format!("{} por departamento", indicator.name)).rows(rows))
                }
            }
        }
    }
}

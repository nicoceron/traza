//! Scenarios: how much, how many or at what cost, with numbers that say where they come from.

mod compare;
mod form;
mod kept;
mod result;
mod typed;
pub mod words;

use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Error, Result, Str, time::date, unchecked};
use traza_web::{
    Caller, Fault, Form, Html, Out, Page, Query, Response, Routes, html,
    ui::{self, Item, Section},
};

use self::{
    kept::{Found, InCase, Selection},
    result::{Before, Correcting, Saving, carried},
    typed::Typed,
};
use crate::{
    address, places,
    scenario::{Template, evaluate},
};

pub fn routes() -> Routes {
    Routes::new()
        .page("/scenarios", open)
        .page("/scenarios/nuevo", new)
        .page("/scenarios/editar", edit)
        .page("/scenarios/comparar", compare)
        .page("/scenarios/abrir", from_case)
        .form("/scenarios/calcular", calculate)
        .form("/scenarios/datos", again)
        .form("/scenarios/probar", another)
        .form("/scenarios/guardar", save)
        .form("/scenarios/cambiar", correct)
}

/// A page below the start of the section.
fn page(title: impl Into<String>) -> Page {
    Page::new(title, Section::Scenarios).crumb("/scenarios", "Escenarios")
}

const TEMPLATES: [(Template, &str); 3] = [
    (Template::Paint, "Para comprar justo lo que pide una obra o para cotizarla."),
    (Template::Laundry, "Para saber qué capacidad de lavado necesita un hotel en una temporada."),
    (
        Template::DeliveredCost,
        "Para saber si un precio de venta alcanza, con flete, manejo e impuestos.",
    ),
];

/// The start of the section, or the kept scenario an address names.
async fn open(caller: Caller, asked: Result<Query<Selection>, Fault>) -> Out<Page> {
    caller.require("case:read")?;
    let Ok(Query(asked)) = asked else { return Err(kept::invalid().into()) };
    if !asked.is_empty() {
        return Ok(asked.show(&caller)?);
    }
    let cases = caller.get::<Cases>();
    let saved = caller.read(|tx| kept::latest(tx, cases))?;
    Ok(Page::new("Escenarios", Section::Scenarios)
        .lead("Calcula con los datos que tienes y mira cuánto cambia el resultado si uno de ellos no es el que crees.")
        .body(html! {
            div.stack {
                section {
                    h2 { "Qué quieres calcular" }
                    (ui::items(TEMPLATES.iter().map(|(template, why)| {
                        let href = address("/scenarios/nuevo", &[("calculo", template.as_str())]);
                        Item::new(href, template.label()).body(*why).meta(template.formula())
                    })))
                }
                section {
                    div.row.between {
                        h2 { "Guardados en casos" }
                        @if saved.len() > 1 { (ui::small_btn("/scenarios/comparar", "Comparar dos")) }
                    }
                    (list(&saved))
                }
            }
        }))
}

fn list(saved: &[Found]) -> Html {
    if saved.is_empty() {
        return html! {
            p { "Todavía no hay ninguno. Cuando guardes un resultado en un caso, aparecerá aquí para corregirlo o compararlo." }
        };
    }
    ui::items(saved.iter().map(|one| {
        let scenario = &one.result.request;
        Item::new(&one.href, &*scenario.title)
            .body(html! {
                strong { (words::result(scenario, &one.result.result)) } ", " (scenario.scope.geography)
            })
            .meta(html! { "Caso " (one.case) })
            .meta(html! { "Guardado el " (date(one.at.local_date())) })
    }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    #[serde(default)]
    calculo: String,
    lugar: Option<Str<1, 40>>,
}
unchecked!(Wanted);

async fn new(caller: Caller, Query(q): Query<Wanted>) -> Out<Page> {
    caller.require("case:read")?;
    let template = Template::parse(&q.calculo).ok_or_else(|| {
        Error::missing("SCENARIO_KIND_UNKNOWN", "Ese cálculo no existe. Elige uno de la lista.")
    })?;
    let place = q.lugar.as_deref().and_then(places::get);
    Ok(form::sheet(&Typed::blank(template, place), None, None)?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Editing {
    base: Str<3, 400>,
}
unchecked!(Editing);

async fn edit(caller: Caller, Query(q): Query<Editing>) -> Out<Page> {
    Ok(kept::edit(&caller, &q.base)?)
}

async fn compare(caller: Caller, Query(pair): Query<compare::Pair>) -> Out<Page> {
    caller.require("case:read")?;
    Ok(pair.show(&caller)?)
}

async fn from_case(caller: Caller, Query(asked): Query<InCase>) -> Out<Response> {
    caller.require("case:read")?;
    Ok(asked.open(&caller)?)
}

/// Calculates what the form says, or gives the form back with one cost more or less.
async fn calculate(caller: Caller, Form(_, mut typed): Form<Typed>) -> Out<Page> {
    caller.require("case:read")?;
    let base = Some(typed.get("base").to_owned()).filter(|base| !base.is_empty());
    let order = typed.get("cambio").to_owned();
    if !order.is_empty() {
        let changed = typed.change(&order)?;
        return Ok(form::sheet(&typed, base.as_deref(), Some(&changed))?);
    }
    let scenario = typed.read()?;
    let result = evaluate(&scenario).map_err(|problem| typed::located(problem, &scenario))?;
    Ok(match base {
        Some(base) => kept::corrected(&caller, &base, &scenario)?,
        None => result::page(&caller, &result, &Before::Nothing)?,
    })
}

/// A scenario of a page, to write its numbers again.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Carried {
    escenario: Str<2, 900_000>,
    base: Option<Str<3, 400>>,
}
unchecked!(Carried);

async fn again(caller: Caller, Form(_, form): Form<Carried>) -> Out<Page> {
    caller.require("case:read")?;
    let typed = Typed::fill(&carried(&form.escenario)?);
    Ok(form::sheet(&typed, form.base.as_deref(), None)?)
}

async fn another(caller: Caller, Form(_, typed): Form<Typed>) -> Out<Page> {
    caller.require("case:read")?;
    let now = carried(typed.get("escenario"))?;
    let scenario = result::tried(&typed, &now)?;
    let result = evaluate(&scenario).map_err(|problem| typed::located(problem, &scenario))?;
    if !typed.get("base").is_empty() {
        return Ok(kept::corrected(&caller, typed.get("base"), &scenario)?);
    }
    let first = match typed.get("antes") {
        "" => now,
        first => carried(first)?,
    };
    Ok(result::page(&caller, &result, &Before::Unsaved(&first))?)
}

async fn save(caller: Caller, Form(key, form): Form<Saving>) -> Out<Response> {
    Ok(form.save(&caller, &key)?)
}

async fn correct(caller: Caller, Form(key, form): Form<Correcting>) -> Out<Response> {
    Ok(form.save(&caller, &key)?)
}

//! One record: what the source says, what it leaves out, where to find it again and the cases
//! that already have it.

use traza_cases::ui::href as case_href;
use traza_kit::{
    nit,
    text::{capital, excerpt},
    time,
};
use traza_market::names;
use traza_web::{
    Caller, Html, Out, Page, Path, Routes, html,
    ui::{self, Origin},
};

use super::{HERE, orders, page, record_href, records::title, sentences, sheet::Sheet};
use crate::{
    attach::{self, Kept},
    observe::{Draft, EntityKind, Kind, Observation},
    run::turn,
    words,
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/investigations/{id}/registros/{record}", record)
}

async fn record(caller: Caller, Path((id, record)): Path<(String, String)>) -> Out<Page> {
    let (sheet, item, cases, from) = caller.read(|tx| {
        let run = turn::run_of(tx, &record)?;
        let sheet = Sheet::open(tx, &id, Some(&run))?;
        let item = turn::observation(tx, &run, &record)?;
        let mut cases = attach::of_run(tx, &run)?;
        cases.retain(|kept| kept.observation_id == record);
        let from = item.derived_from.iter().map(|id| turn::observation(tx, &run, id));
        let from = from.collect::<traza_kit::Result<Vec<_>>>()?;
        Ok((sheet, item, cases, from))
    })?;
    let question = excerpt(&sheet.saved.plan.plan.input.question, 60);
    let step = sheet.told.as_ref().and_then(|told| told.plan.plan.step(&item.step_id));
    let (source, address) = words::source(&item.locator.source_id);
    let mut origin = Origin::new(&source).at(item.locator.retrieved_at);
    if let Some(address) = address {
        origin = origin.href(address);
    }
    let keep = orders::keep(&caller, &sheet, Some(&item.observation_id))?;
    let mut page = page(excerpt(&title(&item), 140))
        .crumb(HERE, "Investigaciones")
        .crumb(sheet.href(""), question)
        .crumb(sheet.records_href(&item.step_id), step.map_or("Registros", |step| &step.title))
        .origin(origin);
    if item.kind == Kind::Purchase {
        page = page.lead(item.label.as_str());
    }
    Ok(page.actions(ways(&item)).body(html! {
        div.split {
            div.stack {
                (facts(&item))
                @if !from.is_empty() {
                    section {
                        h2 { "De dónde sale la comparación" }
                        ul {
                            @for one in &from {
                                li { a href=(record_href(&id, &one.observation_id)) { (one.label) } @if let Some(place) = &one.geography { " en " (place.name) } }
                            }
                        }
                    }
                }
                (ui::more("Cómo se leyó", reading(&item, &source)))
            }
            aside.stack { (kept(&cases)) @if let Some(form) = keep { (form) } }
        }
    }))
}

/// Where the record leads: its page at the source and what Traza knows about whom it names.
fn ways(item: &Observation) -> Html {
    let number = item.entity.as_ref().and_then(|who| nit::parse(who.identifier.as_deref()?));
    let number = number.map(|nit| nit.base);
    let known = item.entity.as_ref().zip(number).and_then(|(who, base)| match who.kind {
        EntityKind::Company => Some((format!("/suppliers/{base}"), "Ver la empresa")),
        EntityKind::Buyer => Some((format!("/customers/nit-{base}"), "Ver quién compra")),
        EntityKind::Listed => None,
    });
    html! {
        @if let Some((href, text)) = &known { (ui::btn(href, text)) }
        @if let Some(url) = &item.locator.source_url {
            a.btn href=(url) target="_blank" rel="noopener noreferrer" { "Abrir en la fuente" }
        }
    }
}

/// What a record says and what it does not, on its page and inside a case.
pub fn facts(item: &Draft) -> Html {
    html! { (told(item)) (sentences(&item.limitations)) }
}

/// What the source says of a record, and the names of what it does not say.
pub fn told(item: &Draft) -> Html {
    let (mut told, mut missing) = (Vec::new(), Vec::new());
    if let Some(who) = &item.entity {
        let name = names::title(&who.label);
        if who.kind != EntityKind::Listed && name != names::title(&item.label) {
            told.push((who.kind.label(), name));
        }
        if let (Some(scheme), Some(number)) = (&who.identifier_scheme, &who.identifier) {
            let name = if scheme == "NIT" { "NIT" } else { "Registro en la lista" };
            told.push((name, number.clone()));
        }
    }
    for fact in item.facts.iter().filter(|fact| !words::technical(&fact.field)) {
        let repeated = fact.field == "buyer_name";
        match words::value(fact) {
            Some(value) if !repeated => told.push((fact.label.as_str(), value)),
            Some(_) => {}
            None => missing.push(fact.label.to_lowercase()),
        }
    }
    if let Some(place) = &item.geography {
        told.push(("Departamento", place.name.clone()));
    }
    if !missing.is_empty() {
        told.push(("Lo que la fuente no dice", capital(&missing.join(", "))));
    }
    ui::facts_lines(told.iter().map(|(name, value)| (*name, html! { (value) })))
}

/// Enough to find the same record again and to prove that it did not change.
fn reading(item: &Observation, source: &str) -> Html {
    let locator = &item.locator;
    let code = |value: &Option<String>| value.clone().map(|value| html! { code { (value) } });
    let rows = [
        ("Fuente", Some(html! { (source) })),
        ("Versión de la fuente", Some(html! { (locator.source_revision) })),
        ("Leído", Some(html! { (time::moment(locator.retrieved_at)) })),
        ("Registro", Some(html! { code { (locator.record) } })),
        ("Cómo se obtuvo", Some(html! { (item.processing.label()) })),
        ("Huella de la consulta", code(&locator.query_sha256)),
        ("Huella de lo que se leyó", code(&locator.content_sha256)),
        ("Huella de este registro", Some(html! { code { (item.sha256) } })),
    ];
    let told = rows.into_iter().filter_map(|(name, value)| Some((name.to_owned(), value?)));
    let technical = item.facts.iter().filter(|fact| words::technical(&fact.field));
    let technical =
        technical.filter_map(|fact| Some((fact.label.clone(), html! { (words::value(fact)?) })));
    ui::facts_lines(told.chain(technical).collect::<Vec<_>>())
}

/// The cases that have the record.
fn kept(cases: &[Kept]) -> Html {
    html! {
        @if !cases.is_empty() {
            section {
                h2 { "Ya está en" }
                ul role="list" {
                    @for kept in cases {
                        li { a href=(case_href(&kept.case_id, "evidencia")) { "Un caso, desde el " (time::moment(kept.attached_at)) } }
                    }
                }
            }
        }
    }
}

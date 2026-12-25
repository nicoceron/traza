//! Pages about places, the people who live in them and what could be sold there.

mod answerable;
mod compare;
mod consumer;
mod counts;
mod facts;
mod figures;
mod keep;
mod map;
mod nation;
mod pick;
mod place;
mod review;
pub mod saved;
mod saving;
mod scenarios;
mod sectors;
mod start;
mod surveys;

pub use pick::without_repeats;

use std::collections::BTreeSet;

use traza_kit::{
    At, Error, Result,
    time::{self, moment},
};
use traza_source::capability;
use traza_web::{
    Caller, Html, Page, Routes, ToHtml, html,
    ui::{self, Choice, Origin, Section, Tone},
};

use crate::{
    dane,
    places::{self, Level, Place},
};

pub fn routes() -> Routes {
    Routes::new()
        .merge(start::routes())
        .merge(place::routes())
        .merge(nation::routes())
        .merge(compare::routes())
        .merge(saving::routes())
        .merge(keep::routes())
        .merge(consumer::routes())
        .merge(sectors::routes())
        .merge(answerable::routes())
        .merge(surveys::routes())
        .merge(review::routes())
        .merge(scenarios::routes())
}

/// A page below the start of the section.
fn page(title: impl Into<String>) -> Page {
    Page::new(title, Section::Territory).crumb("/markets", "Territorio")
}

/// A department or municipality by the code of an address, as people or old links write it.
fn chosen(code: &str) -> Result<&'static Place> {
    let place = places::get(code).ok_or_else(|| {
        Error::missing(
            "GEOGRAPHY_UNIT_NOT_FOUND",
            "Ese código no es de un departamento ni de un municipio de Colombia.",
        )
    })?;
    Ok(match place.level {
        // Nothing is published for a populated center by itself.
        Level::Center => place.parent().unwrap_or(place),
        _ => place,
    })
}

/// Says why figures of the DANE are not shown, when operators closed the group they belong to.
fn closed(caller: &Caller, group: &str) -> Option<Html> {
    let error = capability::require(&caller.app, group).err()?;
    let now =
        if error.is("CAPABILITY_WITHDRAWN") { "ya no se consultan" } else { "están en pausa" };
    Some(html! {
        div.note.warn { h2 { "Las cifras del DANE " (now) } div { p { (error.message()) } } }
    })
}

/// Whether the figures of surveys can be shown beside those of a place.
fn surveys_open(caller: &Caller) -> bool {
    capability::require(&caller.app, capability::SURVEYS).is_ok()
}

/// A message right below the title of a page, where a heading would skip a level.
fn notice(tone: Tone, first: &str, more: impl ToHtml) -> Html {
    ui::note(tone, "", html! { strong { (first) } " " (more) })
}

/// Choices from the value, the name and the date of each. Equal names also say the date.
fn told_apart(named: impl Iterator<Item = (String, String, At)>) -> Vec<Choice> {
    let named: Vec<_> = named.collect();
    let repeated = |name: &str| named.iter().filter(|(_, other, _)| other == name).count() > 1;
    let choice = |(value, name, at): &(String, String, At)| {
        let when =
            if repeated(name) { format!(", guardado {}", moment(*at)) } else { String::new() };
        Choice::new(value, format!("{name}{when}"))
    };
    named.iter().map(choice).collect()
}

/// What a column of differences means.
fn subtraction(first: &str, second: &str) -> String {
    format!(
        "La diferencia es la cifra de {first} menos la de {second}, calculada antes de redondear."
    )
}

/// The DANE publications behind some tables.
fn origins(tables: &[&str]) -> Vec<Origin> {
    let mut seen = BTreeSet::new();
    let sources = tables.iter().filter_map(|id| dane::table(id)).flat_map(|table| table.sources());
    sources
        .filter(|(key, _)| seen.insert(*key))
        .map(|(_, source)| {
            Origin::new(format!("DANE, {}", source.title))
                .href(&source.url)
                .note(format!("Leída el {}", time::date(source.retrieved_on)))
        })
        .collect()
}

/// `Antioquia, Caldas y Bogotá, D.C.`
fn listed(names: &[String]) -> String {
    match names {
        [] => String::new(),
        [only] => only.clone(),
        [first @ .., last] => format!("{} y {last}", first.join(", ")),
    }
}

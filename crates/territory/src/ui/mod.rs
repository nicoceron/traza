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

use std::collections::BTreeSet;

use traza_kit::{Error, Result, time};
use traza_web::{
    Page, Routes,
    ui::{Origin, Section},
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

//! A sentence as a page shows it. The names that it quotes lead to the records that say them.

use traza_kit::nit;
use traza_market::{contracts::is_company, names};
use traza_web::{Html, html};

use super::{record_href, records::title};
use crate::{
    observe::{Kind, Observation},
    summary::{Piece, pieces},
};

/// What a sentence takes from the results it cites.
enum Quote<'a> {
    Record(&'a Observation),
    /// A name that is no record by itself, as people write it.
    Name(String),
    /// Words that somebody typed.
    Typed(&'a str),
}

impl<'a> Quote<'a> {
    fn of(quoted: &'a str, cited: &[&'a Observation]) -> Self {
        let says = |item: &Observation, field: &str| item.value(field) == Some(quoted);
        let record = |item: &&&Observation| {
            let bought = item.kind == Kind::Purchase && says(item, "description");
            !item.kind.is_reading() && (item.label == quoted || bought)
        };
        if let Some(item) = cited.iter().find(record) {
            return Self::Record(item);
        }
        if let Some(nit) = nit::parse(quoted).filter(|nit| is_company(&nit.base)) {
            return Self::Name(nit::display(&nit.base));
        }
        let buys = |item: &&Observation| {
            item.relation.as_ref().is_some_and(|relation| relation.source_label == quoted)
        };
        if cited.iter().any(buys) {
            return Self::Name(names::title(quoted));
        }
        let place = |item: &&Observation| {
            item.geography.as_ref().is_some_and(|place| place.name == quoted)
                || ["place", "left_name", "right_name"].iter().any(|field| says(item, field))
        };
        if cited.iter().any(place) {
            return Self::Name(quoted.to_owned());
        }
        Self::Typed(quoted)
    }
}

/// The sentence, and whether some part of it leads to a record.
pub fn read(investigation: &str, text: &str, cited: &[&Observation]) -> (Html, bool) {
    let mut leads = false;
    let mut draw = |piece| match piece {
        Piece::Own(text) => html! { (text) },
        Piece::Quoted(quoted) => match Quote::of(quoted, cited) {
            Quote::Record(item) => {
                leads = true;
                html! { a href=(record_href(investigation, &item.observation_id)) { (title(item)) } }
            }
            Quote::Name(name) => html! { (name) },
            Quote::Typed(words) => html! { "«" (words) "»" },
        },
    };
    let drawn: Vec<Html> = pieces(text).into_iter().map(&mut draw).collect();
    (html! { @for piece in drawn { (piece) } }, leads)
}

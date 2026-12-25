//! The roads of a few bodies side by side, for the first page of a public installation.

use std::cmp::Reverse;

use traza_kit::fmt;
use traza_web::{Html, html};

use super::road::{Scale, strip};
use crate::{
    called::written,
    payments::{Board, Entry},
    ui::front,
};

/// Bodies that the first page draws.
const DRAWN: usize = 5;

/// How long the bodies that pay most invoices take, on the same days. `None` when there are not
/// enough to compare.
pub fn roads(board: &Board) -> Option<Html> {
    let mut entries: Vec<&Entry> = board.entries.iter().collect();
    entries.sort_by_key(|entry| Reverse(entry.pace.paid()));
    entries.truncate(DRAWN);
    // The one that pays sooner goes first, as on any road map that starts where you are.
    entries.sort_by_key(|entry| (entry.pace.half(), entry.pace.most()));
    if entries.len() < 2 {
        return None;
    }
    let scale = Scale::for_all(entries.iter().map(|entry| &entry.pace));
    let days = |days: Option<u32>| fmt::count(days.unwrap_or_default(), "día", "días");
    Some(html! {
        ul.roads role="list" {
            @for entry in entries {
                li {
                    a href=(front::href(&entry.key, &entry.name)) { (written(&entry.name)) }
                    p {
                        "La mitad en " strong { (days(entry.pace.half())) } ", tres de cada cuatro en "
                        strong { (days(entry.pace.most())) }
                    }
                    (strip(&entry.pace, scale))
                }
            }
            li.foot aria-hidden="true" { (scale.foot()) }
        }
    })
}

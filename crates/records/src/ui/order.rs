//! Keeps the questions and papers of a form in the order the other company will see them.

use serde::Deserialize;
use traza_db::Key;
use traza_kit::{choice, unchecked};
use traza_web::{Html, html, ui};

choice! {
    pub enum Way {
        Up = "up" => "Subir",
        Down = "down" => "Bajar",
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Move {
    pub version: i64,
    pub to: Way,
}
unchecked!(Move);

impl Move {
    /// Trades places with the neighbour. At either end nothing changes.
    pub fn apply<T>(&self, list: &mut [T], at: usize) {
        let other = match self.to {
            Way::Up => at.checked_sub(1),
            Way::Down => Some(at + 1).filter(|next| *next < list.len()),
        };
        if let Some(other) = other {
            list.swap(at, other);
        }
    }
}

/// The two buttons that move `label`, which is number `at` of `total`.
pub(super) fn buttons(
    action: &str,
    version: i64,
    label: &str,
    (at, total): (usize, usize),
) -> Html {
    if total < 2 {
        return html! {};
    }
    html! {
        form method="post" action=(action) {
            (ui::hidden("_key", Key::random().as_str()))
            (ui::hidden("version", version))
            @for way in Way::ALL {
                @let last = if *way == Way::Up { at == 0 } else { at + 1 == total };
                @if !last {
                    button.btn.small.quiet type="submit" name="to" value=(way.as_str())
                        aria-label={ (way.label()) " «" (label) "»" } { (way.label()) }
                }
            }
        }
    }
}

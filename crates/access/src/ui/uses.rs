//! How much of its plan a workspace has used, for the pages that say it.

use traza_kit::{fmt, text::together};
use traza_web::{Html, html, ui};

use crate::plan::{Measure, Use, amount, thing};

/// Percentage from which what is left deserves a sentence.
const NEAR: f64 = 80.0;

/// Everything that the plan counts. It is empty where nobody measures the use of Traza, and for
/// whoever has no plan.
pub fn plan_uses(uses: &[Use]) -> Html {
    let shown = || uses.iter().filter(|one| one.most.is_some_and(|most| most > 0));
    if !shown().any(|one| one.what == Measure::People) {
        return html! {};
    }
    let (gone, ending): (Vec<&Use>, Vec<&Use>) =
        shown().filter(|one| one.share() >= NEAR).partition(|one| one.left() == Some(0));
    let gone: Vec<_> = gone.iter().map(|one| thing(one.what)).collect();
    let ending: Vec<String> =
        ending.iter().map(|one| amount(one.what, one.left().unwrap_or_default())).collect();
    let rows: Vec<_> = shown().map(|one| (name(one.what), None, one.share(), value(one))).collect();
    html! {
        section.narrow {
            h2 { "Lo que incluye tu plan" }
            @if !gone.is_empty() || !ending.is_empty() {
                p {
                    strong {
                        @if !gone.is_empty() { "Se acabó el cupo de " (together(&gone, "y")) ". " }
                        @if !ending.is_empty() { "Queda cupo para " (together(&ending, "y")) ". " }
                    }
                    a href="/suscripcion" { "Ver los planes" }
                }
            }
            (ui::figure_list(&rows))
        }
    }
}

fn name(what: Measure) -> String {
    if what.monthly() { format!("{} este mes", what.label()) } else { what.label().into() }
}

fn value(one: &Use) -> String {
    let most = one.most.unwrap_or_default();
    match one.what {
        Measure::Files => {
            format!("{} de {}", fmt::bytes(one.used as u64), fmt::bytes(most as u64))
        }
        _ => format!("{} de {}", fmt::int(one.used), fmt::int(most)),
    }
}

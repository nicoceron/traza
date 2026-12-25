//! Survey figures kept in a case, by question and population like on their own page.

use std::collections::BTreeSet;

use traza_web::{Html, html};

use super::super::figures::{table, title};
use crate::{
    brief::digital::{DigitalBrief, Status},
    estimates::Estimate,
    questions,
};

/// Reads kept rows. `None` when one of them is not a survey figure.
pub fn rows<'a>(texts: impl IntoIterator<Item = &'a str>) -> Option<Vec<Estimate<'a>>> {
    texts.into_iter().map(|text| serde_json::from_str(text).ok()).collect()
}

pub fn draw(rows: &[Estimate]) -> Html {
    let sources: BTreeSet<&str> = rows.iter().map(|row| &*row.source_url).collect();
    let asked = questions::group(rows);
    // The evidence already carries the words of its only question as its title.
    let several = asked.len() > 1;
    html! {
        div.stack {
            @for question in &asked {
                section {
                    @if several { h3 { (question.text) } }
                    @for figures in &question.tables {
                        @if several { p.strong { (title(figures)) } } @else { h3 { (title(figures)) } }
                        (table(figures, false))
                    }
                    @if questions::get(&question.key).is_some() {
                        p {
                            a href={ "/markets/consumo/" (question.key) } {
                                "Ver todo lo publicado sobre esta pregunta"
                            }
                        }
                    }
                }
            }
            p.muted {
                "Encuestas del DANE."
                @for (index, url) in sources.iter().enumerate() {
                    " " a href=(url) rel="noreferrer" {
                        "Anexo" @if sources.len() > 1 { " " (index + 1) }
                    }
                }
            }
        }
    }
}

/// What published surveys say around a question that nobody has measured directly.
pub fn context(brief: &DigitalBrief, rows: &[Estimate]) -> Html {
    html! {
        div.stack {
            @if brief.status == Status::NoMatch || rows.is_empty() {
                p {
                    "Ninguna de las encuestas que Traza tiene revisadas mide "
                    @if brief.query.is_empty() { "esto" } @else { "«" (brief.query) "»" }
                    ". Eso no quiere decir que no haya mercado."
                }
            } @else {
                p.muted {
                    "Es contexto publicado. No dice cuántos clientes hay ni cuánto pagarían."
                }
                (draw(rows))
            }
            p {
                a href="/markets/consumo" { "Buscar otras cifras de encuestas" }
            }
        }
    }
}

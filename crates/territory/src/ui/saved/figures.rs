//! Survey figures kept in a case, by question and population like on their own page.

use std::collections::BTreeSet;

use traza_kit::text::words;
use traza_web::{Html, html};

use super::super::{
    consumer,
    figures::{table, title},
};
use crate::{
    address,
    brief::digital::DigitalBrief,
    estimates::Estimate,
    questions::{self, Question},
};

/// Questions to go on with, beside what a case kept.
const MORE: usize = 5;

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
                            a href=(consumer::opened(question, question.annex())) {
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

/// What published surveys say around a question that nobody has measured directly, and which of
/// their questions come closer.
pub fn context(brief: &DigitalBrief, rows: &[Estimate]) -> Html {
    let kept = questions::group(rows);
    let family = Some(brief.family.as_str()).filter(|name| !name.is_empty());
    let found = questions::about(&words(&brief.query), family);
    let new = |question: &&&Question| kept.iter().all(|own| own.key != question.key);
    let others: Vec<&Question> = found.questions.iter().filter(new).copied().collect();
    let asked = html! { "«" (brief.query) "»" };
    html! {
        div.stack {
            @if !rows.is_empty() {
                p.muted {
                    "Es contexto publicado. No dice cuántos clientes hay ni cuánto pagarían."
                }
                (draw(rows))
            } @else if others.is_empty() {
                p {
                    "Ninguna de las encuestas que Traza tiene revisadas mide " (asked)
                    ". Eso no quiere decir que no haya mercado."
                }
            } @else if found.whole {
                p { "Este caso no guardó cifras de encuestas, pero hay preguntas que hablan de " (asked) "." }
            } @else {
                p {
                    "Ninguna de las encuestas que Traza tiene revisadas mide " (asked)
                    ". Estas preguntas hablan de una parte."
                }
            }
            @if !others.is_empty() {
                section {
                    h3 { "Preguntas para seguir" }
                    ul {
                        @for question in others.iter().take(MORE) {
                            li {
                                a href=(consumer::href(question)) { (question.text) }
                                span.muted { ", " (consumer::origin(question)) }
                            }
                        }
                    }
                }
            }
            p {
                a href=(address("/markets/consumo", &[("q", &brief.query)])) {
                    @if others.len() > MORE { "Ver las " (others.len()) " preguntas" }
                    @else { "Buscar otras cifras de encuestas" }
                }
            }
        }
    }
}

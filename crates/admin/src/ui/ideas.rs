//! What people would change in Traza. The same address answers the search box as one types.

use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Error, Kind, Page as Slice, Result, Str, fmt, text::excerpt, unchecked};
use traza_web::{
    Caller, Fault, Form, Hit, Html, Out, Page, Query, Response, Routes,
    axum::response::IntoResponse,
    html, redirect_with,
    ui::{self, Item, Section},
};

use super::{called, day, own, reports, words};
use crate::{
    acting::Acting,
    feedback::{self, Report},
    suggestion::{self, Stage, Submit, Suggestion},
};

const MANY: usize = 25;
/// Results of each kind that the search box shows while one types.
const EACH: usize = 4;

pub(super) fn routes() -> Routes {
    Routes::new().page("/sugerencias", page).form("/sugerencias", send)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    /// What somebody is typing in the search box.
    q: Option<String>,
    /// The page that the person was looking at.
    desde: Option<String>,
    etapa: Option<Stage>,
    cursor: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct New {
    texto: Str<10, 2000>,
    pagina: Option<Str<1, 300>>,
}
unchecked!(Asked, New);

async fn page(
    caller: std::result::Result<Caller, Fault>,
    Query(asked): Query<Asked>,
) -> Out<Response> {
    if let Some(query) = &asked.q {
        return match caller {
            Ok(caller) => Ok(found(query, &caller.find_all(&caller, query, EACH)?).into_response()),
            // Someone who has not signed in still has a search box, without anything to show.
            Err(Fault(error)) if error.kind() == Kind::Unauthorized => {
                Ok(Html::default().into_response())
            }
            Err(fault) => Err(fault),
        };
    }
    let caller = caller?;
    let everybody = caller.can("support:triage");
    let ideas = if everybody { queue(&caller, &asked)? } else { mine(&caller, &asked)? };
    let reviews = if caller.can("quality:review") && caller.can("case:read") {
        caller.read(|tx| feedback::pending(tx, caller.get::<Cases>(), MANY))?
    } else {
        Vec::new()
    };
    let page = Page::new("Sugerencias", Section::None)
        .crumb("/support", "Ayuda")
        .lead("Qué cambiarías de Traza y qué se decidió sobre cada idea.");
    Ok(page
        .body(html! {
            div.split {
                div.stack {
                    @if everybody && asked.desde.is_none() { (ideas) (new(None)) }
                    @else { (new(asked.desde.as_deref())) (ideas) }
                    (pending(&reviews))
                }
                aside.stack { (next(&caller)) }
            }
        })
        .into_response())
}

/// Results for the search box, under a heading for each kind.
fn found(query: &str, hits: &[Hit]) -> Html {
    let mut groups: Vec<(&str, Vec<&Hit>)> = Vec::new();
    for hit in hits {
        match groups.iter_mut().find(|(name, _)| *name == hit.group) {
            Some((_, list)) => list.push(hit),
            None => groups.push((hit.group, vec![hit])),
        }
    }
    html! {
        @if groups.is_empty() { p { "Nada en Traza se llama «" (query.trim()) "»." } }
        @for (name, hits) in &groups {
            div role="group" aria-label=(name) {
                span { (name) }
                @for hit in hits { a href=(hit.href) { (hit.title) @if !hit.detail.is_empty() { small { (hit.detail) } } } }
            }
        }
    }
}

/// A page of this installation. Anything else is not where the person was.
fn inside(path: Option<&str>) -> Option<&str> {
    path.filter(|path| path.starts_with('/') && !path.starts_with("//") && path.len() <= 300)
}

fn new(from: Option<&str>) -> Html {
    let from = inside(from);
    html! {
        section {
            h2 { "Hacer una sugerencia" }
            (ui::form("/sugerencias", html! {
                @if let Some(path) = from {
                    (ui::hidden("pagina", path))
                    p {
                        "Es sobre " a href=(path) { (place(path)) } ". "
                        a href="/sugerencias" { "No es sobre esa página" }
                    }
                }
                (ui::textarea("texto", "Qué cambiarías y para qué te serviría").max(2000)
                    .placeholder("Me gustaría ver en una sola lista los contratos que vencen este mes"))
                (ui::submit("Enviar la sugerencia"))
            }))
        }
    }
}

/// The name of a page, or its address when Traza has no name for it.
pub(super) fn place(path: &str) -> &str {
    words::area(path).unwrap_or(path)
}

pub(super) fn href(id: &str) -> String {
    format!("/sugerencias/{id}")
}

fn item(idea: &Suggestion) -> Item {
    let item = Item::new(href(&idea.suggestion_id), suggestion::title(&idea.text))
        .meta(words::idea(idea.status))
        .meta(day(idea.updated_at));
    match &idea.page {
        Some(path) => item.meta(html! { "Sobre " (place(path)) }),
        None => item,
    }
}

fn mine(caller: &Caller, asked: &Asked) -> Result<Html> {
    let ideas: Slice<Suggestion> =
        caller.read(|tx| suggestion::mine(&Acting::own(tx)?, asked.cursor.as_deref(), MANY))?;
    Ok(html! {
        section {
            h2 { "Mis sugerencias" }
            @if ideas.items.is_empty() { p.muted { "Todavía no has hecho ninguna. Aquí verás qué se decide sobre cada una." } }
            @else { (ui::items(ideas.items.iter().map(item))) }
            (ui::pager(ideas.next_cursor.as_deref()))
        }
    })
}

/// Ideas of everybody, for whoever decides about them.
fn queue(caller: &Caller, asked: &Asked) -> Result<Html> {
    let stage = asked.etapa.unwrap_or(Stage::Pending);
    let (ideas, authors, counts) = caller.read(|tx| {
        let ideas = suggestion::queue(tx, stage, asked.cursor.as_deref(), MANY)?;
        let author = |idea: &Suggestion| {
            let name = called(tx, &idea.submitted_by)?;
            let outside = !own(tx, &idea.tenant_id)?;
            Ok(if outside { format!("{name}, de otro espacio de trabajo") } else { name })
        };
        let authors = ideas.items.iter().map(author).collect::<Result<Vec<_>>>()?;
        let counts = Stage::ALL.iter().map(|stage| suggestion::queued(tx, *stage));
        Ok((ideas, authors, counts.collect::<Result<Vec<_>>>()?))
    })?;
    let chips: Vec<_> = Stage::ALL
        .iter()
        .zip(&counts)
        .map(|(stage, count)| {
            let value = (*stage != Stage::Pending).then_some(stage.as_str());
            (value, format!("{} {}", stage.label(), fmt::int(*count)))
        })
        .collect();
    let nothing = match stage {
        Stage::Pending => "Ninguna sugerencia espera una decisión.",
        Stage::Ended => "Todavía no se ha decidido ninguna.",
    };
    Ok(html! {
        section {
            h2 { "Sugerencias de todos" }
            (ui::chips("etapa", (stage != Stage::Pending).then_some(stage.as_str()), &chips))
            @if ideas.items.is_empty() { p { (nothing) } }
            @else { (ui::items(ideas.items.iter().zip(&authors).map(|(idea, author)| item(idea).meta(html! { (author) })))) }
            (ui::pager(ideas.next_cursor.as_deref()))
        }
    })
}

/// Reports about evidence that somebody has to review. They live in their cases.
fn pending(reviews: &[(Report, String)]) -> Html {
    html! {
        @if !reviews.is_empty() {
            section #problemas {
                h2 { "Problemas con evidencia por revisar" }
                (ui::items(reviews.iter().map(|(report, title)| {
                    Item::new(reports::href(&report.submission.case_id, &report.feedback_id), report.submission.category.label())
                        .body(excerpt(&report.submission.explanation, 160))
                        .meta(words::report(report.status))
                        .meta(html! { "Caso " (title) })
                })))
                @if reviews.len() == MANY { p.muted { "Aquí ves los más antiguos. Al resolverlos aparecen los demás." } }
            }
        }
    }
}

fn next(caller: &Caller) -> Html {
    html! {
        section {
            h2 { "Qué pasa después" }
            @if caller.can("support:triage") { p { "Como administras esta instalación, tú decides sobre cada idea y quien la hizo ve tu respuesta." } }
            @else if caller.cfg.local() { p { "La lee quien administra esta instalación. Aquí verás si se va a hacer y por qué." } }
            @else { p { "La lee el equipo de Traza. Aquí verás si se va a hacer y por qué." } }
        }
        section {
            h2 { "Si es otra cosa" }
            ul {
                li { "Si algo no funciona, " a href="/support" { "pide ayuda" } "." }
                li { "Si un dato guardado en un caso está mal, repórtalo desde la evidencia de ese caso." }
            }
        }
    }
}

async fn send(caller: Caller, Form(key, form): Form<New>) -> Out<Response> {
    let page = form.pagina.as_ref().map(Str::as_str);
    if page.is_some() && inside(page).is_none() {
        return Err(Error::invalid("SUGGESTION_PAGE_INVALID", "Esa página no es de Traza.").into());
    }
    let body = Submit { text: form.texto, page: form.pagina };
    let id = caller.write(|tx| suggestion::submit(&Acting::own(tx)?, &body, &key))?;
    Ok(redirect_with(href(&id), "Enviamos tu sugerencia"))
}

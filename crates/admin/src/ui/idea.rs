//! One suggestion and what was decided about it.

use serde::Deserialize;
use traza_kit::{Result, Str, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Choice, Section},
};

use super::{
    called, day,
    ideas::{href, place},
    opened, own, words, written,
};
use crate::{
    acting::within,
    suggestion::{self, Decide, State, Suggestion},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/sugerencias/{id}", page).form("/sugerencias/{id}", decide)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Decision {
    revision: i64,
    estado: State,
    respuesta: Str<3, 2000>,
}
unchecked!(Decision);

struct View {
    /// The newest step goes first.
    steps: Vec<Suggestion>,
    authors: Vec<String>,
    asker: String,
    outside: bool,
}

async fn page(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let view = caller.read(|tx| {
        within(tx, &suggestion::home(tx, &id)?, |by| {
            let steps = suggestion::steps(by, &id)?;
            let authors = steps.iter().map(|step| called(tx, &step.updated_by));
            Ok(View {
                authors: authors.collect::<Result<_>>()?,
                asker: called(tx, &steps[0].submitted_by)?,
                outside: !own(tx, &steps[0].tenant_id)?,
                steps,
            })
        })
    })?;
    let last = &view.steps[0];
    opened(&caller, &last.submitted_by, &last.updated_by, &id, last.revision);
    let decides = caller.can("support:triage");
    let title = suggestion::title(&last.text);
    // A short idea is already complete in the title.
    let longer = title != last.text.trim();
    Ok(Page::new(title, Section::None)
        .crumb("/support", "Ayuda")
        .crumb("/sugerencias", "Sugerencias")
        .lead(lead(last))
        .body(html! {
            div.split {
                div.stack {
                    @if longer { section { h2 { "Lo que se propone" } (written(&last.text)) } }
                    (answers(&view))
                    @if decides { (decision(last)) }
                }
                aside.stack {
                    section { h2 { "Sobre esta sugerencia" } (ui::facts_lines(about(&view))) }
                }
            }
        }))
}

fn lead(last: &Suggestion) -> String {
    let when = time::date(last.updated_at.local_date());
    match last.status {
        State::Received => "Todavía nadie ha decidido sobre ella.".into(),
        State::Studying => format!("Está en estudio desde el {when}."),
        State::Done => format!("Se hizo. Traza cambió el {when}."),
        State::Declined => format!("No se va a hacer. Se decidió el {when}."),
    }
}

fn answers(view: &View) -> Html {
    let entries: Vec<_> = view
        .steps
        .iter()
        .zip(&view.authors)
        .filter_map(|(step, author)| {
            let answer = step.answer.as_deref()?;
            let what = html! { strong { (author) } (written(answer)) };
            Some((step.updated_at, what, Some(words::idea(step.status))))
        })
        .collect();
    html! {
        @if !entries.is_empty() { section { h2 { "Qué se decidió" } (ui::history(&entries)) } }
    }
}

fn about(view: &View) -> Vec<(&'static str, Html)> {
    let last = &view.steps[0];
    let mut rows = vec![("Estado", words::idea(last.status))];
    if let Some(path) = &last.page {
        // An address of another workspace opens nothing here.
        let name = place(path);
        rows.push((
            "Sobre qué página",
            html! {
                @if view.outside { (name) br; code { (path) } } @else { a href=(path) { (name) } }
            },
        ));
    }
    rows.push((
        "Quién la hizo",
        html! {
            (view.asker)
            @if view.outside { br; span.muted { "De otro espacio de trabajo" } }
        },
    ));
    rows.push(("Cuándo", day(last.submitted_at)));
    rows
}

fn decision(last: &Suggestion) -> Html {
    let states: Vec<Choice> = [State::Studying, State::Done, State::Declined]
        .into_iter()
        .map(|state| Choice::new(state.as_str(), state.label()))
        .collect();
    html! {
        section {
            h2 { "Decidir" }
            (ui::form(&href(&last.suggestion_id), html! {
                (ui::hidden("revision", last.revision))
                (ui::radios("estado", "Qué va a pasar con ella", &states, ""))
                (ui::textarea("respuesta", "Qué le dices a quien la hizo").max(2000))
                (ui::submit("Guardar la decisión"))
            }))
        }
    }
}

async fn decide(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Decision>,
) -> Out<Response> {
    let body =
        Decide { expected_revision: form.revision, status: form.estado, answer: form.respuesta };
    caller.write(|tx| {
        within(tx, &suggestion::home(tx, &id)?, |by| suggestion::decide(by, &id, &body, &key))
    })?;
    Ok(redirect_with(href(&id), "Guardamos la decisión"))
}

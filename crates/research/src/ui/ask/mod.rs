//! Questions in the words of a person: where they are asked, and the ones already asked.

mod answer;
mod settings;

use serde::Deserialize;
use traza_kit::{Check, Identifier, Result, Rule, Str, rule, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, html, on_paper, options, redirect,
    ui::{self, Item, Mark},
};

use super::{HERE, ago, cases, page};
use crate::agent::{
    Question, RUN, Status, Wants,
    key::{Assistant, OPERATE},
    store::{self, Listed},
    work,
};

pub const PATH: &str = "/investigations/preguntas";
const SHOWN: usize = 20;

pub(super) fn routes() -> Routes {
    Routes::new().page(PATH, home).form(PATH, ask).merge(answer::routes()).merge(settings::routes())
}

/// Whether the person can ask something now.
pub fn asks(caller: &Caller) -> Result<bool> {
    Ok(caller.can(RUN) && caller.read(|tx| caller.get::<Assistant>().setup(tx))?.key.is_some())
}

fn status(status: Status) -> Html {
    let mark = match status {
        Status::Pending => Mark::Open,
        Status::Running => Mark::Half,
        Status::Completed => Mark::Full,
        Status::Insufficient | Status::Failed => Mark::Due,
        Status::Blocked => Mark::Stop,
    };
    ui::mark(mark, status.label())
}

/// What the form begins with, when somebody comes from a case or asks something again.
#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct Started {
    cursor: Option<Str<1, 400>>,
    pregunta: Option<Str<1, 4_000>>,
    caso: Option<Identifier>,
    recibir: Option<Wants>,
}
unchecked!(Started);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    pregunta: Str<1, 4_000>,
    caso: Option<Identifier>,
    recibir: Wants,
}

impl Check for Asked {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.pregunta.chars().any(char::is_alphabetic), "AGENT_QUESTION_EMPTY", "pregunta");
        Ok(())
    }
}

async fn home(caller: Caller, Query(started): Query<Started>) -> Out<Page> {
    let cursor = started.cursor.as_deref();
    if on_paper() {
        let (all, names) = caller.read(|tx| Ok((store::every(tx, cursor, SHOWN)?, tx.names()?)))?;
        let item = |one: &Listed| asked(one).meta(names.of(&one.principal_id));
        return Ok(page("Preguntas al asistente").crumb(HERE, "Investigaciones").body(html! {
            (ui::items(all.items.iter().map(item)))
            (ui::pager(all.next_cursor.as_deref()))
        }));
    }
    let (own, on) = caller.read(|tx| {
        let setup = caller.get::<Assistant>().setup(tx)?;
        Ok((store::own(tx, cursor, SHOWN)?, setup.key.is_some()))
    })?;
    let body = html! {
        @if !on {
            (off(&caller))
        } @else if caller.can(RUN) {
            (question(&caller, &started)?)
        } @else {
            p { "Tu rol permite leer las respuestas, pero no hacer preguntas." }
        }
        @if !own.items.is_empty() {
            section {
                h2 { "Tus preguntas" }
                (ui::items(own.items.iter().map(asked)))
                (ui::pager(own.next_cursor.as_deref()))
            }
        }
    };
    Ok(page("Preguntar")
        .crumb(HERE, "Investigaciones")
        .lead("Claude lee las fuentes por ti y responde con los registros que prueban cada frase.")
        .body(body))
}

fn asked(one: &Listed) -> Item {
    let title = traza_kit::text::excerpt(&one.question, 140);
    Item::new(format!("{PATH}/{}", one.agent_run_id), title)
        .meta(status(one.status))
        .meta(ago(one.created_at))
}

/// Before anybody gives it a key.
fn off(caller: &Caller) -> Html {
    let actions = html! {
        @if caller.can(OPERATE) { (ui::main_btn(settings::PATH, "Encenderlo")) }
    };
    let why = if caller.can(OPERATE) {
        "Necesita una clave de Anthropic, que cobra aparte por cada pregunta."
    } else {
        "Quien administra la instalación puede encenderlo en los ajustes."
    };
    ui::empty("El asistente está apagado", why, actions)
}

fn question(caller: &Caller, started: &Started) -> Result<Html> {
    let cases: Vec<_> = cases(caller)?.into_iter().map(|one| (one.case_id, one.name)).collect();
    let wants = started.recibir.unwrap_or(Wants::Answer);
    Ok(ui::form(
        PATH,
        html! {
            (ui::textarea("pregunta", "Tu pregunta").maybe(started.pregunta.as_deref()).max(4_000)
                .hint("Por ejemplo, ¿qué entidades de Antioquia contrataron servicios de aseo en 2025 y por cuánto?"))
            (ui::radios("recibir", "Qué quieres recibir", &options!(Wants), wants.as_str()))
            @if !cases.is_empty() {
                (ui::select("caso", "Sobre un caso", ui::choices(cases)).optional()
                    .placeholder("Ninguno").maybe(started.caso.as_deref())
                    .hint("Claude también lee ese caso y sus documentos."))
            }
            p { "Tu pregunta y lo que Claude lea para responderla se envían a Anthropic." }
            (ui::submit("Preguntar"))
        },
    ))
}

async fn ask(caller: Caller, Form(key, asked): Form<Asked>) -> Out<Response> {
    let question = Question::new(&asked.pregunta, asked.caso, asked.recibir)?;
    let state = work::ask(&caller, &key, &question)?;
    Ok(redirect(format!("{PATH}/{}", state.agent_run_id)))
}

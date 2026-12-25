//! Where a question starts, with the investigations that somebody already saved.

use serde::Deserialize;
use traza_kit::{Str, unchecked};
use traza_web::{
    Caller, Html, Out, Query, Response, Routes,
    axum::response::IntoResponse as _,
    html, on_paper, redirect,
    ui::{self, Item},
};

use super::{ASK, HERE, NEW, address, ago, asks, page, query, state};
use crate::{
    query::EXECUTE,
    store::{self, Listed},
};

/// Questions that the sources can answer, to begin with one.
const EXAMPLES: [&str; 4] = [
    "¿Quién contrata servicios de aseo en Antioquia en 2025?",
    "¿Qué se cosechó en Meta y en Antioquia en 2024? Compara",
    "¿Cómo contratan las entidades públicas de Antioquia?",
    "¿Cuántos hogares del país tienen internet?",
];
const SHOWN: usize = 20;

pub(super) fn routes() -> Routes {
    Routes::new().page(HERE, home)
}

/// The last four are how the first version of Traza wrote its addresses.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    cursor: Option<Str<1, 400>>,
    investigation: Option<String>,
    run: Option<String>,
    q: Option<String>,
    tab: Option<String>,
}
unchecked!(Asked);

impl Asked {
    /// Where an address of the first version leads now.
    fn moved(&self) -> Option<String> {
        if let Some(id) = &self.investigation {
            let run = self.run.as_deref().unwrap_or_default();
            return Some(address(&format!("{HERE}/{id}"), [("run", run)]));
        }
        if let Some(question) = &self.q {
            return Some(address(NEW, [("pregunta", question)]));
        }
        match self.tab.as_deref()? {
            "investigation" => None,
            "organization" => Some("/screening".into()),
            "cases" => Some("/cases".into()),
            _ => Some("/markets".into()),
        }
    }
}

async fn home(caller: Caller, Query(asked): Query<Asked>) -> Out<Response> {
    if let Some(now) = asked.moved() {
        return Ok(redirect(now));
    }
    let (saved, names) =
        caller.read(|tx| Ok((store::list(tx, asked.cursor.as_deref(), SHOWN)?, tx.names()?)))?;
    let item = |saved: &Listed| {
        let mut item = Item::new(format!("{HERE}/{}", saved.investigation_id), &saved.title);
        if let Some(run) = &saved.latest_run {
            item = item.meta(state(run.state));
        }
        item.meta(html! { (names.of(&saved.created_by)) ", " (ago(saved.created_at)) })
    };
    if on_paper() {
        return Ok(page("Investigaciones")
            .body(html! {
                (ui::items(saved.items.iter().map(item)))
                (ui::pager(saved.next_cursor.as_deref()))
            })
            .into_response());
    }
    let body = html! {
        (question())
        @if saved.items.is_empty() {
            section {
                h2 { "Prueba con" }
                (examples())
            }
        } @else {
            section {
                h2 { "Guardadas" }
                (ui::items(saved.items.iter().map(item)))
                (ui::pager(saved.next_cursor.as_deref()))
            }
            (ui::more("Preguntas de ejemplo", examples()))
        }
    };
    let page = page("Investigaciones").lead(
        "Escribe lo que necesitas saber. Traza propone qué consultar en las fuentes oficiales y \
         empieza cuando tú lo apruebas.",
    );
    let query = html! {
        @if asks(&caller)? { (ui::btn(ASK, "Preguntarle a Claude")) }
        @if caller.can(EXECUTE) { (ui::btn(query::PATH, "Consultar con SQL")) }
    };
    Ok(page.actions(query).body(body).into_response())
}

/// The box where everything starts.
fn question() -> Html {
    html! {
        form method="get" action=(NEW) role="search" {
            label.strong for="pregunta" { "¿Qué quieres saber?" }
            div.search {
                input id="pregunta" name="pregunta" type="search" required minlength="8"
                    maxlength="500" autocomplete="off";
                button.btn.main type="submit" { "Preparar el plan" }
            }
        }
    }
}

fn examples() -> Html {
    html! {
        ul role="list" {
            @for example in EXAMPLES {
                li { a href=(address(NEW, [("pregunta", example)])) { (example) } }
            }
        }
    }
}

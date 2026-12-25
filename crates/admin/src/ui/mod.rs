//! Pages where people find out why something failed, ask for help and say what they would change.

mod affected;
mod ask;
mod conversation;
mod failures;
mod help;
mod idea;
mod ideas;
mod reports;
mod words;

use traza_db::Tx;
use traza_kit::{At, Result, time};
use traza_web::{Caller, Html, Req, Routes, html, ui::HelpStatus};

use crate::seen;

pub(crate) use help::href;

pub(crate) fn routes() -> Routes {
    Routes::new()
        .merge(help::routes())
        .merge(failures::routes())
        .merge(ask::routes())
        .merge(conversation::routes())
        .merge(affected::routes())
        .merge(ideas::routes())
        .merge(idea::routes())
        .merge(reports::routes())
}

/// Counts at the foot of every page the answers that the person has not read. A page is never
/// lost because of it.
pub(crate) fn unread() -> HelpStatus {
    HelpStatus(Box::new(|req: &Req| {
        let member = req.viewer.as_ref().is_some_and(|viewer| viewer.tenant.is_some());
        let count = if member { req.app.db.read(&req.actor(), seen::unread) } else { Ok(0) };
        count.map_or(0, |count| usize::try_from(count).unwrap_or(0))
    }))
}

/// Whoever asked has the last answer on the screen, so it no longer waits.
fn opened(caller: &Caller, asked_by: &str, answered_by: &str, subject: &str, revision: i64) {
    let mine = caller.viewer.principal == asked_by && asked_by != answered_by;
    if mine && let Err(error) = caller.write(|tx| seen::read(tx, subject, revision)) {
        tracing::warn!(%error, subject, "answer not marked as read");
    }
}

/// An address with parameters, without the empty ones.
fn address(path: &str, fields: &[(&str, Option<&str>)]) -> String {
    let mut query = url::form_urlencoded::Serializer::new(String::new());
    for (name, value) in fields {
        if let Some(value) = value {
            query.append_pair(name, value);
        }
    }
    let query = query.finish();
    if query.is_empty() { path.into() } else { format!("{path}?{query}") }
}

/// Text that somebody wrote, with its paragraphs.
fn written(text: &str) -> Html {
    html! {
        @for line in text.lines().filter(|line| !line.trim().is_empty()) { p { (line) } }
    }
}

fn day(at: At) -> Html {
    html! { time datetime=(at) title=(time::moment(at)) { (time::date(at.local_date())) } }
}

/// What to call whoever wrote something. People see the names of their own workspace, and
/// whoever answers everybody sees all of them.
fn called(tx: &Tx, id: &str) -> Result<String> {
    if id == tx.principal_id()? {
        return Ok("Tú".into());
    }
    if tx.can("support:triage") {
        return tx.name_of(id);
    }
    let known = tx.exists(
        "SELECT 1 FROM identity_principal WHERE principal_id = ? AND tenant_id = ?",
        (id, tx.tenant()?),
    )?;
    if known { tx.name_of(id) } else { Ok("El equipo de Traza".into()) }
}

/// Whether a workspace is the one of the person who looks.
fn own(tx: &Tx, tenant: &str) -> Result<bool> {
    Ok(tx.tenant()? == tenant)
}

//! What people write in a case, with the records behind each note when it came from some.

use serde::Deserialize;
use traza_db::Names;
use traza_kit::{At, Str, fmt, time, unchecked};
use traza_web::{Caller, Form, Html, Out, Path, Response, Routes, html, ui};

use super::back;
use crate::folder::{self, AddNote, CaseNote, Folder, Proof};

pub(super) fn routes() -> Routes {
    Routes::new().form("/cases/{case}/notas", write)
}

pub fn fields() -> Html {
    html! {
        (ui::textarea("body", "Agregar una nota").max(50_000).placeholder("Lo que averiguaste, con quién hablaste, qué quedó pendiente"))
        (ui::submit("Guardar nota"))
    }
}

/// `first` is the note some old cases kept in their own content.
pub fn section(names: &Names, folder: &Folder, first: &str, form: Option<Html>) -> Html {
    let one = |note: &CaseNote| -> (At, Html, Option<Html>) {
        let text = html! {
            @for line in note.body.lines().filter(|line| !line.trim().is_empty()) { p { (line) } }
            (proofs(&note.evidence))
        };
        (note.created_at, html! { strong { (names.of(&note.author_id)) } }, Some(text))
    };
    html! {
        section id="notas" {
            h2 { "Notas" }
            @if let Some(form) = form { (form) }
            @if !first.is_empty() { p { (first) } }
            @if folder.recent_notes.is_empty() {
                p.muted { "Nadie ha escrito notas en este caso." }
            } @else {
                (ui::history(&folder.recent_notes.iter().map(one).collect::<Vec<_>>()))
            }
        }
    }
}

/// The records that a note rests on, as they were read.
fn proofs(items: &[Proof]) -> Html {
    if items.is_empty() {
        return html! {};
    }
    let count = fmt::count(items.len() as u64, "registro", "registros");
    let list = html! {
        ul {
            @for item in items {
                li {
                    @match item.uri.as_deref().filter(|uri| uri.starts_with("https://")) {
                        Some(uri) => a href=(uri) target="_blank" rel="noopener noreferrer" { (item.label) },
                        None => (item.label),
                    }
                    @if let Some(at) = item.as_of { ", leído el " (time::date(at.local_date())) }
                }
            }
        }
    };
    ui::more(&format!("Se apoya en {count}"), list)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewNote {
    body: Str<1, 50000>,
}
unchecked!(NewNote);

async fn write(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<NewNote>,
) -> Out<Response> {
    let note = AddNote { body: form.body, evidence: Vec::new() };
    caller.write(|tx| folder::add_note(tx, &case, &note, &key, None))?;
    Ok(back(&case, "#notas", "Nota guardada"))
}

//! One entry: what it says, how it changed and the form to write it.

use http::StatusCode;
use serde::Deserialize;
use traza_db::Key;
use traza_kit::{Error, Identifier, List, Result, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html,
    ui::{self, Tone},
};

use super::{Frame, back, entries, today};
use crate::lists::{
    commands, erasure,
    model::{
        Cell, DigitOrigin, EditEntry, Entry, EntryAction, EntryContent, EntryDraft, EntryStatus,
        MAX_CELL, Reason,
    },
    search, store,
};

pub fn routes() -> Routes {
    Routes::new()
        .page("/lists/{list}/entradas/nueva", new)
        .form("/lists/{list}/entradas", add)
        .page("/lists/{list}/entradas/{entry}", show)
        .form("/lists/{list}/entradas/{entry}", change)
        .form("/lists/{list}/entradas/{entry}/quitar", remove)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct At {
    version: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Written {
    version: i64,
    #[serde(default)]
    identifier: Cell<40>,
    primary_name: Cell<MAX_CELL>,
    /// One per line.
    #[serde(default)]
    aliases: Cell<4000>,
    #[serde(default)]
    category: Cell<MAX_CELL>,
    #[serde(default)]
    private_note: Cell<MAX_CELL>,
    #[serde(default)]
    source_reference: Cell<MAX_CELL>,
    #[serde(default)]
    valid_until: Cell<20>,
    reason: Option<Reason>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Removal {
    version: i64,
    reason: Reason,
}
unchecked!(At, Written, Removal);

fn fields(content: Option<&EntryContent>, categories: Vec<String>) -> Html {
    let text = |pick: fn(&EntryContent) -> String| content.map(pick).unwrap_or_default();
    html! {
        (ui::text("primary_name", "Nombre o razón social").value(text(|c| c.primary_name.to_string())).max(300))
        div.cols {
            (ui::text("identifier", "NIT").value(text(|c| c.identifier.as_ref().map(|nit| nit.full()).unwrap_or_default()))
                .max(40).optional().placeholder("900123456-8").hint("Evita confundir nombres parecidos."))
            (ui::text("category", "Categoría").value(text(|c| c.category.to_string())).max(80).suggest(categories)
                .hint("El motivo por el que está en la lista."))
        }
        (ui::textarea("aliases", "Otros nombres").value(text(|c| {
            c.aliases.iter().map(ToString::to_string).collect::<Vec<_>>().join("\n")
        })).optional().hint("Uno por línea. Por ejemplo, la sigla o el nombre comercial."))
        (ui::textarea("private_note", "Nota privada").value(text(|c| c.private_note.to_string())).max(1000).optional()
            .hint("Solo la ve quien abre la lista. No llega a los casos ni a los informes."))
        div.cols {
            (ui::text("source_reference", "Referencia interna").value(text(|c| c.source_reference.to_string())).max(200).optional().placeholder("Acta 12"))
            (ui::date("valid_until", "Vigente hasta").maybe(content.and_then(|c| c.valid_until)).between(Some(today()), None::<chrono::NaiveDate>).optional()
                .hint("Después de ese día deja de compararse."))
        }
    }
}

async fn new(caller: Caller, Path(list): Path<String>) -> Out<Page> {
    caller.require("private_list:manage")?;
    let (frame, categories) = caller.read(|tx| {
        let frame = Frame::open(tx, &list)?;
        let categories = search::categories(tx, &frame.card)?;
        Ok((frame, categories))
    })?;
    if !frame.open_to_changes() {
        // The list itself says why it cannot change any more.
        return Ok(frame.page(html! {}));
    }
    Ok(frame.inner("Agregar una entrada").body(html! { div.narrow {
        (ui::form(&frame.href("entradas"), html! {
            (ui::hidden("version", frame.card.content_version))
            (fields(None, categories))
            (ui::submit("Agregar a la lista"))
        }))
    } }))
}

/// Saves what a person wrote for one entry.
fn save(
    caller: &Caller,
    list: &str,
    entry: Option<Identifier>,
    form: Written,
    key: &Key,
) -> Result<()> {
    let aliases = form.aliases.as_str().lines().map(str::trim).filter(|line| !line.is_empty());
    let aliases: Vec<_> = aliases.map(Cell::new).collect::<Result<_, _>>().map_err(long)?;
    let usual = if entry.is_some() { "Corregida a mano." } else { "Agregada a mano." };
    let usual = Reason::new(usual).map_err(Error::internal)?;
    let body = EditEntry {
        expected_version: form.version,
        action: EntryAction::Upsert,
        entry_id: entry,
        entry: Some(EntryDraft {
            identifier: form.identifier,
            primary_name: form.primary_name,
            aliases: List::new(aliases)
                .map_err(|_| Error::validation(Some("aliases".into()), "ROW_ALIAS_LIMIT"))?,
            category: form.category,
            private_note: form.private_note,
            source_reference: form.source_reference,
            valid_until: form.valid_until,
        }),
        reason: form.reason.unwrap_or(usual),
    };
    caller.write(|tx| commands::edit(tx, list, &body, key))?;
    Ok(())
}

fn long(code: &'static str) -> Error {
    Error::validation(Some("aliases".into()), code)
}

async fn add(
    caller: Caller,
    Path(list): Path<String>,
    Form(key, form): Form<Written>,
) -> Out<Response> {
    save(&caller, &list, None, form, &key)?;
    Ok(back(&list, "", "Entrada agregada"))
}

async fn change(
    caller: Caller,
    Path((list, entry)): Path<(String, Identifier)>,
    Form(key, form): Form<Written>,
) -> Out<Response> {
    let part = format!("entradas/{entry}");
    save(&caller, &list, Some(entry), form, &key)?;
    Ok(back(&list, &part, "Entrada guardada"))
}

async fn remove(
    caller: Caller,
    Path((list, entry)): Path<(String, Identifier)>,
    Form(key, form): Form<Removal>,
) -> Out<Response> {
    let body = EditEntry {
        expected_version: form.version,
        action: EntryAction::Remove,
        entry_id: Some(entry),
        entry: None,
        reason: form.reason,
    };
    caller.write(|tx| commands::edit(tx, &list, &body, &key))?;
    Ok(back(&list, "", "La entrada salió de la lista"))
}

async fn show(
    caller: Caller,
    Path((list, entry)): Path<(String, String)>,
    Query(at): Query<At>,
) -> Out<Page> {
    let read = caller.read(|tx| {
        let frame = Frame::open(tx, &list)?;
        let version = store::readable(tx, &frame.card, at.version)?;
        let item = store::entry(tx, &list, &entry, version)?;
        let versions =
            if frame.manages { search::entry_history(tx, &list, &entry)? } else { Vec::new() };
        let categories = search::categories(tx, &frame.card)?;
        Ok((frame, item, versions, categories))
    });
    let (frame, item, versions, categories) = match read {
        Err(why) if store::is_over(&why) => return Ok(gone(&caller, &list, &entry, &why)?),
        read => read?,
    };
    let last = versions.iter().find_map(|entry| entry.content.as_ref());
    let title = item.content.as_ref().or(last).map(|content| content.primary_name.to_string());
    let newest = versions.first().is_none_or(|newest| newest.revision == item.revision);
    let edits = frame.manages && newest && frame.open_to_changes();
    let active = item.status == EntryStatus::Active;
    Ok(frame.inner(title.unwrap_or_else(|| "Entrada".into())).body(html! {
        @if !newest {
            (ui::notice(Tone::Info, "Esta es una versión anterior", html! {
                a href=(frame.href(&format!("entradas/{entry}"))) { "Ver lo que dice hoy" }
            }))
        }
        @if !active {
            (ui::notice(Tone::Info, "Ya no está en la lista", html! {
                "Salió en la versión " (item.list_version) ". " @if let Some(reason) = &item.removal_reason { (reason) }
            }))
        }
        div.split {
            div.stack {
                @if let Some(content) = &item.content { (facts(content)) }
                @if edits {
                    @let title = if active { "Corregir la entrada" } else { "Volver a agregarla" };
                    (ui::more(title, ui::form(&frame.href(&format!("entradas/{entry}")), html! {
                        (ui::hidden("version", frame.card.content_version))
                        (fields(item.content.as_ref().or(last), categories))
                        (ui::text("reason", "Por qué cambia").max(1000).optional())
                        (ui::submit(if active { "Guardar los cambios" } else { "Agregar a la lista" }))
                    })))
                }
                @if frame.manages { (goodbye(&frame, &item, edits && active)) }
            }
            @if frame.manages {
                aside.stack { section { h2 { "Cambios" } (changes(&frame, &versions)) } }
            }
        }
    }))
}

/// An entry that nobody can read any more, for whoever kept its address.
fn gone(caller: &Caller, list: &str, entry: &str, why: &Error) -> Result<Page> {
    let (frame, erased) = caller.read(|tx| {
        let frame = Frame::open(tx, list)?;
        let erased = frame.manages && erasure::is_erased(tx, list, entry)?;
        Ok((frame, erased))
    })?;
    Ok(frame
        .inner("Esta entrada ya no se puede leer")
        .status(StatusCode::FORBIDDEN)
        .lead(why.message())
        .body(html! { div.row {
            (ui::main_btn(&frame.href(""), "Ver la lista"))
            @if erased { (ui::btn(&frame.href(&format!("entradas/{entry}/comprobante")), "Ver el comprobante")) }
        } }))
}

fn facts(content: &EntryContent) -> Html {
    let aliases: Vec<_> = content.aliases.iter().map(ToString::to_string).collect();
    let digit = content.identifier.as_ref().map(|nit| nit.check_digit_status);
    let blank =
        |text: &str| html! { @if text.is_empty() { span.muted { "Sin dato" } } @else { (text) } };
    ui::facts_lines([
        ("Categoría", html! { (content.category) }),
        (
            "NIT",
            html! {
                (entries::nit(content.identifier.as_ref()))
                @if digit == Some(DigitOrigin::Calculated) { br; span.muted { "El dígito de verificación lo calculó Traza" } }
            },
        ),
        ("Otros nombres", blank(&aliases.join(", "))),
        ("Nota privada", blank(&content.private_note)),
        ("Referencia interna", blank(&content.source_reference)),
        ("Vigente hasta", entries::until(content.valid_until)),
    ])
}

fn changes(frame: &Frame, versions: &[Entry]) -> Html {
    let rows: Vec<_> = versions
        .iter()
        .map(|entry| {
            let what = match (entry.status, entry.revision) {
                (EntryStatus::Removed, _) => "Salió de la lista",
                (EntryStatus::Active, 1) => "Entró a la lista",
                (EntryStatus::Active, _) => "Se guardó de nuevo",
            };
            let href =
                frame.href(&format!("entradas/{}?version={}", entry.entry_id, entry.list_version));
            let title =
                html! { (what) " en la " a href=(href) { "versión " (entry.list_version) } };
            (entry.updated_at, title, Some(html! { (frame.names.of(&entry.updated_by)) }))
        })
        .collect();
    ui::history(&rows)
}

/// The two ways an entry goes: out of the list, or erased from every version.
fn goodbye(frame: &Frame, item: &Entry, removable: bool) -> Html {
    let part = format!("entradas/{}", item.entry_id);
    html! {
        @if removable {
            (ui::more("Quitarla de la lista", ui::form(&frame.href(&format!("{part}/quitar")), html! {
                p { "Deja de compararse desde la próxima versión. Las versiones anteriores siguen diciendo que estuvo." }
                (ui::hidden("version", frame.card.content_version))
                (ui::text("reason", "Por qué sale").max(1000))
                div.row { button.btn.danger type="submit" { "Quitar de la lista" } }
            })))
        }
        (ui::more("Borrarla de todas las versiones", html! {
            p { "Es para cuando la persona o la empresa pide que borres sus datos. No se puede deshacer." }
            div.row { (ui::btn(&frame.href(&format!("{part}/borrar")), "Ver qué se borraría")) }
        }))
    }
}

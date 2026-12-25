//! Everything someone left half-written, also when its form is no longer in the case.

use serde::Deserialize;
use serde_json::Value;
use traza_kit::{At, Page as Batch, Str, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect_with,
    ui::{self, Item, Section, Tone},
};

use super::{desk::address, heading};
use crate::{
    drafts::{
        self, Discard, Record,
        forms::{self, Field},
    },
    offboard,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/drafts", all)
        .page("/drafts/{draft}", one)
        .form("/drafts/{draft}/descartar", discard)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    /// Set by a link to a form that is not on its page any more.
    sin: Option<Str<1, 40>>,
    cursor: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Gone {
    version: i64,
}
unchecked!(Asked, Gone);

async fn all(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    if caller.read(offboard::closed)? {
        return Ok(super::list::closed(&caller));
    }
    let page: Batch<Record> = caller.read(|tx| drafts::records(tx, asked.cursor.as_deref(), 20))?;
    Ok(Page::new("Textos sin guardar", Section::Cases)
        .crumb("/cases", "Casos")
        .lead("Lo que dejaste a medio escribir. Solo tú lo ves, y se borra siete días después del último cambio.")
        .body(html! {
            @if asked.sin.is_some() {
                (ui::note(Tone::Warn, "", "Ese formulario ya no está en su página, pero lo que escribiste sigue aquí. Ábrelo para leerlo o copiarlo."))
            }
            @if page.items.is_empty() {
                (ui::empty(
                    "No tienes nada a medio escribir",
                    "Cuando dejes un formulario largo sin enviar, su texto te esperará aquí.",
                    ui::btn("/cases", "Ver los casos"),
                ))
            } @else {
                (heading(page.items.len(), page.next_cursor.is_some(), "texto", "textos"))
                (ui::items(page.items.iter().map(entry)))
                (ui::pager(page.next_cursor.as_deref()))
            }
        }))
}

fn name(record: &Record) -> String {
    match (record.label(), record.target.case_id.is_some()) {
        ("", true) => "Un caso".into(),
        ("", false) => "Un caso nuevo".into(),
        (label, _) => label.to_owned(),
    }
}

fn entry(record: &Record) -> Item {
    let forms = forms::of_record(record);
    let titles: Vec<&str> = forms.values().map(|form| form.title.as_str()).collect();
    let mut item = Item::new(format!("/drafts/{}", record.draft_id), name(record))
        .meta(html! { "Escrito " (time::relative(record.updated_at, At::now())) })
        .meta(html! { "Se borra el " (time::date(record.expires_at.local_date())) });
    if !titles.is_empty() {
        item = item.body(titles.join(", "));
    }
    if record.target.case_id.is_none() {
        item = item.meta("Todavía no es un caso");
    }
    item
}

async fn one(caller: Caller, Path(draft): Path<String>) -> Out<Page> {
    let record = caller.read(|tx| drafts::get(tx, &draft))?;
    let edits = caller.can("case:write");
    let forms = forms::of_record(&record);
    let mut page = Page::new(name(&record), Section::Cases)
        .crumb("/cases", "Casos")
        .crumb("/drafts", "Textos sin guardar")
        .lead("Esto escribiste y no llegaste a guardar. Solo tú lo ves.");
    if let Some(case) = &record.target.case_id {
        page = page.actions(ui::btn(&super::href(case, ""), "Abrir el caso"));
    }
    Ok(page.body(html! {
        @for (name, form) in &forms {
            section {
                h2 { (form.title) }
                p.muted { "Escrito " (time::relative(form.kept_at, At::now())) }
                (written(&form.fields))
                @if edits { div.row { (ui::main_btn(&address(name, form), "Volver al formulario")) } }
            }
        }
        @if forms.is_empty() { (foreign(&record)) }
        @if edits { (goodbye(&record)) }
    }))
}

/// Each answer beside its question, with a button to take long ones elsewhere.
fn written(fields: &[Field]) -> Html {
    let filled: Vec<&Field> =
        fields.iter().filter(|field| !field.value.trim().is_empty()).collect();
    html! {
        @if filled.is_empty() { p { "No alcanzaste a escribir nada en él." } }
        dl.facts.lines {
            @for field in filled {
                div {
                    dt { @if field.label.is_empty() { "Texto" } @else { (field.label.as_str()) } }
                    dd { (answer(if field.shown.is_empty() { &field.value } else { &field.shown })) }
                }
            }
        }
    }
}

fn answer(text: &str) -> Html {
    html! {
        @for line in text.lines().filter(|line| !line.trim().is_empty()) { div { (line) } }
        @if text.chars().count() > 60 { div.row { (ui::copy(text, "Copiar")) } }
    }
}

/// A draft that another program wrote in its own way. Its text is still the person's.
fn foreign(record: &Record) -> Html {
    let mut texts = Vec::new();
    record.payload.values().for_each(|value| collect(value, &mut texts));
    html! {
        section {
            h2 { "Lo que dice" }
            p.muted { "Este borrador no salió de un formulario de Traza, así que no se puede retomar en su sitio." }
            @if texts.is_empty() { p { "No tiene texto." } }
            div.stack { @for text in texts { div { (answer(text)) } } }
        }
    }
}

/// Every sentence inside a value. Short words are codes, not something a person wrote.
fn collect<'a>(value: &'a Value, texts: &mut Vec<&'a str>) {
    match value {
        Value::String(text) if text.contains(' ') => texts.push(text),
        Value::Array(items) => items.iter().for_each(|item| collect(item, texts)),
        Value::Object(items) => items.values().for_each(|item| collect(item, texts)),
        _ => {}
    }
}

fn goodbye(record: &Record) -> Html {
    let action = format!("/drafts/{}/descartar", record.draft_id);
    html! {
        section {
            h2 { "Si ya no lo necesitas" }
            p { "Se borra solo el " (time::date(record.expires_at.local_date())) "." }
            (ui::button_dialog("borrar", "Borrar este texto", "danger"))
            (ui::dialog("borrar", "Borrar este texto", ui::form(&action, html! {
                p { "Se borra todo lo que muestra esta página y no se puede recuperar. Ningún caso cambia." }
                (ui::hidden("version", record.version))
                div.row { button.btn.danger type="submit" { "Borrar el texto" } }
            })))
        }
    }
}

async fn discard(
    caller: Caller,
    Path(draft): Path<String>,
    Form(key, form): Form<Gone>,
) -> Out<Response> {
    let body = Discard { expected_version: form.version };
    caller.write(|tx| drafts::discard(tx, &draft, &body, &key))?;
    Ok(redirect_with("/drafts", "Texto borrado"))
}

//! Pages of documents, forms, requests, owners and removal.

mod answer;
mod asked;
mod attached;
mod chart;
mod conditions;
mod document;
mod documents;
mod note;
mod order;
mod owners;
mod paper;
mod parties;
mod proofs;
mod question;
mod reading;
mod request;
mod requests;
mod retention;
mod state;
mod submit;
mod template;
mod templates;
mod values;
mod words;

use traza_cases::ui::Sheet;
use traza_db::Key;
use traza_web::{
    Html, Page, Response, Routes, ToHtml, Upload, html,
    ui::{self, Section},
};

pub(crate) fn routes() -> Routes {
    Routes::new()
        .merge(documents::routes())
        .merge(document::routes())
        .merge(values::routes())
        .merge(proofs::routes())
        .merge(requests::routes())
        .merge(request::routes())
        .merge(owners::routes())
        .merge(templates::routes())
        .merge(template::routes())
        .merge(question::routes())
        .merge(paper::routes())
        .merge(submit::routes())
        .merge(answer::routes())
        .merge(attached::routes())
        .merge(retention::routes())
        .keeps(&[
            "/cases/{case}/documentos",
            "/cases/{case}/documentos/duenos/{declaration}",
            "/cases/{case}/documentos/solicitudes/{request}",
            "/cases/{case}/documentos/valores",
            "/cases/{case}/documentos/valores/{value}",
            "/cases/{case}/documentos/{document}",
            "/cases/{case}/documentos/{document}/archivo",
            "/kyb-templates",
            "/kyb-templates/{form}",
        ])
}

/// Address inside the documents of a case. An empty path is the list itself.
pub(crate) fn href(case: &str, path: &str) -> String {
    let slash = if path.is_empty() || path.starts_with(['#', '?']) { "" } else { "/" };
    traza_cases::ui::href(case, &format!("documentos{slash}{path}"))
}

/// Goes back to somewhere in the documents of a case, saying what happened.
fn back(case: &str, path: &str, message: &str) -> Response {
    traza_web::redirect_with(href(case, path), message)
}

/// The page of one thing among the documents of a case.
fn inside(sheet: &Sheet, title: impl Into<String>) -> Page {
    Page::new(title, Section::Cases)
        .crumb("/cases", "Casos")
        .crumb(sheet.href(""), sheet.work.title.as_str())
        .crumb(sheet.href("documentos"), "Documentos")
}

/// A form whose server says what is missing. Its rows can stay blank, and a browser would not
/// let them.
fn open_form(action: &str, body: impl ToHtml) -> Html {
    html! {
        form.fields method="post" action=(action) novalidate {
            (ui::hidden("_key", Key::random().as_str()))
            (body)
        }
    }
}

/// A form that sends files. With the script it sends several, one after another. When only some
/// more fit, `room` says how many, and they go as soon as they are chosen.
fn files_form(action: &str, room: Option<usize>, body: impl ToHtml) -> Html {
    let when = if room.is_some() { "ya" } else { "" };
    html! {
        form.fields method="post" action=(action) enctype="multipart/form-data" data-archivos=(when)
            data-cupo=[room] data-max=(crate::inspect::MAX_BYTES) {
            (ui::hidden("_key", Key::random().as_str()))
            (body)
        }
    }
}

/// What to say once a file is kept. The script sends several one by one and counts them.
fn kept(upload: &Upload, name: &str) -> String {
    match upload.text("van").and_then(|count| count.parse::<usize>().ok()) {
        Some(count) if count > 1 => format!("{count} archivos quedaron guardados"),
        _ => format!("{name} quedó guardado"),
    }
}

/// A form whose button removes something for good.
fn danger_form(action: &str, button: &str, body: impl ToHtml) -> Html {
    ui::form(
        action,
        html! {
            (body)
            div.row { button.btn.danger type="submit" { (button) } }
        },
    )
}

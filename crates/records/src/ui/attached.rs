//! The files the other company adds to its answer, one place for each document asked for.

use serde::Deserialize;
use traza_db::Key;
use traza_kit::{Error, Result, error::explain, fmt, unchecked};
use traza_web::{
    Fault, Form, Html, Out, Path, Query, Response, Routes, Upload,
    axum::{
        extract::{DefaultBodyLimit, FromRequest, Request},
        handler::Handler,
        routing::{get, post},
    },
    html, redirect_with,
    ui::{self, Mark},
};

use super::{
    answer::{Look, Step, show},
    asked::rules,
    files_form, kept,
    submit::outside,
};
use crate::{
    api::{
        documents::{UPLOAD_BODY, arrived},
        portal::{receive, withdraw},
    },
    inspect::Media,
    intake::Incoming,
    portal::{self, PortalFile, PortalView},
    slug::Slug,
    template::Wanted,
    visitor::Visitor,
};

pub(super) fn routes() -> Routes {
    let room = DefaultBodyLimit::max(UPLOAD_BODY);
    Routes::new()
        .route("/submit/documentos", outside(get(papers).post(add.layer(room))))
        .route("/submit/documentos/{document}/retiro", outside(post(take_back)))
}

async fn papers(visitor: Visitor, Query(_): Query<Look>) -> Out<Response> {
    show(&visitor, Step::Papers, |view| {
        html! {
            div.stack {
                @for wanted in &view.requirements.documents { (paper(view, wanted)) }
                @if !view.scanner_configured {
                    p.muted { "Estos archivos no pasan por un antivirus. Sube solo los que conozcas." }
                }
                div.row {
                    (ui::main_btn(Step::Papers.beside(&view.requirements, 1), "Continuar"))
                    (ui::link_btn(Step::Papers.beside(&view.requirements, -1), "Atrás"))
                }
            }
        }
    })
}

fn paper(view: &PortalView, wanted: &Wanted) -> Html {
    let key = &wanted.document_key;
    let sent: Vec<_> = view
        .documents
        .iter()
        .filter(|file| file.requirement_key == *key && file.state != "removed")
        .collect();
    let room = wanted.max_files.saturating_sub(sent.iter().filter(|file| file.counts()).count());
    let busy = sent.iter().any(|file| matches!(file.state, "received" | "scanning"));
    let accept = Media::accept(&wanted.accepted_media_types);
    let title = format!("{key}-titulo");
    let label = if room > 1 { "Archivos" } else { "Archivo" };
    html! {
        section id=(key) aria-labelledby=(title) {
            h2 id=(title) { (wanted.label) @if !wanted.required { span.muted { " (opcional)" } } }
            @if !wanted.description.is_empty() { p { (wanted.description) } }
            @if !sent.is_empty() {
                ul.items id={ "recibidos-" (key) } data-poll=[busy.then_some("2000")] {
                    @for file in &sent { (kept_file(file)) }
                }
            }
            @if room > 0 {
                (files_form(Step::Papers.path(), Some(room), html! {
                    (ui::hidden("slot", key))
                    (ui::file("archivo", label, &accept).hint(rules(wanted)))
                    (ui::submit("Subir archivo"))
                    ul.items data-envios hidden {}
                }))
            } @else {
                p.muted { "Para cambiarlo, quita primero el archivo que subiste." }
            }
        }
    }
}

fn kept_file(file: &PortalFile) -> Html {
    let name = file.display_name.as_deref().unwrap_or("Archivo");
    let state = match file.state {
        "received" | "scanning" => ui::mark(Mark::Half, "Revisando el archivo"),
        "infected" => ui::mark(Mark::Stop, "Tiene un programa dañino"),
        _ => ui::mark(Mark::Full, "Recibido"),
    };
    html! {
        li {
            div {
                h3 { (name) }
                div.meta { span { (fmt::bytes(file.size_bytes)) } (state) }
                @if file.state == "infected" { p.error { (explain("DOCUMENT_INFECTED").unwrap_or_default()) } }
            }
            div.aside {
                form method="post" action=(format!("{}/{}/retiro", Step::Papers.path(), file.document_id)) {
                    (ui::hidden("_key", Key::random().as_str()))
                    button.btn.small type="submit" aria-label={ "Quitar " (name) } { "Quitar" }
                }
            }
        }
    }
}

/// Reads the file only after checking the session, so strangers cannot fill the memory.
async fn add(visitor: Visitor, request: Request) -> Out<Response> {
    let session = visitor.session()?;
    visitor.look()?;
    let on = |error: Error| error.on("archivo");
    let upload: Result<Upload, Fault> = Upload::from_request(request, &visitor.app).await;
    let upload = arrived(upload).map_err(on)?;
    let slot = Slug::new(upload.text("slot").unwrap_or_default());
    let slot = slot.map_err(|_| portal::not_requested())?;
    let file = Incoming::new(upload.file("archivo")?).map_err(on)?;
    let place = format!("{}#{slot}", Step::Papers.path());
    let view = receive(&visitor.app, &visitor.who, session, slot, &file, &upload.key).await;
    Ok(redirect_with(place, kept(&upload, view.map_err(on)?.title())))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Nothing);

async fn take_back(
    visitor: Visitor,
    Path(id): Path<String>,
    Form(key, _): Form<Nothing>,
) -> Out<Response> {
    withdraw(&visitor, visitor.session()?, &id, &key).await?;
    Ok(redirect_with(Step::Papers.path(), "Archivo quitado"))
}

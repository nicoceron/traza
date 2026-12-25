//! The door for the other company: opening its link, who asks and why, and the receipt.
//!
//! Whoever arrives has no account. Every refusal says the same, so trying links teaches nothing.

use http::StatusCode;
use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{At, Error, error::Kind, time, unchecked};
use traza_web::{
    Fault, Form, Html, Out, Page, Response, Routes, Shared, ToHtml,
    axum::{
        extract::Request,
        middleware::{Next, from_fn},
        response::IntoResponse,
        routing::{MethodRouter, get, post},
    },
    html, redirect, redirect_with,
    ui::{self, Section},
};

use super::{answer::Step, asked::terms, chart::chart, request::answer};
use crate::{
    portal::{self, PortalFile, PortalView},
    session::{self, Session},
    submission::Submission,
    visitor::{Visitor, forget, remember, scripted},
};

pub(super) const DOOR: &str = "/submit";

pub(super) fn routes() -> Routes {
    Routes::new()
        .route(DOOR, outside(get(door).post(enter)))
        .route("/submit/salida", outside(post(leave)))
}

/// An address for people without an account. When it refuses something it also says so in a page
/// of theirs, without the menu or the sign in of the workspace.
pub(super) fn outside(route: MethodRouter<Shared>) -> MethodRouter<Shared> {
    route.layer(from_fn(told_plainly))
}

async fn told_plainly(request: Request, next: Next) -> Response {
    // With the script, the form itself tells it.
    let scripted = scripted(request.headers());
    let back = Step::at(request.uri().path()).map_or(DOOR, Step::path);
    let response = next.run(request).await;
    match response.extensions().get() {
        Some(Fault(error)) if !scripted && error.status() < 500 => {
            failed(error, back).into_response()
        }
        _ => response,
    }
}

/// Moments an outsider reads carry their time zone.
pub(super) fn moment(at: At) -> String {
    format!("{}, hora de Colombia", time::moment(at))
}

/// Shows a page to whoever has an open session.
pub(super) fn visit(
    visitor: &Visitor,
    page: impl FnOnce(&PortalView, &str) -> Response,
) -> Out<Response> {
    let app = &visitor.app;
    let Some(session) = visitor.previous() else { return Ok(closed(OPEN_IT).into_response()) };
    let look = |tx: &Tx| portal::invitation(tx, session, visitor.antivirus());
    match app.db.read(&visitor.who, look) {
        Ok((view, sender)) => alive(visitor, page(&view, &sender)),
        Err(error) if error.kind() == Kind::Unauthorized => Ok(forget(app, failed(&error, DOOR))?),
        Err(error) => Err(error.into()),
    }
}

/// Answers, and gives the session more time if it is about to end while someone uses it.
pub(super) fn alive(visitor: &Visitor, reply: impl IntoResponse) -> Out<Response> {
    let (app, session) = (&visitor.app, visitor.session()?);
    Ok(match session::renew(app, &visitor.who, session)? {
        Some(until) => remember(app, reply, &Session { token: session.into(), until })?,
        None => reply.into_response(),
    })
}

async fn door(visitor: Visitor) -> Out<Response> {
    visit(&visitor, |view, sender| {
        let page = match &view.receipt {
            Some(receipt) => received(view, receipt, sender),
            None => welcome(view, sender),
        };
        page.into_response()
    })
}

fn plain(title: &str) -> Page {
    Page::new(title, Section::None)
        .plain()
        .script("submit.js")
        .description("Responde las preguntas y entrega los documentos que te pidieron.")
}

/// Hands the link over. The script fills it from the address, and a person can paste it.
fn key_form(shown: bool) -> Html {
    html! {
        form.fields method="post" action=(DOOR) data-native data-enlace hidden[!shown] {
            (ui::text("link", "Enlace que recibiste").hint("Pégalo completo, tal como te llegó."))
            (ui::submit("Abrir"))
        }
    }
}

const OPEN_IT: &str = "Entra con el enlace que te enviaron. Mientras siga vigente, encontrarás lo que habías guardado.";

/// Nobody has opened a link in this browser, or its session ended.
fn closed(why: &str) -> Page {
    plain("Abre tu formulario")
        .lead(why)
        .body(html! {
            (key_form(true))
            p.muted { "Esta página solo sirve para responder a una empresa que te pidió información. Si no tienes un enlace, pídeselo a quien te escribió." }
        })
}

/// What went wrong with something sent from the page at `back`.
fn failed(error: &Error, back: &str) -> Page {
    let title = match error.kind() {
        Kind::Unauthorized if error.detail("session").is_some() => return closed(error.message()),
        Kind::Unauthorized => return refused(error, None),
        Kind::Conflict => "Esto cambió mientras lo veías",
        _ => "Falta corregir algo",
    };
    plain(title).status(status(error)).lead(error.message()).body(html! {
        div.row { (ui::main_btn(back, "Volver al formulario")) }
    })
}

fn status(error: &Error) -> StatusCode {
    StatusCode::from_u16(error.status()).unwrap_or(StatusCode::BAD_REQUEST)
}

/// The link does not open. `other` is a different form still open in this browser.
fn refused(error: &Error, other: Option<&PortalView>) -> Page {
    plain("No se puede abrir")
        .status(status(error))
        .lead(error.message())
        .body(html! {
            @if let Some(view) = other {
                section {
                    @if view.receipt.is_some() {
                        p { "En este navegador ya respondiste «" (view.template_name) "»." }
                        div.row { (ui::main_btn(DOOR, "Ver el comprobante")) }
                    } @else {
                        p { "En este navegador tienes abierto «" (view.template_name) "»." }
                        div.row { (ui::main_btn(DOOR, "Seguir con ese formulario")) }
                    }
                }
            }
            section {
                p { "Si ya habías respondido, tu respuesta llegó y no tienes que hacer nada. Si no, pide un enlace nuevo a quien te lo envió." }
                (ui::more("Tengo otro enlace", key_form(true)))
            }
        })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Arrival {
    link: String,
}
unchecked!(Arrival);

/// The secret part of a link, also when someone pastes the whole message around it.
fn secret(link: &str) -> &str {
    let text = link.rsplit_once("request=").map_or(link, |(_, secret)| secret).trim();
    let end = text.find(|c: char| !c.is_ascii_alphanumeric() && !matches!(c, '-' | '_'));
    &text[..end.unwrap_or(text.len())]
}

async fn enter(visitor: Visitor, Form(_, form): Form<Arrival>) -> Out<Response> {
    let (app, who) = (&visitor.app, &visitor.who);
    let previous = visitor.previous();
    match session::exchange(app, who, secret(&form.link), previous) {
        Ok(session) => Ok(remember(app, redirect(DOOR), &session)?),
        Err(error) if error.status() < 500 => {
            let look = |session| {
                app.db.read(who, |tx| portal::look(tx, session, visitor.antivirus())).ok()
            };
            Ok(refused(&error, previous.and_then(look).as_ref()).into_response())
        }
        Err(error) => Err(error.into()),
    }
}

async fn leave(visitor: Visitor) -> Out<Response> {
    if let Some(session) = visitor.previous() {
        visitor.app.db.write(&visitor.who, |tx| session::close(tx, session))?;
    }
    Ok(forget(&visitor.app, redirect_with(DOOR, "Cerraste el formulario en este navegador"))?)
}

/// Ends the session on a shared computer. A printed page leaves all of it out.
pub(super) fn exit(why: impl ToHtml, text: &str) -> Html {
    html! {
        form.stack.tight method="post" action="/submit/salida" {
            p.muted { (why) }
            div { button.btn.small type="submit" { (text) } }
        }
    }
}

/// Only the script keeps what is written as it goes. Without it, each step keeps its own.
pub(super) fn saves_itself(how: &str) -> Html {
    html! {
        span.scripted { (how) " " }
        noscript { "Cada paso se guarda al tocar Continuar. " }
    }
}

fn welcome(view: &PortalView, sender: &str) -> Page {
    let asked = &view.requirements;
    let steps = Step::of(asked);
    let started = view.draft_version > 0 || view.documents.iter().any(PortalFile::counts);
    let first = steps.first().map_or(DOOR, |step| step.path());
    let body = html! {
        div.stack.narrow {
            section {
                h2 { "Quién pide y para qué" }
                p style="white-space:pre-line" { (view.purpose) }
            }
            section {
                h2 { "Hasta cuándo" }
                p { "Puedes responder hasta el " strong { (moment(view.expires_at)) } "." }
            }
            section {
                h2 { "Qué vas a necesitar" }
                @if !asked.documents.is_empty() {
                    ul { @for paper in &asked.documents {
                        li {
                            strong { (paper.label) } @if !paper.required { " (opcional)" }
                            @if !paper.description.is_empty() { br; (paper.description) }
                        }
                    } }
                }
                @if asked.request_ownership { p { "Los nombres de los dueños de la empresa y el porcentaje de cada uno." } }
                @if !asked.fields.is_empty() {
                    (ui::more("Ver las preguntas", html! {
                        ul { @for field in &asked.fields { li { (field.label) @if !field.required { " (opcional)" } } } }
                    }))
                }
            }
            (terms(&view.purpose_notice, &view.retention_notice))
            section {
                div.row { (ui::main_btn(first, if started { "Seguir donde ibas" } else { "Empezar" })) }
                p.muted { (saves_itself("Lo que escribas se guarda solo.")) "Puedes cerrar la página y volver con el mismo enlace." }
                p.muted { "Traza es el servicio con el que " (sender) " recibe estas respuestas. Solo su equipo puede verlas. Si no esperabas esta solicitud, confírmala por otro medio antes de responder." }
            }
            (key_form(false))
        }
    };
    plain(&view.template_name)
        .lead(html! {
            "Hola, " (view.recipient_name) ". " (sender) " te pide esta información de " (view.recipient_organization) "."
        })
        .body(body)
}

fn received(view: &PortalView, receipt: &Submission, sender: &str) -> Page {
    let body = html! {
        div.stack.narrow {
            section {
                (ui::facts([
                    ("Comprobante", html! { code { (receipt.receipt_id) } }),
                    ("Enviada", html! { (moment(receipt.submitted_at)) }),
                    ("Formulario", html! { (view.template_name) }),
                    ("Empresa", html! { (view.recipient_organization) }),
                    ("Firmó", html! { (receipt.signer_name) small { (receipt.signer_role) } }),
                ]))
                div.row { button.btn.main type="button" data-print { "Guardar o imprimir" } }
                noscript { p.muted { "Para guardarlo, imprime esta página desde el menú de tu navegador." } }
            }
            (summary(view, receipt))
            (exit("Si este equipo no es tuyo, cierra el comprobante antes de irte. Después no podrás volver a verlo.", "Cerrar el comprobante"))
            (key_form(false))
        }
    };
    plain("Respuesta enviada")
        .lead(html! {
            (sender) " ya puede verla. Guarda este comprobante ahora, porque el enlace no vuelve a abrir."
        })
        .body(body)
}

/// A copy of what was handed in, for whoever sent it.
fn summary(view: &PortalView, receipt: &Submission) -> Html {
    let asked = &view.requirements;
    let rows = asked.fields.iter().map(|field| {
        let value = receipt.values.get(&field.field_id).map_or("", |value| value.as_str());
        (field.label.to_string(), answer(field, value))
    });
    html! {
        @if !asked.fields.is_empty() { section { h2 { "Tus respuestas" } (ui::facts_lines(rows)) } }
        @if let Some(table) = &receipt.ownership {
            section {
                h2 { "Los dueños que declaraste" }
                @if let Some(day) = receipt.ownership_as_of { p.muted { "A la fecha del " (time::date(day)) "." } }
                (chart(table, &view.recipient_organization))
            }
        }
        @if !receipt.documents.is_empty() {
            section {
                h2 { "Tus documentos" }
                ul { @for file in &receipt.documents {
                    @let paper = asked.documents.iter().find(|paper| paper.document_key == file.requirement_key);
                    @let sent = view.documents.iter().find(|sent| sent.document_id == file.document_id);
                    li {
                        @if let Some(paper) = paper { strong { (paper.label) } br; }
                        @if let Some(name) = sent.and_then(|sent| sent.display_name.as_ref()) { (name) ", " }
                        (traza_kit::fmt::bytes(file.size_bytes))
                    }
                } }
            }
        }
        section { h2 { "Lo que firmaste" } blockquote { (view.attestation_text) } }
    }
}

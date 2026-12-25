//! What someone outside sees with the link of a report: who shares it, until when, and the
//! report. Nothing else of the workspace is reachable from here.

use http::{HeaderMap, StatusCode};
use serde::Deserialize;
use traza_kit::{At, Error, Result, time, unchecked};
use traza_web::{
    Form, Html, Out, Page, Path, Response, Routes,
    axum::response::IntoResponse,
    html, redirect, redirect_with,
    ui::{self, Section},
};

use super::file_name;
use crate::{
    issued::{self, FileKind, api::download},
    paper::html as setter,
    shares::{
        Kind,
        api::sealed,
        guest::{self, Session, SharedView, Visit},
        visitor::{Visitor, forget, remember},
    },
};

const DOOR: &str = "/shared";

pub(super) fn routes() -> Routes {
    Routes::new()
        .page(DOOR, door)
        .form(DOOR, enter)
        .form("/shared/salida", leave)
        .page("/shared/archivo/{kind}", file)
}

async fn door(visitor: Visitor) -> Out<Response> {
    let (app, who) = (&visitor.app, &visitor.who);
    let Some(session) = visitor.previous() else { return Ok(closed().into_response()) };
    let answer = look(&visitor, session).and_then(|page| {
        Ok(match guest::renew(app, who, session)? {
            Some(until) => remember(app, page, &Session { token: session.into(), until })?,
            None => page.into_response(),
        })
    });
    match answer {
        Err(error) if error.detail("session").is_some() => Ok(forget(app, closed())?),
        Err(error) if error.status() == 401 => Ok(forget(app, refused(&error, None))?),
        Err(error) if error.is("SHARE_ARTIFACT_INTEGRITY") => {
            Ok(refused(&error, None).into_response())
        }
        answer => Ok(answer?),
    }
}

/// What the open link shows, and the name of who shares it.
fn view(visitor: &Visitor, session: &str) -> Result<(SharedView, String)> {
    visitor.app.db.read(&visitor.who, |tx| {
        let visit = Visit::enter(tx, session)?;
        Ok((visit.view(), issued::issuer(&visit.tx, &visit.share.created_by)?))
    })
}

fn look(visitor: &Visitor, session: &str) -> Result<Page> {
    let (view, issuer) = view(visitor, session)?;
    let readable = view.artifacts.iter().any(|file| file.kind == Kind::Html);
    let article = if readable {
        let copy = guest::open(&visitor.app, &visitor.who, session, Kind::Html)?;
        setter::stored(&copy.bytes)
    } else {
        None
    };
    Ok(shown(&view, &issuer, article))
}

/// The report itself when it can be read here, or its files.
fn shown(view: &SharedView, issuer: &str, article: Option<Html>) -> Page {
    let intro = html! {
        strong { (issuer) } " te comparte este informe. Puedes abrirlo hasta el " strong { (moment(view.expires_at)) } "."
    };
    let has = |kind| view.artifacts.iter().any(|file| file.kind == kind);
    // A session that ended answers with a page, which `download` would save as a file.
    let actions = html! {
        @if has(Kind::Pdf) { a.btn.main href="/shared/archivo/pdf" target="_self" { "Descargar PDF" } }
        @if has(Kind::Html) { a.btn href="/shared/archivo/pagina" target="_self" { "Descargar como página web" } }
    };
    let leave = html! {
        section {
            form.stack.tight method="post" action="/shared/salida" {
                p.muted { "Si este equipo no es tuyo, cierra el informe antes de irte. Con el mismo enlace lo puedes abrir de nuevo." }
                div { button.btn.small type="submit" { "Cerrar el informe" } }
            }
        }
    };
    let page = plain(&view.title);
    match article {
        Some(article) => page.no_heading().style(setter::STYLE).body(html! {
            div.head { p.lead { (intro) } div.row.actions { (actions) } }
            (article)
            (leave)
            (key_form(false))
        }),
        None => page.lead(intro).actions(actions).body(html! {
            div.stack.narrow {
                @if view.derivative.is_some() {
                    p { "Es una copia con partes cubiertas. No reemplaza el informe original." }
                }
                p { "El informe viene en el archivo. Traza revisa que sea el mismo que se compartió cada vez que lo descargas." }
                (leave)
            }
            (key_form(false))
        }),
    }
}

/// Moments an outsider reads carry their time zone.
fn moment(at: At) -> String {
    format!("{}, hora de Colombia", time::moment(at))
}

fn plain(title: &str) -> Page {
    Page::new(title, Section::None)
        .plain()
        .script("shared.js")
        .description("Un informe que una empresa compartió contigo.")
}

/// Hands the link over. The script fills it from the address, and a person can paste it.
fn key_form(shown: bool) -> Html {
    html! {
        form.fields method="post" action=(DOOR) data-native data-enlace hidden[!shown] {
            (ui::text("link", "Enlace que recibiste").hint("Pégalo completo, tal como te llegó."))
            (ui::submit("Abrir el informe"))
        }
    }
}

/// Nobody has opened a link in this browser, or its session ended.
fn closed() -> Page {
    plain("Abre tu informe")
        .lead("Entra con el enlace que te enviaron. Si ya lo tenías abierto, por seguridad se cierra solo cuando dejas de usarlo.")
        .body(html! {
            (key_form(true))
            p.muted { "Esta página solo sirve para leer un informe que una empresa compartió contigo. Si no tienes un enlace, pídeselo a quien te escribió." }
        })
}

/// The link does not open. `other` is a different report still open in this browser.
fn refused(error: &Error, other: Option<&SharedView>) -> Page {
    plain("No se puede abrir")
        .status(StatusCode::from_u16(error.status()).unwrap_or(StatusCode::UNAUTHORIZED))
        .lead(error.message())
        .body(html! {
            @if let Some(view) = other {
                section {
                    p { "En este navegador tienes abierto «" (view.title) "»." }
                    div.row { (ui::main_btn(DOOR, "Seguir con ese informe")) }
                }
            }
            section {
                p { "Pide un enlace nuevo a quien te lo envió." }
                (ui::more("Tengo otro enlace", key_form(true)))
            }
        })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Arrival {
    #[serde(default)]
    link: String,
}
unchecked!(Arrival);

/// The secret part of a link, also when someone pastes the whole message around it.
fn secret(link: &str) -> &str {
    let text = link.rsplit_once("share=").map_or(link, |(_, secret)| secret).trim();
    let end = text.find(|c: char| !c.is_ascii_alphanumeric() && !matches!(c, '-' | '_'));
    &text[..end.unwrap_or(text.len())]
}

async fn enter(visitor: Visitor, Form(_, form): Form<Arrival>) -> Out<Response> {
    let (app, who) = (&visitor.app, &visitor.who);
    let previous = visitor.previous();
    match guest::exchange(app, who, secret(&form.link), previous) {
        Ok((_, session)) => Ok(remember(app, redirect(DOOR), &session)?),
        Err(error) if error.status() < 500 => {
            let other = previous.and_then(|session| view(&visitor, session).ok());
            Ok(refused(&error, other.as_ref().map(|(view, _)| view)).into_response())
        }
        Err(error) => Err(error.into()),
    }
}

async fn leave(visitor: Visitor) -> Out<Response> {
    if let Some(session) = visitor.previous() {
        visitor.app.db.write(&visitor.who, |tx| guest::close(tx, session))?;
    }
    Ok(forget(&visitor.app, redirect_with(DOOR, "Cerraste el informe en este navegador"))?)
}

async fn file(visitor: Visitor, headers: HeaderMap, Path(kind): Path<String>) -> Out<Response> {
    let kind = match kind.as_str() {
        "pdf" => Kind::Pdf,
        "pagina" => Kind::Html,
        _ => return Err(Error::missing("NOT_FOUND", "Este enlace no incluye ese archivo.").into()),
    };
    let Some(session) = visitor.previous() else { return Ok(redirect(DOOR)) };
    let opened = view(&visitor, session)
        .and_then(|(view, _)| Ok((view, guest::open(&visitor.app, &visitor.who, session, kind)?)));
    match opened {
        Ok((view, copy)) => {
            let covered = view.derivative.is_some();
            let name = file_name(covered, &view.title, view.case_revision, FileKind::from(kind));
            Ok(sealed(download(copy, &name, &headers)))
        }
        // The door says what happened and how to open the report again.
        Err(error) if error.status() == 401 => Ok(redirect(DOOR)),
        Err(error) => Err(error.into()),
    }
}

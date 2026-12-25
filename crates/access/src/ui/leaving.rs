//! Where somebody asks to erase a whole workspace, and the proof that anybody with its link
//! reads afterwards.

use chrono::TimeDelta;
use http::header;
use serde::Deserialize;
use traza_db::Actor;
use traza_kit::{At, Error, Kind, Result, Str, time, unchecked};
use traza_web::{
    App, Caller, Form, Html, Obstacle, Out, Page, Query, Response, Routes, Shared, Via,
    axum::{extract::State, response::IntoResponse},
    html, redirect_with,
    ui::{self, Section, Tone},
};

use super::{is_token, once};
use crate::{
    leaving::{self, DAYS, HERE, Leaving, day, receipt},
    operator::operator,
    plan::term::{self, Basis},
    sells,
};

const ASK: &str = "/ajustes/espacio/borrar";
const STOP: &str = "/ajustes/espacio/detener";
const RECEIPT: &str = "/comprobante";
const FILE: &str = "/comprobante/archivo";

pub(super) fn routes() -> Routes {
    Routes::new().form(ASK, ask).form(STOP, stop).page(RECEIPT, proof).page(FILE, file)
}

/// How a whole workspace is erased, for the page where it is also downloaded.
pub async fn erasing(caller: &Caller) -> Result<Html> {
    let body = body(caller).await?;
    Ok(html! { section id="borrar" { h2 { "Borrar todo" } (body) } })
}

async fn body(caller: &Caller) -> Result<Html> {
    if caller.cfg.local() {
        let folder = caller.cfg.data.display().to_string();
        return Ok(html! {
            p { "Todo lo que Traza guarda está en una carpeta de este computador. Para borrarlo, cierra Traza y borra esa carpeta." }
            (once("Carpeta de Traza", &folder, "Copiar la ruta"))
        });
    }
    let tenant = caller.read(|tx| Ok(tx.tenant()?.to_owned()))?;
    if !leaving::can_leave(caller, &tenant) {
        return Ok(html! {
            p { "Este es el espacio de la propia instalación. Para borrarlo, quien la opera apaga Traza y borra su carpeta de datos." }
        });
    }
    let manages = caller.can("membership:manage");
    let found = caller.read(|tx| {
        let found = leaving::waiting(tx, &tenant)?;
        found.map(|one| Ok((leaving::who(tx, &tenant, &one.asked_by)?, one))).transpose()
    })?;
    if let Some((who, one)) = found {
        return waits(caller, &one, &who, manages, STOP);
    }
    if !manages {
        return Ok(html! {
            (gist(&caller.viewer.workspace))
            (ui::note(Tone::Info, "", "Solo quien administra el espacio puede pedirlo."))
        });
    }
    match leaving::obstacles(caller, &tenant, false).await {
        Ok(found) if found.is_empty() => {}
        Ok(found) => return Ok(html! { (gist(&caller.viewer.workspace)) (first(&found)) }),
        Err(error) if error.kind() == Kind::Unavailable => {
            return Ok(html! {
                (gist(&caller.viewer.workspace))
                (ui::note(Tone::Warn, "", "Ahora no se puede consultar la suscripción. Intenta de nuevo en unos minutos."))
            });
        }
        Err(error) => return Err(error),
    }
    let last = At::now() + TimeDelta::days(DAYS);
    let best = caller.read(|tx| term::best(tx, &tenant))?;
    let paid = best.filter(|term| term.basis != Basis::Trial).map(|term| term.until());
    Ok(html! {
        (gist(&caller.viewer.workspace))
        @if let Some(until) = paid.filter(|until| *until > last) {
            p { "El plan está pagado hasta el " (day(until)) ". Los días que quedan después del borrado se pierden." }
        }
        div.row { (ui::button_dialog("borrar-espacio", "Borrar el espacio", "danger")) }
        (ui::dialog("borrar-espacio", "Borrar el espacio", typed(ASK, &caller.viewer.workspace, html! {
            p {
                "El " strong { (day(last)) } " se borra todo y no se puede recuperar. Hasta ese día pueden detenerlo."
            }
        })))
    })
}

/// What it means, before anybody asks for it.
fn gist(workspace: &str) -> Html {
    html! {
        p {
            "Se borra todo lo que guarda " (workspace) ", con sus documentos, sus informes, su historial y el acceso de todas las personas."
        }
        p {
            "Primero pasan siete días en los que todo funciona igual, por si alguien cambia de opinión. Al final queda un comprobante que se abre con un enlace, sin cuenta."
        }
    }
}

/// What has to be solved first, and where.
fn first(found: &[Obstacle]) -> Html {
    ui::note(
        Tone::Warn,
        "Antes hay que resolver esto",
        html! {
            ul { @for one in found { li { (one.text) " " a href=(one.href) { (one.action) } } } }
        },
    )
}

/// The form that asks for the name of the workspace, so that nobody erases another one.
pub(super) fn typed(action: &str, workspace: &str, about: Html) -> Html {
    ui::form(
        action,
        html! {
            (about)
            (ui::text("name", &format!("Escribe «{workspace}» para confirmar")).max(200))
            div.row { button.btn.danger type="submit" { "Pedir el borrado" } }
        },
    )
}

/// A workspace with its days counted.
pub(super) fn waits(
    app: &App,
    leaving: &Leaving,
    who: &str,
    manages: bool,
    stop: &str,
) -> Result<Html> {
    let link = if manages { Some(leaving.link(app)?) } else { None };
    Ok(html! {
        p {
            strong { "Se borra el " (day(leaving.due)) "." } " " (who) " lo pidió el "
            (time::moment(leaving.asked_at)) "."
            @if leaving.open { " Hasta ese día todo funciona igual." }
        }
        @if let Some(link) = link {
            (ui::form(stop, html! { div.row { button.btn.main type="submit" { "Detener el borrado" } } }))
            p { "Guarda este enlace fuera de Traza. Cuando ya no quede nada, abre el comprobante." }
            (once("Enlace del comprobante", &link, "Copiar el enlace"))
        } @else {
            p { "Si necesitas algo de lo que está aquí, pídelo antes a quien administra el espacio." }
        }
    })
}

/// The name of a workspace, written again by whoever asks to erase it.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Typed {
    pub name: Str<1, 200>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Nothing {}
unchecked!(Typed, Nothing);

/// Erasing everything is for a person who is looking at the page, never for a program.
fn person(caller: &Caller) -> Result<()> {
    caller.require("membership:manage")?;
    if caller.viewer.via == Via::Bearer {
        return Err(Error::forbidden("PERSON_REQUIRED", "Esto lo hace una persona desde Traza."));
    }
    Ok(())
}

async fn ask(caller: Caller, Form(_, form): Form<Typed>) -> Out<Response> {
    person(&caller)?;
    let tenant = caller.read(|tx| Ok(tx.tenant()?.to_owned()))?;
    if let Some(one) = leaving::obstacles(&caller, &tenant, true).await?.into_iter().next() {
        return Err(Error::conflict("WORKSPACE_NOT_READY", one.text).into());
    }
    caller.write(|tx| {
        tx.require("membership:manage")?;
        leaving::ask(&caller, tx, &tenant, &form.name)
    })?;
    let last = day(At::now() + TimeDelta::days(DAYS));
    Ok(redirect_with(HERE, format!("Listo. Todo se borra el {last}.")))
}

async fn stop(caller: Caller, _: Form<Nothing>) -> Out<Response> {
    person(&caller)?;
    caller.write(|tx| {
        tx.require("membership:manage")?;
        leaving::stop(&caller, tx, tx.tenant()?)
    })?;
    Ok(redirect_with(HERE, "Listo. El espacio ya no se borra."))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    enlace: Option<String>,
}
unchecked!(Asked);

fn unknown() -> Error {
    Error::missing(
        "RECEIPT_NOT_FOUND",
        "Este enlace no abre ningún comprobante. Puede estar incompleto, o el borrado se detuvo.",
    )
}

/// What a link opens: how long a workspace has left, or the proof that nothing is left of it.
enum Found {
    Waiting(String, At),
    Gone(receipt::Receipt),
}

fn find(app: &App, asked: &Asked) -> Result<(String, Found)> {
    let token = asked.enlace.as_deref().filter(|text| is_token(text)).ok_or_else(unknown)?;
    let found = app.db.read(&Actor::public("receipt"), |tx| {
        if let Some(receipt) = receipt::open(tx, token)? {
            return Ok(Some(Found::Gone(receipt)));
        }
        Ok(receipt::pending(tx, token)?.map(|(name, due)| Found::Waiting(name, due)))
    })?;
    Ok((token.to_owned(), found.ok_or_else(unknown)?))
}

async fn proof(State(app): State<Shared>, Query(asked): Query<Asked>) -> Out<Page> {
    let (token, found) = find(&app, &asked)?;
    let page = |title: String| Page::new(title, Section::None);
    let receipt = match found {
        Found::Waiting(name, due) if due > At::now() => {
            return Ok(page(format!("{name} se borra el {}", day(due)))
                .lead("Guarda esta dirección. Desde ese día muestra el comprobante."));
        }
        Found::Waiting(name, _) => {
            return Ok(page(format!("{name} se está borrando"))
                .lead("Vuelve a abrir esta dirección en unos minutos."));
        }
        Found::Gone(receipt) => receipt,
    };
    Ok(page("Comprobante de borrado".into())
        .lead(format!("Número {}", receipt.number))
        .actions(html! {
            button.btn type="button" data-print { "Imprimir o guardar en PDF" }
            a.btn href=(format!("{FILE}?enlace={token}")) data-file { "Descargar como texto" }
        })
        .body(html! {
            article.stack.sections.narrow {
                (ui::facts_lines(receipt.lines.iter().map(|(name, value)| (name, html! { (value) }))))
                (left(&app))
                section {
                    h2 { "Cómo comprobarlo" }
                    p { "Quien opera Traza conserva este número y esta huella SHA-256 del texto que puedes descargar, sin saber de quién son." }
                    p { code { (receipt.digest()) } }
                }
            }
        }))
}

/// What stays after a workspace is gone. Nobody should find out later.
fn left(app: &App) -> Html {
    html! {
        section {
            h2 { "Lo que queda" }
            ul {
                li { "Este comprobante, cifrado con una clave que solo está en su enlace." }
                @if sells(app) {
                    li { "Una marca que no dice quién eres, para que la prueba gratis sea una vez por persona." }
                    li { "Si hubo pagos, sus recibos, que guarda Polar." }
                }
                li { "Lo que alguien ya había descargado, copiado o recibido por correo." }
            }
            @if let Some(operator) = operator(app) {
                p {
                    "Si tienes una pregunta, escribe a "
                    a href=(format!("mailto:{}?subject=Borrado%20Traza", operator.support)) { (operator.support) }
                    " con el número del comprobante."
                }
            }
        }
    }
}

async fn file(State(app): State<Shared>, Query(asked): Query<Asked>) -> Out<Response> {
    let (_, Found::Gone(receipt)) = find(&app, &asked)? else { return Err(unknown().into()) };
    let name = format!("attachment; filename=\"comprobante-traza-{}.txt\"", receipt.number);
    let headers = [
        (header::CONTENT_TYPE, "text/plain; charset=utf-8".to_owned()),
        (header::CONTENT_DISPOSITION, name),
    ];
    Ok((headers, receipt.file()).into_response())
}

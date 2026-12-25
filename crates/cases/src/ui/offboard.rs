//! Closing the workspace, after saying exactly what ends and what stays.

use serde::Deserialize;
use traza_kit::{Error, Str, fmt, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Response, Routes, html, redirect_with,
    ui::{self, Section, Tone},
};

use crate::{
    lifecycle::Reason,
    offboard::{self, CloseWorkspace, Impact},
};

const ADDRESS: &str = "/lifecycle/cerrar";

pub(super) fn routes() -> Routes {
    Routes::new().page(ADDRESS, ask).form(ADDRESS, close).form("/lifecycle/reabrir", reopen)
}

async fn ask(caller: Caller) -> Out<Page> {
    let (closed, impact) = caller.read(|tx| Ok((offboard::closed(tx)?, offboard::impact(tx)?)))?;
    if closed {
        return Ok(done(&caller));
    }
    let tenant = caller.read(|tx| Ok(tx.tenant()?.to_owned()))?;
    let first = traza_access::renewing(&caller, &tenant, false).await?;
    Ok(page("Cerrar el espacio")
        .lead(html! { "Nadie podrá volver a entrar a " strong { (caller.viewer.workspace) } " ni abrir sus casos, que quedan guardados." })
        .body(html! {
            div.cols { (ends(&caller, &impact)) }
            section.narrow {
                h2 { "Confirma el cierre" }
                @if let Some(first) = first {
                    (ui::note(Tone::Warn, "", html! { (first.text) " " a href=(first.href) { (first.action) } }))
                } @else {
                    (ui::form(ADDRESS, html! {
                        (ui::text("name", &format!("Escribe «{}» para confirmar", caller.viewer.workspace)).max(200))
                        (ui::textarea("reason", "Por qué lo cierras").min(10).max(2000))
                        div.row { button.btn.danger type="submit" { "Cerrar el espacio" } }
                    }))
                }
            }
        }))
}

fn page(title: &str) -> Page {
    Page::new(title, Section::Settings).crumb("/lifecycle", "Conservación")
}

fn ends(caller: &Caller, impact: &Impact) -> Html {
    let lines = [
        (impact.people, "persona pierde el acceso", "personas pierden el acceso"),
        (impact.sessions, "sesión abierta se cierra", "sesiones abiertas se cierran"),
        (impact.clients, "clave de acceso deja de servir", "claves de acceso dejan de servir"),
        (impact.invitations, "invitación se anula", "invitaciones se anulan"),
        (impact.links, "enlace compartido deja de abrir", "enlaces compartidos dejan de abrir"),
        (impact.drafts, "texto sin guardar se borra", "textos sin guardar se borran"),
    ];
    html! {
        section {
            h2 { "Lo que termina" }
            ul {
                @for (count, one, many) in lines.into_iter().filter(|line| line.0 > 0) {
                    li { (fmt::count(count, one, many)) }
                }
                li { "Todos los casos dejan de verse" }
            }
        }
        section {
            h2 { "Lo que queda" }
            ul {
                li { "Los casos, sus documentos y el historial se conservan según su fecha y sus órdenes." }
                li { "Lo que alguien ya descargó o copió no se puede recuperar." }
                li { "Cerrar no borra nada. Antes puedes " a href="/ajustes/espacio" { "descargar o borrar todo" } "." }
                @if caller.cfg.local() { li { "En este computador lo puedes volver a abrir." } }
                @else { li { "Para volver a abrirlo hay que escribirle a soporte." } }
            }
        }
    }
}

/// The closed workspace. Whoever closed it sees this once, and on their own computer always.
fn done(caller: &Caller) -> Page {
    page("El espacio está cerrado")
        .lead("Nadie puede abrir sus casos. Todo sigue guardado según la fecha y las órdenes de cada uno.")
        .body(html! {
            @if caller.cfg.local() {
                section.narrow {
                    h2 { "Volver a abrirlo" }
                    p { "Los casos vuelven a verse como estaban. Las claves, las invitaciones y los enlaces que se anularon siguen anulados." }
                    (ui::form("/lifecycle/reabrir", html! {
                        (ui::textarea("reason", "Por qué lo vuelves a abrir").min(10).max(2000))
                        (ui::submit("Volver a abrir el espacio"))
                    }))
                }
            } @else {
                (ui::note(Tone::Info, "", html! {
                    "Tu sesión también terminó. Lo que ya habías descargado sigue en tu equipo. Para volver a abrir el espacio, o para borrarlo, "
                    @if let Some(address) = traza_access::contact(caller) {
                        "escribe a " a href=(format!("mailto:{address}")) { (address) } "."
                    } @else { "habla con quien opera Traza." }
                }))
            }
        })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Close {
    name: Str<1, 200>,
    reason: Reason,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reopen {
    reason: Reason,
}
unchecked!(Close, Reopen);

/// Answers with a page, because the session that asked for it no longer exists.
async fn close(caller: Caller, Form(key, form): Form<Close>) -> Out<Page> {
    let typed = traza_kit::text::fold(&form.name);
    if typed != traza_kit::text::fold(&caller.viewer.workspace) {
        return Err(Error::validation(Some("name".into()), "WORKSPACE_NAME_MISMATCH").into());
    }
    offboard::settled(&caller).await?;
    caller.write(|tx| {
        let tenant = Str::new(tx.tenant()?).map_err(Error::internal)?;
        let body = CloseWorkspace { confirm_tenant_id: tenant, reason: form.reason };
        offboard::close(tx, &body, &key)
    })?;
    Ok(done(&caller))
}

async fn reopen(caller: Caller, Form(key, form): Form<Reopen>) -> Out<Response> {
    if !caller.cfg.local() {
        return Err(
            Error::missing("NOT_FOUND", "Esa página no existe o cambió de dirección.").into()
        );
    }
    caller.write(|tx| offboard::reopen(tx, &form.reason, &key))?;
    Ok(redirect_with("/cases", "El espacio está abierto de nuevo"))
}

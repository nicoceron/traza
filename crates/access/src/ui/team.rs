//! Who works in this space and what each person can do.

use http::{HeaderMap, HeaderValue, header};
use serde::Deserialize;
use traza_kit::{Error, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Response, Routes, Via, html, on_paper, redirect_with,
    ui::{self, Choice, Mark, Tone},
};

use super::{
    Entrance,
    invites::{self, waiting},
    settings,
};
use crate::{
    api::arrive,
    local::{OWNER, PERSONA},
    login,
    members::{Member, Role},
    session::Jar,
    team::{self, Mate},
    workspace::{self, Rename},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/team", list)
        .form("/team/usar", act_as)
        .form("/team/espacio", rename)
        .form("/team/espacios", switch)
        .keeps(&["/team"])
}

async fn list(caller: Caller) -> Out<Page> {
    let entrance = Entrance::of(&caller);
    let manages = caller.can("membership:manage");
    let (mates, pending, places) = caller.read(|tx| {
        let pending = if manages && entrance == Entrance::Account {
            invites::pending(tx)?
        } else {
            Vec::new()
        };
        Ok((team::everyone(tx)?, pending, login::other_places(tx)?))
    })?;
    let (active, gone): (Vec<_>, Vec<_>) = mates.into_iter().partition(|mate| mate.active);
    let show = |mate: &Mate| entry(&caller, entrance, mate);
    Ok(settings("Equipo")
        .lead("Quién trabaja en este espacio y qué puede hacer cada persona.")
        .actions(html! { @if manages { (invite_button(entrance)) } })
        .body(html! {
            @let (paper, people) = (on_paper(), active.len());
            @let who = html! {
                section {
                    h2 { "Personas con acceso" }
                    ul.items { @for mate in &active { (show(mate)) } }
                    @if let Some(text) = hint(entrance, people, manages).filter(|_| !paper) { p.muted { (text) } }
                }
                @if !pending.is_empty() { (waiting(&caller, &pending)) }
                @if (manages || paper) && !gone.is_empty() {
                    (ui::more("Personas sin acceso", html! { ul.items { @for mate in &gone { (show(mate)) } } }))
                }
            };
            @if paper { (who) }
            @else { div.split { div.stack { (who) } aside.stack { (about(&caller, manages, &places)) } } }
        }))
}

fn invite_button(entrance: Entrance) -> Html {
    if entrance == Entrance::Account {
        ui::main_btn("/team/invitar", "Invitar a alguien")
    } else {
        ui::main_btn("/team/agregar", "Agregar a alguien")
    }
}

/// What to know about the list, when there is something to say.
fn hint(entrance: Entrance, people: usize, manages: bool) -> Option<&'static str> {
    Some(match (entrance, people) {
        (Entrance::Computer, 1) if manages => {
            "Por ahora estás tú. Agrega a las personas que comparten este computador para que cada cosa quede con el nombre de quien la hizo."
        }
        (Entrance::Computer, 2..) => {
            "Este computador no pide contraseña. Al cambiar de persona, lo que hagas queda con ese nombre."
        }
        (Entrance::Link, 1) if manages => {
            "Por ahora estás tú. Agrega a alguien y mándale su enlace para entrar."
        }
        (Entrance::Account, 1) if manages => {
            "Por ahora estás tú. Aprobar un caso necesita a otra persona, así que invita al menos a una con rol de revisión."
        }
        _ => return None,
    })
}

/// What someone can do, in words that people use.
pub(crate) fn can(mate: &Mate) -> (&'static str, &'static str) {
    match mate.role {
        Some(role) => (role.label(), role.explain()),
        None => ("Control total", "Hace todo, también aprobar casos y administrar la instalación."),
    }
}

fn entry(caller: &Caller, entrance: Entrance, mate: &Mate) -> Html {
    let paper = on_paper();
    let me = mate.id == caller.viewer.principal && !paper;
    let manages = caller.can("membership:manage");
    let (label, explain) = can(mate);
    let email = mate.email.as_ref().filter(|email| (manages || paper) && **email != mate.name);
    html! {
        li {
            div {
                h3 {
                    @if manages || me { a href=(format!("/team/personas/{}", mate.id)) { (mate.name) } }
                    @else { (mate.name) }
                }
                p { @if mate.active { (label) ". " (explain) } @else { "Su rol era " (label) "." } }
                @if email.is_some() || mate.pays {
                    div.meta {
                        @if let Some(email) = email { span { (email) } }
                        @if mate.pays { span { "Paga la suscripción" } }
                    }
                }
            }
            div.aside {
                @if me { (ui::mark(Mark::Full, "Eres tú")) }
                @else if entrance == Entrance::Computer && mate.active && !paper { (use_as(mate)) }
            }
        }
    }
}

/// Changes who is using this computer.
fn use_as(mate: &Mate) -> Html {
    ui::form(
        "/team/usar",
        html! {
            (ui::hidden("persona", &mate.id))
            button.btn.small type="submit" { "Usar como " (mate.name) }
        },
    )
}

fn about(caller: &Caller, manages: bool, places: &[(Member, String)]) -> Html {
    let name = &caller.viewer.workspace;
    html! {
        section {
            h2 { "El espacio" }
            p { strong { (name) } }
            @if manages {
                (ui::more("Cambiar el nombre", ui::form("/team/espacio", html! {
                    (ui::text("name", "Nombre del espacio").value(name).max(120))
                    div.row { button.btn type="submit" { "Guardar el nombre" } }
                })))
            }
        }
        @if !places.is_empty() {
            section {
                h2 { "Tus otros espacios" }
                @for (place, name) in places {
                    (ui::form("/team/espacios", html! {
                        (ui::hidden("espacio", &place.tenant_id))
                        button.btn.small type="submit" { "Pasar a " (name) }
                    }))
                }
            }
        }
        @if caller.can("service_account:manage") {
            section {
                h2 { "Otros sistemas" }
                p { "Un programa entra con su propia clave y no con la cuenta de alguien." }
                p { a href="/integrations" { "Ver las claves de acceso" } }
            }
        }
        @if caller.can("organization:create") && login::accounts(caller) {
            section {
                h2 { "Otras organizaciones" }
                p { "Prepara un espacio aparte e invita a quien lo va a administrar." }
                p { a href="/team/organizaciones" { "Preparar un espacio" } }
            }
        }
    }
}

/// The roles with what each one can do.
pub(super) fn role_choices() -> Vec<Choice> {
    Role::ALL
        .iter()
        .map(|role| Choice::new(role.as_str(), role.label()).hint(role.explain()))
        .collect()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ActAs {
    persona: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Switch {
    espacio: String,
}
unchecked!(ActAs, Switch);

/// Chooses who is using this computer. It is not a credential: whoever sits here already has
/// everything, and choosing only decides whose name their work carries.
async fn act_as(caller: Caller, Form(_, form): Form<ActAs>) -> Out<Response> {
    if caller.viewer.via != Via::Local {
        return Err(Error::conflict(
            "PERSONA_UNAVAILABLE",
            "En esta instalación cada persona entra con su propio acceso.",
        )
        .into());
    }
    let mate = caller.read(|tx| team::mate(tx, &form.persona))?;
    if !mate.active {
        return Err(crate::members::missing().into());
    }
    let seconds = if mate.id == OWNER { 0 } else { 31_536_000 };
    let cookie =
        format!("{PERSONA}={}; Path=/; Max-Age={seconds}; HttpOnly; SameSite=Lax", mate.id);
    let mut response = redirect_with("/team", format!("Ahora usas Traza como {}", mate.name));
    let cookie = HeaderValue::from_str(&cookie).map_err(Error::internal)?;
    response.headers_mut().append(header::SET_COOKIE, cookie);
    Ok(response)
}

async fn rename(caller: Caller, Form(_, form): Form<Rename>) -> Out<Response> {
    caller.write(|tx| workspace::rename(tx, &form.name))?;
    Ok(redirect_with("/team", "Nombre del espacio guardado"))
}

async fn switch(caller: Caller, headers: HeaderMap, Form(_, form): Form<Switch>) -> Out<Response> {
    let token = Jar::Session.read(&caller.cfg.origin, &headers);
    let arrival = caller.write(|tx| login::switch(tx, token.as_deref(), &form.espacio))?;
    Ok(arrive(&caller.app, arrival))
}

/// Said before anything that signs someone out.
pub(super) fn consequence(text: &str) -> Html {
    ui::note(Tone::Warn, "", text)
}

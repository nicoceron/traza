//! One person of the team: their role, their name, their way in and what changed.

use serde::Deserialize;
use traza_db::{AuditEvent, Names};
use traza_kit::{At, Str, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes,
    axum::response::IntoResponse,
    html, redirect, redirect_with,
    ui::{self, Tone},
};

use super::{
    Entrance, once, settings,
    team::{can, consequence, role_choices},
};
use crate::{
    local::OWNER,
    members::Role,
    team::{self, Change, Mate},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/team/agregar", new)
        .form("/team/personas", add)
        .page("/team/personas/{id}", show)
        .form("/team/personas/{id}/rol", set_role)
        .form("/team/personas/{id}/acceso", set_access)
        .form("/team/personas/{id}/nombre", set_name)
        .form("/team/personas/{id}/enlace", link)
}

async fn show(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let me = id == caller.viewer.principal;
    let manages = caller.can("membership:manage");
    let (mate, history) = caller.read(|tx| {
        let mate = team::mate(tx, &id)?;
        let events =
            if manages || me { tx.history("identity", &id, None, 20)?.items } else { Vec::new() };
        Ok((mate, (events, tx.names()?)))
    })?;
    // Whoever owns the installation or can do more than the viewer is out of their reach.
    let reachable = manages && mate.id != OWNER && (mate.role.is_some() || caller.can("*"));
    let made = handed_out(Entrance::of(&caller));
    let entrance = match Entrance::of(&caller) {
        // Someone without an account of the provider needs a link, also where others have one.
        Entrance::Account if !mate.member => Entrance::Link,
        entrance => entrance,
    };
    let linked = entrance == Entrance::Link && !mate.member && (reachable || me && manages);
    let (label, explain) = can(&mate);
    let page = settings(mate.name.as_str()).crumb("/team", "Equipo").lead(html! {
        @if mate.active { (label) ". " (explain) } @else { "Ya no tiene acceso a este espacio." }
    });
    if !manages && !me {
        return Ok(page);
    }
    Ok(page.body(html! {
        div.split {
            div.stack {
                @if reachable && mate.active {
                    @if mate.pays { (payer()) } @else { (role_form(&mate, me, entrance, made)) }
                }
                @if mate.active { (name_form(&mate, me)) }
                @if linked && mate.active { (link_form(&mate, me)) }
                @if reachable && !mate.pays { (access_form(&mate, me, entrance, made)) }
                @if mate.id == OWNER { (owner(me)) }
            }
            aside.stack {
                @if manages && let Some(email) = &mate.email {
                    section { h2 { "Correo" } p { (email) } }
                }
                (past(&entries(&history.0, &history.1, &mate)))
            }
        }
    }))
}

fn owner(me: bool) -> Html {
    let text = if me {
        "Esta instalación es tuya. Siempre conservas todo el acceso."
    } else {
        "Es la persona dueña de esta instalación. Siempre conserva todo el acceso."
    };
    ui::note(Tone::Info, "", text)
}

fn payer() -> Html {
    ui::note(
        Tone::Info,
        "",
        "Paga la suscripción, así que conserva el rol de administración mientras el espacio exista.",
    )
}

fn role_form(mate: &Mate, me: bool, entrance: Entrance, made: &str) -> Html {
    let current = mate.role.map_or("", Role::as_str);
    html! {
        section {
            h2 { "Rol" }
            (ui::form(&format!("/team/personas/{}/rol", mate.id), html! {
                (ui::hidden("seen", &mate.seen))
                @if mate.role.is_none() { p { "Hoy tiene control total. Con cualquiera de estos roles podrá hacer menos." } }
                (ui::radios("role", "Qué puede hacer", &role_choices(), current))
                (role_ends(mate, me, entrance, made))
                (ui::submit("Guardar el rol"))
            }))
        }
    }
}

/// What stops working with a new role, for whoever is about to save it.
fn role_ends(mate: &Mate, me: bool, entrance: Entrance, made: &str) -> Html {
    let sessions = match (entrance, me) {
        (Entrance::Computer, true) => "Es tu propio rol. El cambio vale desde ahora.",
        (Entrance::Computer, false) => "",
        (Entrance::Link, true) => {
            "Si cambias tu propio rol, sales de Traza y necesitas otro enlace para volver."
        }
        (Entrance::Link, false) => {
            "Al guardar se cierran sus sesiones y necesita otro enlace para volver."
        }
        (Entrance::Account, true) => {
            "Si cambias tu propio rol, sales de Traza y vuelves a entrar con el nuevo."
        }
        (Entrance::Account, false) => {
            "Al guardar se cierran sus sesiones y vuelve a entrar con el rol nuevo."
        }
    };
    let (stops, did) = if me { ("dejas", "creaste") } else { ("deja", "creó") };
    let mut text = sessions.to_owned();
    if mate.administers() {
        text += &format!(" Si {stops} de administrar, dejan de funcionar {made} que {did}.");
    }
    html! {
        @if me { (consequence(&text)) } @else if !text.is_empty() { p.muted { (text.trim()) } }
    }
}

/// Ways in that someone who manages people may have given to others.
fn handed_out(entrance: Entrance) -> &'static str {
    match entrance {
        Entrance::Computer => "las claves",
        Entrance::Link => "las claves y los enlaces",
        Entrance::Account => "las claves y las invitaciones",
    }
}

fn name_form(mate: &Mate, me: bool) -> Html {
    let (title, hint) = if me {
        ("Tu nombre", "Acompaña lo que haces, también lo que ya hiciste.")
    } else {
        ("Nombre", "Acompaña lo que hace, también lo que ya hizo.")
    };
    html! {
        section {
            h2 { (title) }
            (ui::form(&format!("/team/personas/{}/nombre", mate.id), html! {
                (ui::text("name", "Cómo aparece en Traza").value(&mate.name).max(120).hint(hint))
                div.row { button.btn type="submit" { "Guardar el nombre" } }
            }))
        }
    }
}

fn link_form(mate: &Mate, me: bool) -> Html {
    html! {
        section {
            h2 { "Enlace para entrar" }
            p {
                @if me { "Para entrar en otro equipo. " }
                "Quien abra el enlace entra como " (mate.name) ". Sirve una sola vez y dura 24 horas. Si había otro sin usar, deja de servir."
            }
            (ui::form(&format!("/team/personas/{}/enlace", mate.id), html! {
                div.row { button.btn type="submit" { "Crear un enlace" } }
            }))
        }
    }
}

fn access_form(mate: &Mate, me: bool, entrance: Entrance, made: &str) -> Html {
    let action = format!("/team/personas/{}/acceso", mate.id);
    let sessions = match (entrance, me) {
        (Entrance::Computer, _) => "",
        (_, true) => "se cierran tus sesiones y ",
        (_, false) => "se cierran sus sesiones y ",
    };
    let (did, work) = if me {
        ("creaste", "Tu trabajo y tu nombre")
    } else {
        ("creó", "Su trabajo y su nombre")
    };
    let fields = |active: bool| {
        html! { (ui::hidden("seen", &mate.seen)) (ui::hidden("active", active)) }
    };
    html! {
        section {
            h2 { "Acceso" }
            @if mate.active {
                p {
                    "Al quitar el acceso " (sessions) "dejan de funcionar " (made) " que " (did) ". "
                    (work) " en el historial se quedan."
                }
                (ui::button_dialog("quitar", "Quitar el acceso", "danger"))
                (ui::dialog("quitar", &format!("Quitar el acceso a {}", mate.name), ui::form(&action, html! {
                    @if me { (consequence("Dejas de poder entrar desde ahora. Alguien más tendrá que devolverte el acceso.")) }
                    @else { p { "Deja de poder entrar desde ahora. Puedes devolverle el acceso cuando quieras." } }
                    (fields(false))
                    div.row { button.btn.danger type="submit" { "Quitar el acceso" } }
                })))
            } @else {
                p {
                    "Vuelve con el mismo rol y el mismo nombre en el historial."
                    @if mate.administers() { " También vuelven a funcionar las claves que creó y nadie revocó." }
                }
                (ui::form(&action, html! { (fields(true)) (ui::submit("Devolver el acceso")) }))
            }
        }
    }
}

fn past(entries: &[(At, Html, Option<Html>)]) -> Html {
    html! {
        section {
            h2 { "Historial" }
            @if entries.is_empty() { p.muted { "Todavía no hay cambios." } }
            @else { (ui::history(entries)) }
        }
    }
}

fn entries(events: &[AuditEvent], names: &Names, mate: &Mate) -> Vec<(At, Html, Option<Html>)> {
    events
        .iter()
        .filter_map(|item| {
            let own = item.principal_id == mate.id;
            let who = html! { "Por " (names.of(&item.principal_id)) };
            let title = sentence(item)?;
            Some((item.created_at, html! { (title) }, (!own).then_some(who)))
        })
        .collect()
}

/// What an event means to someone reading the page. The rest of the events are about records
/// that have a page of their own.
fn sentence(item: &AuditEvent) -> Option<String> {
    let about = &item.event.metadata;
    let role = about.get("role").or_else(|| about.get("roles")?.get(0));
    let role = role.and_then(|role| Role::parse(role.as_str()?)).map(Role::label);
    let active = about.get("active").and_then(serde_json::Value::as_bool);
    Some(match item.event.event_type.as_str() {
        "identity_session_created" => "Entró".into(),
        "identity_session_revoked" => "Cerró la sesión".into(),
        "identity_entry_link_created" => "Recibió un enlace para entrar".into(),
        "identity_entry_link_used" => "Usó su enlace".into(),
        "identity_person_renamed" => "Cambió su nombre".into(),
        "identity_person_added" => format!("Empezó con rol {}", role?),
        "identity_person_changed" | "identity_membership_changed" => match (active, role) {
            (Some(false), _) => "Quedó sin acceso".into(),
            (_, Some(role)) => format!("Quedó con acceso y rol {role}"),
            _ => "Quedó con acceso".into(),
        },
        _ => return None,
    })
}

async fn new(caller: Caller) -> Out<Response> {
    caller.require("membership:manage")?;
    let (lead, button) = match Entrance::of(&caller) {
        Entrance::Computer => {
            ("Para que cada cosa quede con el nombre de quien la hizo.", "Agregar")
        }
        Entrance::Link => {
            ("Recibes un enlace para mandarle, y con él entra.", "Agregar y crear su enlace")
        }
        Entrance::Account => return Ok(redirect("/team/invitar")),
    };
    let page = settings("Agregar a alguien").crumb("/team", "Equipo").lead(lead).body(ui::form(
        "/team/personas",
        html! {
            (ui::text("name", "Nombre").max(120).hint("Como lo reconoce el equipo."))
            (ui::radios("role", "Qué puede hacer", &role_choices(), Role::Viewer.as_str()))
            (ui::submit(button))
        },
    ));
    Ok(page.into_response())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Add {
    name: Str<1, 120>,
    role: Role,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SetRole {
    seen: String,
    role: Role,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SetAccess {
    seen: String,
    active: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SetName {
    name: Str<1, 120>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Add, SetRole, SetAccess, SetName, Nothing);

async fn add(caller: Caller, Form(key, form): Form<Add>) -> Out<Response> {
    match Entrance::of(&caller) {
        Entrance::Computer => {
            caller.write(|tx| team::add(tx, &form.name, form.role, &key))?;
            Ok(redirect_with("/team", format!("Agregaste a {}", form.name)))
        }
        Entrance::Link => {
            let (mate, path) = caller.write(|tx| {
                let id = team::add(tx, &form.name, form.role, &key)?;
                team::entry_link(tx, &id)
            })?;
            Ok(ready(&caller, &mate, &path).into_response())
        }
        Entrance::Account => Err(team::by_invitation().into()),
    }
}

async fn link(caller: Caller, Path(id): Path<String>, _: Form<Nothing>) -> Out<Page> {
    let (mate, path) = caller.write(|tx| team::entry_link(tx, &id))?;
    Ok(ready(&caller, &mate, &path))
}

/// The only time a link can be seen.
fn ready(caller: &Caller, mate: &Mate, path: &str) -> Page {
    settings(format!("Enlace para {}", mate.name))
        .crumb("/team", "Equipo")
        .lead("Mándaselo solo a esa persona. Quien lo abra primero entra con su nombre.")
        .body(html! {
            div.stack {
                (once("Enlace para entrar", &caller.cfg.link(path), "Copiar el enlace"))
                p.muted { "Sirve una sola vez y dura 24 horas. Por seguridad no se vuelve a mostrar. Si se pierde, crea otro." }
                div.row { (ui::btn("/team", "Volver a Equipo")) }
            }
        })
}

fn back_to(id: &str) -> String {
    format!("/team/personas/{id}")
}

async fn set_role(
    caller: Caller,
    Path(id): Path<String>,
    Form(_, form): Form<SetRole>,
) -> Out<Response> {
    let change = Change { role: Some(form.role), active: None, seen: form.seen };
    let mate = caller.write(|tx| team::change(tx, &id, &change))?;
    let role = form.role.label();
    Ok(redirect_with(back_to(&id), format!("{} tiene ahora el rol {role}", mate.name)))
}

async fn set_access(
    caller: Caller,
    Path(id): Path<String>,
    Form(_, form): Form<SetAccess>,
) -> Out<Response> {
    let change = Change { role: None, active: Some(form.active), seen: form.seen };
    let mate = caller.write(|tx| team::change(tx, &id, &change))?;
    let did = if form.active { "vuelve a tener acceso" } else { "ya no tiene acceso" };
    Ok(redirect_with(back_to(&id), format!("{} {did}", mate.name)))
}

async fn set_name(
    caller: Caller,
    Path(id): Path<String>,
    Form(_, form): Form<SetName>,
) -> Out<Response> {
    caller.write(|tx| team::rename(tx, &id, &form.name))?;
    Ok(redirect_with(back_to(&id), "Nombre guardado"))
}

//! Invitations, for the installations where people have their own account. They travel by email
//! when this one sends mail, and otherwise in a link that the person who invites passes on.

use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{Error, Result, time, unchecked};
use traza_mail::{Last, State, mailer};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, axum::response::IntoResponse, html,
    redirect, redirect_with, ui,
};

use super::{once, settings, team::role_choices};
use crate::{
    invites::{self, Invite, InviteMember, Invited},
    login,
    members::{Email, Role},
    oidc::Provider,
    team,
    workspace::{self, Onboard},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/team/invitar", new)
        .form("/team/invitaciones", create)
        .form("/team/invitaciones/{id}/reemplazar", replace)
        .form("/team/invitaciones/{id}/retirar", withdraw)
        .page("/team/organizaciones", prepare)
        .form("/team/organizaciones", onboard)
}

/// An invitation that nobody has used yet, and what came of its letter.
pub(super) type Waiting = (Invite, Option<Last>);

pub(super) fn pending(tx: &Tx) -> Result<Vec<Waiting>> {
    let mut all = Vec::new();
    for invite in invites::pending(tx)? {
        let letter = traza_mail::about(tx, &invite.invite_id)?;
        all.push((invite, letter));
    }
    Ok(all)
}

/// Invitations that nobody has used yet, for the team page.
pub(super) fn waiting(caller: &Caller, pending: &[Waiting]) -> Html {
    // An invitation can always be withdrawn. A new link needs a workspace that can save.
    let renews = !caller.viewer.suspended;
    let mails = renews && mailer(caller).is_some();
    html! {
        section {
            h2 { "Invitaciones sin usar" }
            ul.items { @for (invite, letter) in pending { (entry(invite, letter.as_ref(), renews, mails)) } }
            @for (invite, _) in pending { (dialogs(invite)) }
        }
    }
}

/// What came of the letter of an invitation.
fn travelled(letter: &Last) -> String {
    let trouble = letter.trouble.map(|trouble| trouble.label()).unwrap_or_default();
    match letter.state {
        State::Sent => format!("El correo salió el {}", time::moment(letter.at)),
        State::Waiting if trouble.is_empty() => "El correo está por salir".into(),
        State::Waiting => format!("El correo no ha salido. {trouble} Traza lo intenta otra vez."),
        State::Failed => format!("El correo no salió. {trouble}"),
    }
}

fn entry(invite: &Invite, letter: Option<&Last>, renews: bool, mails: bool) -> Html {
    let id = &invite.invite_id;
    html! {
        li {
            div {
                h3 { (invite.email) }
                p { (invite.role.label()) ". " (invite.role.explain()) }
                div.meta {
                    @if let Some(letter) = letter { span { (travelled(letter)) } }
                    span { "Vence el " (time::moment(invite.expires_at)) }
                }
            }
            div.aside {
                div.row {
                    @if mails {
                        (ui::form(&format!("/team/invitaciones/{id}/reemplazar"), html! {
                            (ui::hidden("correo", true))
                            button.btn.small type="submit" { "Mandar otra vez" }
                        }))
                    }
                    @if renews { (ui::button_dialog(&format!("enlace-{id}"), "Nuevo enlace", "small")) }
                    (ui::button_dialog(&format!("retirar-{id}"), "Retirar", "small danger"))
                }
            }
        }
    }
}

fn dialogs(invite: &Invite) -> Html {
    let (id, email) = (&invite.invite_id, &invite.email);
    let action = |what: &str| format!("/team/invitaciones/{id}/{what}");
    html! {
        (ui::dialog(&format!("enlace-{id}"), "Crear un enlace nuevo", ui::form(&action("reemplazar"), html! {
            p { "El enlace que tiene " (email) " deja de servir y recibes otro para mandarle." }
            (ui::submit("Crear un enlace nuevo"))
        })))
        (ui::dialog(&format!("retirar-{id}"), "Retirar la invitación", ui::form(&action("retirar"), html! {
            p { (email) " ya no podrá entrar con ese enlace. Puedes volver a invitar a ese correo." }
            div.row { button.btn.danger type="submit" { "Retirar la invitación" } }
        })))
    }
}

/// How long an invitation can wait.
fn terms() -> Vec<ui::Choice> {
    ui::choices([("24", "1 día"), ("72", "3 días"), ("168", "7 días")])
}

async fn new(caller: Caller) -> Out<Response> {
    caller.require("membership:manage")?;
    // Without accounts people are added by name.
    if !login::accounts(&caller) {
        return Ok(redirect("/team/agregar"));
    }
    let mails = mailer(&caller).is_some();
    let (lead, hint, button) = match caller.find::<Provider>().filter(|_| !mails) {
        Some(provider) => (
            "Recibes un enlace para mandarle. Traza no envía correos.",
            format!("El de la cuenta de {} con la que va a entrar.", provider.name()),
            "Crear la invitación",
        ),
        None => (
            "Le llega un correo con un botón para entrar.",
            "Con ese correo va a entrar.".to_owned(),
            "Mandar la invitación",
        ),
    };
    let page = settings("Invitar a alguien").crumb("/team", "Equipo").lead(lead).body(ui::form(
        "/team/invitaciones",
        html! {
            (ui::email("email", "Correo").max(254).autocomplete("off").hint(hint))
            (ui::radios("role", "Qué puede hacer", &role_choices(), Role::Viewer.as_str()))
            (ui::select("expires_in_hours", "La invitación dura", terms()).value(72))
            (ui::submit(button))
        },
    ));
    Ok(page.into_response())
}

async fn create(caller: Caller, Form(_, form): Form<InviteMember>) -> Out<Response> {
    login::with_accounts(&caller)?;
    let invited = caller.write(|tx| {
        let known =
            |mate: &team::Mate| mate.active && mate.email.as_deref() == Some(form.email.as_str());
        if let Some(mate) = team::everyone(tx)?.iter().find(|mate| known(mate)) {
            let message = format!("{} ya está en el equipo con ese correo.", mate.name);
            return Err(Error::conflict("MEMBER_ALREADY_ACTIVE", message).on("email"));
        }
        invites::mail(tx, &caller, invites::create(tx, &form)?)
    })?;
    Ok(sent(&caller, &invited))
}

fn sent(caller: &Caller, invited: &Invited) -> Response {
    if invited.invite.mailed {
        return on_its_way("/team", invited);
    }
    let lost = "Si se pierde, crea uno nuevo desde Equipo.";
    ready(caller, invited, lost, ui::btn("/team/invitar", "Invitar a otra persona")).into_response()
}

fn on_its_way(page: &str, invited: &Invited) -> Response {
    redirect_with(page, format!("Le mandamos la invitación a {}", invited.invite.email))
}

/// The only time the link of an invitation can be seen.
fn ready(caller: &Caller, invited: &Invited, lost: &str, more: Html) -> Page {
    let invite = &invited.invite;
    let link = caller.cfg.link(&format!("/entrar?invitacion={}", invited.token));
    settings("Invitación creada")
        .crumb("/team", "Equipo")
        .lead(format!("Mándale este enlace a {}. Solo funciona con ese correo.", invite.email))
        .body(html! {
            div.stack {
                (once("Enlace de la invitación", &link, "Copiar el enlace"))
                (ui::facts([
                    ("Rol", html! { (invite.role.label()) }),
                    ("Vence", html! { (time::moment(invite.expires_at)) }),
                ]))
                p.muted { "Por seguridad el enlace no se vuelve a mostrar. " (lost) }
                div.row { (more) (ui::link_btn("/team", "Volver a Equipo")) }
            }
        })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Replace {
    /// The new link goes by email and is not shown.
    #[serde(default)]
    correo: bool,
}
unchecked!(Nothing, Replace);

async fn replace(
    caller: Caller,
    Path(id): Path<String>,
    Form(_, form): Form<Replace>,
) -> Out<Response> {
    let invited = caller.write(|tx| {
        let invited = invites::replace(tx, &id)?;
        if form.correo { invites::mail(tx, &caller, invited) } else { Ok(invited) }
    })?;
    Ok(sent(&caller, &invited))
}

async fn withdraw(caller: Caller, Path(id): Path<String>, _: Form<Nothing>) -> Out<Response> {
    let invite = caller.write(|tx| invites::revoke(tx, &id))?;
    Ok(redirect_with("/team", format!("Retiraste la invitación de {}", invite.email)))
}

async fn prepare(caller: Caller) -> Out<Page> {
    caller.require("organization:create")?;
    if !login::accounts(&caller) {
        return Err(Error::missing("NOT_FOUND", "Esta instalación tiene un solo espacio.").into());
    }
    Ok(settings("Preparar un espacio para otra organización")
        .crumb("/team", "Equipo")
        .lead("Queda separado de este. Desde aquí nadie podrá ver lo que hagan en él.")
        .body(ui::form("/team/organizaciones", html! {
            (ui::text("tenant_id", "Identificador de la organización").max(63).pattern("[a-z][a-z0-9\\-]{2,62}")
                .placeholder("papeles-del-llano")
                .hint("Letras minúsculas, números y guiones, empezando por una letra. No se puede cambiar."))
            (ui::email("email", "Correo de quien la va a administrar").max(254).autocomplete("off"))
            (ui::check("replace_pending", "Ya le mandé una invitación y se perdió", false,
                Some("El enlace anterior deja de servir y recibes otro para el mismo correo.")))
            (ui::submit("Preparar el espacio"))
        })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Prepare {
    tenant_id: String,
    email: Email,
    #[serde(default)]
    replace_pending: bool,
}
unchecked!(Prepare);

impl Prepare {
    fn order(self) -> Result<Onboard> {
        use traza_kit::Check;
        let administrator =
            InviteMember { email: self.email, role: Role::Admin, expires_in_hours: 72 };
        let order = Onboard {
            tenant_id: self.tenant_id,
            administrator,
            replace_pending: self.replace_pending,
        };
        order.check()?;
        Ok(order)
    }
}

async fn onboard(caller: Caller, Form(_, form): Form<Prepare>) -> Out<Response> {
    login::with_accounts(&caller)?;
    let order = form.order()?;
    let invited = caller.write(|tx| invites::mail(tx, &caller, workspace::onboard(tx, &order)?))?;
    if invited.invite.mailed {
        return Ok(on_its_way("/team/organizaciones", &invited));
    }
    let lost = "Si se pierde, prepara el espacio otra vez con el mismo identificador y marca que ya mandaste la invitación.";
    let more = ui::btn("/team/organizaciones", "Preparar otro espacio");
    Ok(ready(&caller, &invited, lost, more).into_response())
}

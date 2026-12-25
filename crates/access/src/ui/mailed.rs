//! Entering with a link that arrives by email: asking for it, and opening it.

use http::HeaderMap;
use serde::Deserialize;
use traza_db::Actor;
use traza_kit::{Error, Kind, Result, Str, unchecked};
use traza_web::{
    Form, Html, Out, Page, Response, Routes, Shared, Viewer,
    axum::extract::State,
    html, redirect,
    ui::{self, Field, Section, Tone},
};

use super::{BEGIN, is_token, sells, towards};
use crate::{
    api::{arrive, trace},
    invites,
    login::{Arrival, Motive, Start, safe_back},
    mailed::{self, MINUTES},
    members::Email,
    session::Jar,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/entrar/correo", again)
        .form("/entrar/correo", ask)
        .form("/entrar/correo/abrir", open)
        .form("/entrar/aceptar", accept)
}

/// The answer to asking for a link has no address of its own.
async fn again() -> Response {
    redirect("/entrar")
}

/// What someone who asks for a link was about to do.
#[derive(Default, Clone, Copy)]
pub(super) struct Purpose<'a> {
    pub back: Option<&'a str>,
    pub signup: bool,
    pub invite: Option<&'a str>,
}

impl Purpose<'_> {
    fn fields(&self) -> Html {
        html! {
            @if let Some(back) = self.back { (ui::hidden("volver", back)) }
            @if self.signup { (ui::hidden("crear", true)) }
            @if let Some(invite) = self.invite { (ui::hidden("invitacion", invite)) }
        }
    }
}

/// The field for an address and the button that sends a link to it.
pub(super) fn field(label: &str, main: bool, purpose: Purpose<'_>) -> Html {
    ui::form(
        "/entrar/correo",
        html! {
            (ui::email("correo", label).max(254)
                .hint(format!("Te llega un enlace que sirve una vez y vence en {MINUTES} minutos.")))
            (purpose.fields())
            @if main { (ui::submit("Mandarme un enlace")) }
            @else { div.row { button.btn type="submit" { "Mandarme un enlace" } } }
        },
    )
}

/// The button alone, for an address that is already known.
pub(super) fn button(text: &str, email: Option<&str>, purpose: Purpose<'_>) -> Html {
    ui::form(
        "/entrar/correo",
        html! {
            @if let Some(email) = email { (ui::hidden("correo", email)) }
            (purpose.fields())
            div.row { button.btn type="submit" { (text) } }
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ask {
    correo: Option<Email>,
    invitacion: Option<String>,
    volver: Option<String>,
    #[serde(default)]
    crear: bool,
}
unchecked!(Ask);

async fn ask(State(app): State<Shared>, Form(_, form): Form<Ask>) -> Out<Page> {
    let back = form.volver.as_deref().and_then(|text| safe_back(&app.cfg.origin, text));
    let email = match (&form.invitacion, form.correo) {
        // An invitation says whose mailbox has to prove itself.
        (Some(token), _) => {
            let seen = app.db.read(&Actor::public(&trace()), |tx| invites::preview(tx, token))?;
            Email::new(&seen.invite.email).map_err(|code| Error::validation(None, code))?
        }
        (None, Some(email)) => email,
        (None, None) => {
            return Err(Error::validation(Some("correo".into()), "EMAIL_INVALID").into());
        }
    };
    let start = Start {
        invite: form.invitacion.clone(),
        tenant: None,
        signup: form.crear,
        back: back.clone(),
    };
    mailed::ask(&app, &email, start, &trace())?;
    let purpose =
        Purpose { back: back.as_deref(), signup: form.crear, invite: form.invitacion.as_deref() };
    Ok(sent(&app, &email, purpose))
}

fn sent(app: &Shared, email: &Email, purpose: Purpose<'_>) -> Page {
    let known = sells(app) || purpose.invite.is_some();
    let lead = if known {
        format!("Te mandamos un enlace a {email}. Sirve una sola vez y vence en {MINUTES} minutos.")
    } else {
        format!(
            "Si {email} tiene acceso a Traza, le llega un enlace en un momento. Sirve una sola vez y vence en {MINUTES} minutos."
        )
    };
    let door = towards(if purpose.signup { BEGIN } else { "/entrar" }, purpose.back);
    Page::new("Revisa tu correo", Section::None).plain().lead(lead).body(html! {
        div.stack.narrow {
            p { "Si no lo ves, mira en el correo no deseado. Puedes abrirlo en este dispositivo o en otro." }
            div.row {
                (button("Mandar otro enlace", Some(email.as_str()).filter(|_| purpose.invite.is_none()), purpose))
                @if purpose.invite.is_none() { (ui::link_btn(&door, "Escribir otro correo")) }
            }
        }
    })
}

fn unreadable() -> Error {
    Error::unauthorized("LINK_UNREADABLE", Motive::Unreadable.label())
}

/// How the team will see someone who comes in for the first time.
pub(super) fn name() -> Field {
    ui::text("name", "Tu nombre")
        .max(120)
        .autocomplete("name")
        .hint("Aparece junto a lo que hagas. Lo ve tu equipo.")
}

/// Asks before using a link up, because some mail programs open the links of a letter to check
/// them. It also says whose session it is going to open.
pub(super) fn opening(app: &Shared, token: Option<&str>, inside: Option<&Viewer>) -> Result<Page> {
    let token = token.ok_or_else(unreadable)?;
    let seen = app.db.read(&Actor::public(&trace()), |tx| mailed::preview(tx, token))?;
    let other = inside.filter(|viewer| viewer.email.as_ref() != Some(&seen.email));
    Ok(Page::new("Entrar a Traza", Section::None)
        .plain()
        .lead(format!("Vas a entrar como {}. La sesión dura 8 horas en este navegador.", seen.email))
        .body(html! {
            div.stack.narrow {
                @if let Some(viewer) = other {
                    (ui::note(Tone::Info, "", format!("Ahora estás dentro como {}. Al continuar se cierra esa sesión.", viewer.name)))
                }
                (ui::form("/entrar/correo/abrir", html! {
                    (ui::hidden("enlace", token))
                    @if seen.invited { (name()) }
                    (ui::submit("Entrar"))
                }))
                p.muted { "Si no pediste este enlace, cierra esta página." }
            }
        }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Use {
    enlace: String,
    name: Option<Str<1, 120>>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Accept {
    invitacion: String,
    name: Str<1, 120>,
}
unchecked!(Use, Accept);

async fn open(
    State(app): State<Shared>,
    headers: HeaderMap,
    Form(_, form): Form<Use>,
) -> Out<Response> {
    let earlier = Jar::Session.read(&app.cfg.origin, &headers);
    let opened = app.db.write(&Actor::public(&trace()), |tx| {
        if !is_token(&form.enlace) {
            return Err(unreadable());
        }
        mailed::enter(tx, &form.enlace, form.name.as_ref(), earlier.as_deref())
    });
    settled(&app, opened)
}

async fn accept(
    State(app): State<Shared>,
    headers: HeaderMap,
    Form(_, form): Form<Accept>,
) -> Out<Response> {
    let earlier = Jar::Session.read(&app.cfg.origin, &headers);
    let opened = app.db.write(&Actor::public(&trace()), |tx| {
        mailed::accept(tx, &form.invitacion, &form.name, earlier.as_deref())
    });
    settled(&app, opened)
}

fn settled(app: &Shared, opened: Result<Arrival>) -> Out<Response> {
    match opened {
        Ok(arrival) => Ok(arrive(app, arrival)),
        Err(error) if error.kind() == Kind::Unauthorized => {
            Ok(redirect(format!("/entrar?motivo={}", Motive::of(&error))))
        }
        Err(error) => Err(error.into()),
    }
}

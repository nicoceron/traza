//! The door of Traza: with an account of the provider, a link that arrives by email, an
//! invitation or a one-time link.

use http::{HeaderMap, HeaderValue, header};
use serde::Deserialize;
use traza_db::Actor;
use traza_kit::{Check, Error, Kind, Result, Rule, rule, time, unchecked};
use traza_mail::mailer;
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, Shared, Via, Viewer,
    axum::{extract::State, response::IntoResponse},
    forms_to, html, redirect, redirect_with,
    ui::{self, Section, Tone},
    viewer,
};

use super::{
    BEGIN, is_token,
    mailed::{self, Purpose},
    sells, token_in, towards,
};
use crate::{
    api::{arrive, leave, trace},
    invites, link,
    login::{self, Arrival, Motive, Start, safe_back},
    oidc::Provider,
    plan::plans,
    session::{self, Door, Jar},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/entrar", door)
        .form("/entrar", depart)
        .form("/entrar/enlace", enter)
        .page("/salir", leaving)
        .form("/salir", close)
        .form("/salir/todas", close_all)
}

/// What brought someone to the door. Messaging apps add parameters of their own to the links
/// people send, so the ones that this page does not know are ignored.
#[derive(Default, Deserialize)]
struct Asked {
    volver: Option<String>,
    motivo: Option<String>,
    invitacion: Option<String>,
    enlace: Option<String>,
    /// A link that arrived by email.
    correo: Option<String>,
    /// Whoever comes to open a workspace.
    crear: Option<String>,
}
unchecked!(Asked);

impl Asked {
    /// Whether it carries a link that someone may use although they are already in.
    fn link(&self) -> bool {
        self.invitacion.is_some() || self.enlace.is_some() || self.correo.is_some()
    }
}

async fn door(State(app): State<Shared>, Query(asked): Query<Asked>) -> Out<Response> {
    let back = asked.volver.as_deref().and_then(|text| safe_back(&app.cfg.origin, text));
    let inside = viewer();
    let here = inside.as_ref().is_some_and(|viewer| viewer.via == Via::Local);
    let motive = asked.motivo.as_deref().and_then(Motive::parse);
    if here || inside.is_some() && motive.is_none() && !asked.link() {
        return Ok(redirect(back.unwrap_or_else(|| "/".into())));
    }
    let back = back.as_deref();
    let provider = app.find::<Provider>();
    let page = if let Some(text) = &asked.enlace {
        entry(&app, token_in(text), back, inside.as_ref())
    } else if let Some(text) = &asked.correo {
        mailed::opening(&app, token_in(text), inside.as_ref())
    } else if let Some(text) = asked.invitacion.as_ref().filter(|_| login::accounts(&app)) {
        invitation(&app, token_in(text), back)
    } else if asked.crear.is_some() && motive.is_none() && sells(&app) {
        Ok(sign_up(&app, back))
    } else {
        Ok(front(&app, motive, back))
    };
    let page = match page {
        Err(error) if error.kind() == Kind::Unauthorized => {
            front(&app, Some(Motive::of(&error)), back)
        }
        page => page?,
    };
    // Without scripts the browser itself follows the form to the provider.
    Ok(match provider {
        Some(provider) => forms_to(page.into_response(), &provider.site()),
        None => page.into_response(),
    })
}

fn plain(title: impl Into<String>) -> Page {
    Page::new(title, Section::None).plain()
}

fn front(app: &Shared, motive: Option<Motive>, back: Option<&str>) -> Page {
    let provider = app.find::<Provider>();
    let mails = mailer(app).is_some();
    let lead = match (provider, mails) {
        (Some(provider), true) => format!(
            "Usa tu cuenta de {} o pide un enlace a tu correo. Traza no te pide contraseña.",
            provider.name()
        ),
        (Some(provider), false) => format!(
            "Usa tu cuenta de {}. Traza recibe tu nombre y tu correo, nunca tu contraseña.",
            provider.name()
        ),
        (None, true) => "Pide un enlace a tu correo. Traza no usa contraseñas.".into(),
        (None, false) => "Aquí se entra con un enlace personal que sirve una sola vez.".into(),
    };
    plain("Entrar a Traza")
        .lead(lead)
        .description("Entra al espacio de trabajo de tu equipo en Traza.")
        .body(html! {
            div.stack.narrow {
                @if let Some(motive) = motive { (ui::note(Tone::Warn, "", motive.label())) }
                @else if back.is_some_and(|back| back != "/") { (ui::note(Tone::Info, "", "Entra para abrir esa página.")) }
                @if let Some(provider) = provider {
                    (go(provider, None, back, &format!("Entrar con {}", provider.name())))
                }
                @if mails { (mailed::field("Tu correo", provider.is_none(), Purpose { back, ..Purpose::default() })) }
                @if provider.is_some() || mails {
                    @if sells(app) { (newcomers(back)) }
                    (ui::more("Tengo el enlace de una invitación", paste("invitacion", "Enlace de tu invitación", back, html! {
                        div.row { button.btn type="submit" { "Ver la invitación" } }
                    })))
                } @else {
                    (paste("enlace", "Tu enlace", back, ui::submit("Continuar")))
                    p.muted {
                        "Si no tienes uno, pídelo a quien administra esta instalación. Lo crea en la página Equipo o en el computador donde corre Traza."
                    }
                }
            }
        })
}

/// The button that leaves for the provider.
fn go(provider: &Provider, invite: Option<&str>, back: Option<&str>, text: &str) -> Html {
    html! {
        div.stack.tight {
            (ui::form("/entrar", html! {
                @if let Some(invite) = invite { (ui::hidden("invitacion", invite)) }
                @if let Some(back) = back { (ui::hidden("volver", back)) }
                (ui::submit(text))
            }))
            p.muted { "Vas a la página de " (provider.name()) " y vuelves aquí." }
        }
    }
}

fn newcomers(back: Option<&str>) -> Html {
    let (trial, days) = plans().trial();
    html! {
        section {
            h2 { "Si tu equipo todavía no usa Traza" }
            p { "Pruebas el plan " (trial.name) " " (days) " días sin dar una tarjeta. Después eliges un plan, o sigues leyendo lo que guardaste." }
            div.row {
                (ui::btn(&towards(BEGIN, back), "Crear un espacio"))
                (ui::link_btn("/planes", "Ver los planes"))
            }
        }
    }
}

/// Where someone who does not use Traza yet begins.
fn sign_up(app: &Shared, back: Option<&str>) -> Page {
    let (trial, days) = plans().trial();
    let provider = app.find::<Provider>();
    let purpose = Purpose { back, signup: true, invite: None };
    plain(format!("Prueba Traza {days} días"))
        .lead(format!(
            "Tienes el plan {} completo y no pedimos tarjeta. Al terminar eliges un plan, o sigues leyendo lo que guardaste.",
            trial.name
        ))
        .description(format!("Prueba Traza {days} días con el plan {}, sin tarjeta.", trial.name))
        .body(html! {
            div.stack.narrow {
                @if let Some(provider) = provider {
                    (ui::form("/entrar", html! {
                        (ui::hidden("crear", true))
                        @if let Some(back) = back { (ui::hidden("volver", back)) }
                        (ui::submit(&format!("Crear un espacio con {}", provider.name())))
                    }))
                }
                @if mailer(app).is_some() {
                    (mailed::field("Tu correo de trabajo", provider.is_none(), purpose))
                }
                div.row {
                    (ui::link_btn(&towards("/entrar", back), "Ya tengo un espacio"))
                    (ui::link_btn("/planes", "Ver los planes"))
                }
            }
        })
}

/// Reads a link that did not open by itself. It only looks: opening is the next step.
fn paste(name: &str, label: &str, back: Option<&str>, button: Html) -> Html {
    html! {
        form.fields method="get" action="/entrar" {
            (ui::text(name, label).hint("Pega el enlace completo que recibiste.").max(2000))
            @if let Some(back) = back { (ui::hidden("volver", back)) }
            (button)
        }
    }
}

fn unreadable() -> Error {
    Error::unauthorized("LINK_UNREADABLE", Motive::Unreadable.label())
}

/// Asks before using a link up. Chat applications open the links they carry to show a preview,
/// and a link that worked just by being opened would already be spent.
fn entry(
    app: &Shared,
    token: Option<&str>,
    back: Option<&str>,
    inside: Option<&Viewer>,
) -> Result<Page> {
    let token = token.ok_or_else(unreadable)?;
    let entry = app.db.read(&Actor::public(&trace()), |tx| link::preview(tx, token))?;
    let other = inside.filter(|viewer| viewer.principal != entry.principal);
    Ok(plain(format!("Entrar como {}", entry.name))
        .lead(format!(
            "Vas a entrar a {}. La sesión dura 8 horas en este navegador.",
            entry.workspace
        ))
        .body(html! {
            div.stack.narrow {
                @if let Some(viewer) = other {
                    (ui::note(Tone::Info, "", format!("Ahora estás dentro como {}. Al continuar se cierra esa sesión.", viewer.name)))
                }
                (ui::form("/entrar/enlace", html! {
                    (ui::hidden("enlace", token))
                    @if let Some(back) = back { (ui::hidden("volver", back)) }
                    (ui::submit(&format!("Entrar como {}", entry.name)))
                }))
                p.muted { "Si no eres " (entry.name) ", cierra esta página. El enlace deja de servir cuando alguien entra con él." }
            }
        }))
}

fn invitation(app: &Shared, token: Option<&str>, back: Option<&str>) -> Result<Page> {
    let token = token.ok_or_else(unreadable)?;
    let seen = app.db.read(&Actor::public(&trace()), |tx| invites::preview(tx, token))?;
    let invite = &seen.invite;
    Ok(plain(format!("Te invitaron a {}", seen.workspace))
        .lead(format!("{} quiere que trabajes en este espacio de Traza.", seen.by))
        .body(html! {
            div.stack.narrow {
                (ui::facts_lines([
                    ("Para", html! { (invite.email) }),
                    ("Rol", html! { (invite.role.label()) small { (invite.role.explain()) } }),
                    ("Vence", html! { (time::moment(invite.expires_at)) }),
                ]))
                // Nobody but the owner of the mailbox has seen a link that only travelled by email.
                @if invite.mailed {
                    (ui::form("/entrar/aceptar", html! {
                        (ui::hidden("invitacion", token))
                        (mailed::name())
                        (ui::submit("Aceptar y entrar"))
                    }))
                } @else {
                    (proofs(app, invite, token, back))
                }
                @if sells(app) {
                    p.muted {
                        "Al entrar aceptas los " a href="/terminos" { "términos" } " y la "
                        a href="/privacidad" { "política de privacidad" } "."
                    }
                }
            }
        }))
}

/// Ways to show that the mailbox of an invitation is one's own.
fn proofs(app: &Shared, invite: &invites::Invite, token: &str, back: Option<&str>) -> Html {
    let provider = app.find::<Provider>();
    html! {
        @if let Some(provider) = provider {
            (go(provider, Some(token), back, &format!("Aceptar con {}", provider.name())))
            p.muted { "Entra con la cuenta de " (invite.email) ". Con otra cuenta la invitación no funciona." }
        }
        @if mailer(app).is_some() {
            div.stack.tight {
                p {
                    @if let Some(provider) = provider { "Si ese correo no es de " (provider.name()) ", te" } @else { "Te" }
                    " mandamos un enlace a " (invite.email) " para confirmar que es tuyo."
                }
                (mailed::button("Mandarme el enlace", None, Purpose { back, invite: Some(token), signup: false }))
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Depart {
    invitacion: Option<String>,
    volver: Option<String>,
    #[serde(default)]
    crear: bool,
}

impl Check for Depart {
    fn check(&self) -> std::result::Result<(), Rule> {
        let shape = self.invitacion.as_ref().is_none_or(|token| is_token(token));
        rule!(shape, "INVITATION_TOKEN_INVALID", "invitacion");
        Ok(())
    }
}

async fn depart(State(app): State<Shared>, Form(_, form): Form<Depart>) -> Out<Response> {
    let back = form.volver.as_deref().and_then(|text| safe_back(&app.cfg.origin, text));
    let start = Start { invite: form.invitacion, tenant: None, signup: form.crear, back };
    let (address, cookie) = login::start(&app, start, &trace()).await?;
    Ok(with_cookie(redirect(address), cookie))
}

fn with_cookie(mut response: Response, cookie: HeaderValue) -> Response {
    response.headers_mut().append(header::SET_COOKIE, cookie);
    response
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Enter {
    enlace: String,
    volver: Option<String>,
}
unchecked!(Enter);

async fn enter(
    State(app): State<Shared>,
    headers: HeaderMap,
    Form(_, form): Form<Enter>,
) -> Out<Response> {
    let origin = &app.cfg.origin;
    let earlier = Jar::Session.read(origin, &headers);
    let opened = app.db.write(&Actor::public(&trace()), |tx| {
        let token = link::enter(tx, &form.enlace)?;
        if let Some(earlier) = &earlier {
            session::end(tx, earlier)?;
        }
        Ok(token)
    });
    match opened {
        Ok(token) => {
            let back = form.volver.as_deref().and_then(|text| safe_back(origin, text));
            Ok(arrive(&app, Arrival::Inside { token, back: back.unwrap_or_else(|| "/".into()) }))
        }
        Err(error) if error.kind() == Kind::Unauthorized => {
            Ok(redirect(format!("/entrar?motivo={}", Motive::of(&error))))
        }
        Err(error) => Err(error.into()),
    }
}

async fn leaving(State(app): State<Shared>, headers: HeaderMap) -> Out<Response> {
    let Some(viewer) = viewer() else { return Ok(redirect("/entrar")) };
    if viewer.via == Via::Local {
        let page = Page::new("Aquí no hay sesión que cerrar", Section::Settings)
            .lead("Traza está abierto solo para este computador y no pide contraseña.")
            .body(html! {
                p { "Si otra persona va a usarlo, elígela en Equipo. Lo que haga quedará con su nombre." }
                div.row { (ui::main_btn("/team", "Ir a Equipo")) (ui::btn("/", "Volver al inicio")) }
            });
        return Ok(page.into_response());
    }
    let session = match Jar::Session.read(&app.cfg.origin, &headers) {
        Some(token) => app.db.read(&Actor::public(&trace()), |tx| session::find(tx, &token))?,
        None => None,
    };
    let by_link = session.is_some_and(|session| session.door == Door::Link);
    let page = Page::new("Cerrar sesión", Section::Settings)
        .lead(html! {
            "Estás dentro como " (viewer.name) "."
            @if by_link { " Para volver a entrar vas a necesitar otro enlace." }
        })
        .body(html! {
            div.stack.narrow {
                (ui::form("/salir", ui::submit("Cerrar sesión en este navegador")))
                section {
                    h2 { "En todos tus dispositivos" }
                    p { "Si perdiste un equipo o entraste desde uno que no es tuyo, cierra todas tus sesiones. También se cierra esta." }
                    (ui::form("/salir/todas", html! {
                        div.row { button.btn.danger type="submit" { "Cerrar todas mis sesiones" } }
                    }))
                }
            }
        });
    Ok(page.into_response())
}

async fn close(State(app): State<Shared>, headers: HeaderMap) -> Out<Response> {
    if viewer().is_some_and(|viewer| viewer.via == Via::Local) {
        return Ok(redirect("/"));
    }
    let cookie = leave(&app, &headers)?;
    Ok(with_cookie(redirect_with("/entrar", "Cerraste la sesión"), cookie))
}

async fn close_all(caller: Caller) -> Out<Response> {
    if caller.viewer.via != Via::Session {
        return Err(Error::conflict("SESSION_INVALID", "Aquí no hay sesiones que cerrar.").into());
    }
    caller.write(session::end_own)?;
    let cookie = Jar::Session.clear(&caller.cfg.origin);
    Ok(with_cookie(redirect_with("/entrar", "Cerraste todas tus sesiones"), cookie))
}

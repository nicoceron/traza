//! What each person receives by email, and the links that confirm an address or stop letters.

use serde::Deserialize;
use traza_db::Actor;
use traza_kit::{Error, Kind as Trouble, time, unchecked};
use traza_mail::{Kind, Letter, Order, State, mailer, standing};
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, Shared,
    axum::extract::State as App,
    html, redirect_with,
    ui::{self, Choice, Section, Tone},
};

use super::settings;
use crate::{
    api::trace,
    billing,
    letters::{self, Pick, Wants, What},
    members::Email,
};

const PAGE: &str = "/ajustes/correos";
/// Hours of the day in which somebody may want to read the news.
const HOURS: std::ops::RangeInclusive<i64> = 5..=20;

pub(super) fn routes() -> Routes {
    Routes::new()
        .page(PAGE, show)
        .form(PAGE, save)
        .form("/ajustes/correos/direccion", ask)
        .form("/ajustes/correos/prueba", try_out)
        .page("/correos/confirmar", confirming)
        .form("/correos/confirmar", confirm)
        .page("/correos/parar", stopping)
        .form("/correos/parar", stop)
}

async fn show(caller: Caller) -> Out<Page> {
    let runs = caller.can("organization:create");
    let page = settings("Correos");
    let Some(mailer) = mailer(&caller) else {
        return Ok(page
            .lead("Esta instalación no envía correos. Lo que cambie en lo que sigues está en Seguimiento.")
            .body(html! { @if runs { (how()) } }));
    };
    let (wants, pays, standing) = caller.read(|tx| {
        let pays = tx.can("membership:manage") && billing::charged(tx, tx.tenant()?)?;
        let standing = if runs { Some(standing(tx)?) } else { None };
        Ok((letters::wants(tx)?, pays, standing))
    })?;
    let lead = match (wants.address(), &wants.own) {
        (Some(address), Some(_)) => {
            format!("Te escribimos a {address}, el correo con el que entras.")
        }
        (Some(address), None) => format!("Te escribimos a {address}."),
        (None, _) => "Di a qué correo te escribimos y qué quieres recibir.".into(),
    };
    Ok(page.lead(lead).body(html! {
        div.split {
            div.stack {
                @if wants.address().is_some() { (choices(&wants, pays)) }
                @if wants.own.is_none() { (address(&wants)) }
            }
            @if let Some((sent, stuck)) = standing {
                aside.stack {
                    section {
                        h2 { "El servicio de correo" }
                        p { "Los correos salen de " (mailer.from()) "." }
                        @if let Some(sent) = sent { p { "El último salió el " (time::moment(sent.at)) "." } }
                        @if let Some(stuck) = stuck { (failing(&stuck)) }
                        @if wants.address().is_some() {
                            (ui::form("/ajustes/correos/prueba", html! {
                                div.row { button.btn type="submit" { "Mandarme uno de prueba" } }
                            }))
                        }
                    }
                }
            }
        }
    }))
}

fn failing(stuck: &traza_mail::Last) -> Html {
    let why = stuck.trouble.map(|trouble| trouble.label()).unwrap_or_default();
    let again = if stuck.state == State::Waiting { " Traza lo intenta otra vez." } else { "" };
    html! {
        p { "El del " (time::moment(stuck.at)) " no salió. " (why) (again) }
    }
}

/// How whoever runs the installation turns the letters on.
fn how() -> Html {
    html! {
        section {
            h2 { "Cómo encenderlos" }
            p { "Traza manda los correos por el servicio que ya usas. Ciérralo y vuelve a abrirlo con estos datos." }
            pre { code {
                "TRAZA_SMTP=smtps://servidor:465\n"
                "TRAZA_SMTP_USER=usuario\n"
                "TRAZA_SMTP_PASSWORD_FILE=archivo-con-la-clave\n"
                "TRAZA_MAIL_FROM=\"Traza <avisos@tuempresa.co>\""
            } }
            p { "Para probarlo escribe " code { "traza correo tu@correo.co" } " en la terminal." }
        }
    }
}

fn address(wants: &Wants) -> Html {
    let form = ui::form(
        "/ajustes/correos/direccion",
        html! {
            (ui::email("correo", "Correo").max(254).maybe(wants.asked.as_ref())
                .hint("Te llega un correo para confirmar que es tuyo."))
            div.row { button.btn type="submit" { "Confirmar este correo" } }
        },
    );
    html! {
        section {
            @if wants.confirmed.is_none() { h2 { "Tu correo" } }
            @if let Some(asked) = &wants.asked {
                p { "Te mandamos un correo a " (asked) ". Ábrelo y toca el botón para confirmarlo." }
            }
            @if wants.confirmed.is_some() { (ui::more("Cambiar el correo", form)) } @else { (form) }
        }
    }
}

/// An hour of the day as people say it.
fn sharp(hour: i64) -> String {
    match hour {
        0 => "12 de la noche".into(),
        1..=11 => format!("{hour} de la mañana"),
        12 => "12 del día".into(),
        13..=18 => format!("{} de la tarde", hour - 12),
        _ => format!("{} de la noche", hour - 12),
    }
}

fn choices(wants: &Wants, pays: bool) -> Html {
    let hours = HOURS.map(|hour| Choice::new(hour.to_string(), sharp(hour))).collect();
    html! {
        section {
            h2 { "Qué te llega" }
            (ui::form(PAGE, html! {
                (ui::check("news", "Lo que cambia en lo que sigo", wants.news,
                    Some("Un solo correo al día, y solo los días en que hay algo nuevo.")))
                (ui::select("hour", "Desde qué hora", hours).value(wants.hour.clamp(*HOURS.start(), *HOURS.end())))
                (ui::check("weekly", "Lo que revisamos en la semana", wants.weekly,
                    Some("Llega los lunes, aunque nada haya cambiado.")))
                @if pays {
                    (ui::hidden("plan", true))
                    (ui::check("account", "Lo que pasa con el plan", wants.account,
                        Some("Cuándo termina la prueba o el plan y cuándo se acerca un límite. Los avisos de un pago le llegan siempre a quien paga.")))
                }
                (ui::submit("Guardar"))
            }))
        }
    }
}

async fn save(caller: Caller, Form(_, pick): Form<Pick>) -> Out<Response> {
    caller.write(|tx| letters::save(tx, &pick))?;
    Ok(redirect_with(PAGE, "Guardado"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Address {
    correo: Email,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}

/// What the links of a letter carry. Mail programs may add parameters of their own.
#[derive(Deserialize)]
struct Link {
    enlace: Option<String>,
    de: Option<String>,
    que: Option<What>,
}
unchecked!(Address, Nothing, Link);

async fn ask(caller: Caller, Form(_, form): Form<Address>) -> Out<Response> {
    caller.get::<crate::mailed::Limits>().admit(&form.correo)?;
    caller.write(|tx| letters::ask(tx, &caller, &form.correo))?;
    Ok(redirect_with(PAGE, format!("Te mandamos un correo a {}", form.correo)))
}

async fn try_out(caller: Caller, _: Form<Nothing>) -> Out<Response> {
    caller.require("organization:create")?;
    let address = caller.write(|tx| {
        let mailer = mailer(&caller).ok_or_else(crate::mailed::unavailable)?;
        let wants = letters::wants(tx)?;
        let to = wants.address().ok_or_else(|| {
            Error::conflict("MAIL_ADDRESS_MISSING", "Primero confirma tu correo.")
        })?;
        let order = Order {
            kind: Kind::Address,
            to,
            about: tx.id("prueba"),
            until: tx.now() + chrono::TimeDelta::hours(1),
            tenant: Some(tx.tenant()?),
        };
        mailer.queue(tx, &order, &Letter::sample())?;
        Ok(to.to_owned())
    })?;
    Ok(redirect_with(PAGE, format!("Mandamos un correo de prueba a {address}")))
}

fn plain(title: &str) -> Page {
    Page::new(title, Section::None).plain()
}

/// A link that no longer works says so on a page, because whoever opens it may not be inside.
fn useless(error: Error) -> Out<Page> {
    if !matches!(error.kind(), Trouble::Unauthorized | Trouble::NotFound) {
        return Err(error.into());
    }
    Ok(plain("Ese enlace ya no sirve").lead(error.message().to_owned()).body(html! {
        div.row { (ui::main_btn(PAGE, "Ir a mis correos")) }
    }))
}

async fn confirming(App(app): App<Shared>, Query(link): Query<Link>) -> Out<Page> {
    let token = link.enlace.unwrap_or_default();
    match app.db.read(&Actor::public(&trace()), |tx| letters::preview(tx, &token)) {
        Err(error) => useless(error),
        Ok(address) => Ok(plain("Confirma tu correo")
            .lead(format!("Los avisos de Traza van a llegar a {address}."))
            .body(ui::form(
                &format!("/correos/confirmar?enlace={token}"),
                ui::submit("Confirmar este correo"),
            ))),
    }
}

async fn confirm(App(app): App<Shared>, Query(link): Query<Link>) -> Out<Page> {
    let token = link.enlace.unwrap_or_default();
    match app.db.write(&Actor::public(&trace()), |tx| letters::confirm(tx, &token)) {
        Err(error) => useless(error),
        Ok(address) => Ok(plain("Listo, ese correo es el tuyo")
            .lead(format!("Desde ahora te escribimos a {address}."))
            .body(html! { div.row { (ui::main_btn(PAGE, "Elegir qué recibo")) } })),
    }
}

/// Asks before stopping, because some programs open the links of a letter by themselves.
async fn stopping(App(app): App<Shared>, Query(link): Query<Link>) -> Out<Page> {
    let (token, what) = (link.de.unwrap_or_default(), link.que.unwrap_or(What::News));
    match app.db.read(&Actor::public(&trace()), |tx| letters::stop(tx, &token, what, false)) {
        Err(error) => useless(error),
        Ok(workspace) => Ok(plain("Dejar de recibir estos correos")
            .lead(format!("Ya no te llegarán {} en {workspace}.", what.label()))
            .body(html! {
                (ui::form(&format!("/correos/parar?de={token}&que={what}"), ui::submit("Dejar de recibirlos")))
            })),
    }
}

/// Mail programs send this by themselves when somebody taps their own button, without a session
/// and with a body that says nothing new.
async fn stop(App(app): App<Shared>, Query(link): Query<Link>) -> Out<Page> {
    let (token, what) = (link.de.unwrap_or_default(), link.que.unwrap_or(What::News));
    match app.db.write(&Actor::public(&trace()), |tx| letters::stop(tx, &token, what, true)) {
        Err(error) => useless(error),
        Ok(workspace) => Ok(plain("No te escribimos más sobre esto")
            .lead(format!("Dejaste de recibir {} en {workspace}.", what.label()))
            .body(html! {
                div.stack.narrow {
                    (ui::note(Tone::Info, "", "Puedes volver a recibirlos cuando quieras desde Ajustes, Correos."))
                    div.row { (ui::btn(PAGE, "Elegir qué recibo")) }
                }
            })),
    }
}

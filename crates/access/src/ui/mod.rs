//! Pages about people, keys and payments.

mod activity;
mod agents;
mod clients;
mod consent;
mod enter;
mod invites;
mod keys;
mod leaving;
mod legal;
mod letters;
mod mailed;
mod person;
mod plans;
mod questions;
mod security;
mod start;
mod subscription;
mod team;
mod uses;

use traza_kit::{Error, Result};
use traza_web::{
    App, Caller, Html, Page, Req, Response, Routes, Via, forms_to, html,
    ui::{self, Section, link_with},
    viewer,
};

use crate::{login, oidc::Provider, plan::plans, sells};

pub use agents::how;
pub use leaving::erasing;
pub use plans::prices;
pub(crate) use team::can;
pub use uses::plan_uses;

pub(crate) fn routes() -> Routes {
    Routes::new()
        .merge(enter::routes())
        .merge(mailed::routes())
        .merge(start::routes())
        .merge(team::routes())
        .merge(person::routes())
        .merge(invites::routes())
        .merge(consent::routes())
        .merge(agents::routes())
        .merge(keys::routes())
        .merge(activity::routes())
        .merge(plans::routes())
        .merge(subscription::routes())
        .merge(clients::routes())
        .merge(letters::routes())
        .merge(leaving::routes())
        .merge(legal::routes())
        .merge(security::routes())
}

/// Where an account of the hosted service begins.
pub const BEGIN: &str = "/entrar?crear=1";

/// One of the doors, for someone who will want to be at `back` afterwards.
fn towards(door: &str, back: Option<&str>) -> String {
    back.map_or_else(|| door.to_owned(), |back| link_with(door, "volver", back))
}

/// Where a visitor begins an account that opens on the page they are reading.
pub fn begin() -> String {
    towards(BEGIN, Req::current().map(|req| req.here()).as_deref())
}

/// The buttons of a notice about what a plan has. A visitor can try it right away.
pub fn offer() -> Html {
    let (_, days) = plans().trial();
    html! {
        div.row {
            @if viewer().is_none() { (ui::small_btn(&begin(), &format!("Probar {days} días"))) }
            (ui::small_btn("/planes", "Ver los planes"))
        }
    }
}

/// Whether a text could be the token of an invitation or of an entry link.
pub(crate) fn is_token(text: &str) -> bool {
    (40..=128).contains(&text.len())
        && text.bytes().all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
}

/// The token in what someone pasted: the token itself or a whole link, also one of the links
/// that earlier versions sent.
fn token_in(text: &str) -> Option<&str> {
    let text = text.trim();
    let last = text.rsplit(['=', '/']).next().unwrap_or(text);
    is_token(last).then_some(last)
}

/// How people get into this installation, which decides what can be done for them.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Entrance {
    /// They share this computer and nobody signs in.
    Computer,
    /// With one-time links.
    Link,
    /// With their own account of the sign-in provider or with their mailbox.
    Account,
}

impl Entrance {
    fn of(caller: &Caller) -> Self {
        if caller.viewer.via == Via::Local {
            Self::Computer
        } else if login::accounts(caller) {
            Self::Account
        } else {
            Self::Link
        }
    }
}

/// Lets the forms of a page end at the sign-in provider of this installation.
fn to_provider(app: &App, page: Response) -> Response {
    match app.find::<Provider>() {
        Some(provider) => forms_to(page, &provider.site()),
        None => page,
    }
}

fn settings(title: impl Into<String>) -> Page {
    Page::new(title, Section::Settings).crumb("/ajustes", "Ajustes")
}

/// Parts of the page about other programs, for every slice that has one. Each person sees the
/// ones that they can open.
pub fn integration_tabs() -> Html {
    let viewer = viewer();
    let can = |permission| viewer.as_ref().is_some_and(|viewer| viewer.can(permission));
    let mut tabs = vec![ui::Tab::new(agents::HERE, "Asistentes de IA")];
    if can("service_account:manage") {
        tabs.push(ui::Tab::new("/integrations", "Claves de acceso"));
        tabs.push(ui::Tab::new("/integrations/avisos", "Avisos automáticos"));
    }
    tabs.push(ui::Tab::new("/integrations/actividad", "Actividad"));
    ui::tabs("Integraciones", &tabs)
}

/// Keys that act for a person are for where each one has an account.
fn by_account(caller: &Caller) -> Result<()> {
    if caller.viewer.via != Via::Local {
        return Ok(());
    }
    Err(Error::conflict(
        "PERSONAL_KEY_NOT_NEEDED",
        "En este computador los programas entran sin clave.",
    ))
}

/// Something that is ready to be copied, such as a secret that is on screen only this time.
pub fn once(label: &str, value: &str, button: &str) -> Html {
    html! {
        div.stack.tight.narrow {
            label.field {
                span.name { (label) }
                input type="text" readonly value=(value) spellcheck="false";
            }
            div.row { (ui::copy(value, button)) }
        }
    }
}

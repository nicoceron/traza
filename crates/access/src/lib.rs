//! Who may use Traza and what each one may do: the owner of a computer, the people of a
//! workspace, other systems with a key, and the subscription of the hosted service.
//!
//! A [`Gate`](traza_web::Gate) decides who is behind every request. [`install`] picks the one
//! that suits how this installation is reached.

pub mod accounts;
mod api;
mod bearer;
mod billing;
mod checkout;
pub mod dev;
mod health;
mod hosted;
mod invites;
pub mod link;
pub mod local;
mod login;
mod members;
mod oidc;
pub mod plan;
mod session;
mod settings;
mod team;
pub mod ui;
mod workspace;

use std::time::Duration;

use traza_db::Actor;
use traza_web::App;

pub use api::routes;
pub use hosted::{HostedGate, LinkGate};
pub use local::LocalGate;
pub use settings::{Settings, settings};

/// Whether the workspaces of this installation pay for themselves.
pub fn sells(app: &App) -> bool {
    app.find::<billing::Billing>().is_some()
}

/// Adds the services of this crate. The [`Settings`] of the installation, when it has any, are
/// already registered in `app`.
///
/// # Panics
/// At startup, when the system cannot open encrypted connections.
pub fn install(app: App) -> App {
    let Settings { sign_in, polar } = app.find::<Settings>().cloned().unwrap_or_default();
    let alone = app.cfg.local() && app.cfg.bind.ip().is_loopback();
    let provider = sign_in.is_some();
    let mut app = app.with(health::Health::default()).job(
        "sign-ins",
        Duration::from_secs(600),
        |app| async move { app.db.write(&Actor::system("sign-ins"), login::sweep) },
    );
    if let Some(cfg) = sign_in {
        app = app.with(oidc::Provider::new(cfg).expect("encrypted connections are available"));
    }
    if let Some(cfg) = polar {
        let billing = billing::Billing::new(cfg, app.db.clone());
        app = app.with(billing.expect("encrypted connections are available")).job(
            "subscriptions",
            Duration::from_secs(900),
            billing::renew,
        );
    }
    match (alone, provider) {
        (true, _) => app.gate(LocalGate),
        (false, true) => app.gate(HostedGate),
        (false, false) => app.gate(LinkGate),
    }
}

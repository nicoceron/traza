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
mod connect;
pub mod dev;
mod health;
mod hosted;
mod invites;
mod keep;
mod leaving;
pub mod letters;
pub mod link;
pub mod local;
mod login;
mod mailed;
mod members;
mod oidc;
mod operator;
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
pub use connect::Deeds;
pub use hosted::{HostedGate, LinkGate};
pub use leaving::{DAYS as LEAVING_DAYS, renewing};
pub use local::LocalGate;
pub use login::safe_back;
pub use settings::{Settings, settings};

/// Whether the workspaces of this installation pay for themselves.
pub fn sells(app: &App) -> bool {
    app.find::<billing::Billing>().is_some()
}

/// Mailbox of whoever answers for a service that is open to the public.
pub fn contact(app: &App) -> Option<&str> {
    operator::operator(app).map(|operator| operator.support.as_str())
}

/// Adds the services of this crate. The [`Settings`] of the installation and its mail service,
/// when it has them, are already registered in `app`.
///
/// # Panics
/// At startup, when the system cannot open encrypted connections.
pub fn install(app: App) -> App {
    let Settings { sign_in, polar, .. } = app.find::<Settings>().cloned().unwrap_or_default();
    let alone = app.cfg.local() && app.cfg.bind.ip().is_loopback();
    let programs = connect::Limits::new(&app.cfg).expect("encrypted connections are available");
    let app = app.with(health::Health::default()).with(mailed::Limits::default()).with(programs);
    let mut app =
        app.keeper(keep::Kept).job("sign-ins", Duration::from_secs(600), |app| async move {
            app.db.write(&Actor::system("sign-ins"), login::sweep)
        });
    app = app.job("leaving", Duration::from_secs(60), leaving::run);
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
        app = app.job("account-letters", Duration::from_secs(3600), letters::account::run);
    }
    match (alone, login::accounts(&app)) {
        (true, _) => app.gate(LocalGate),
        (false, true) => app.gate(HostedGate),
        (false, false) => app.gate(LinkGate),
    }
}

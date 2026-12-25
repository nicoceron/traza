//! Work that repeats: reviewing many counterparties at once, watching them, and telling people
//! and other systems when something about one of them changes.

mod api;
mod batch;
mod change;
mod compare;
mod follow;
mod hooks;
mod keep;
mod lease;
mod portfolio;
mod refresh;
mod said;
mod store;
mod ui;
mod unfinished;
mod watch;
mod webhook;

use std::time::Duration;

use traza_web::{App, Routes};

use batch::unattended;
use watch::schedule;
use webhook::address::Courier;

pub use follow::{example, made};
pub use hooks::Hooks;
pub use ui::pending;

pub fn routes() -> Routes {
    api::routes().merge(ui::routes())
}

/// Stops the program when the operator's file of addresses cannot be read, instead of sending
/// messages to fewer places than they think.
pub fn install(app: App) -> App {
    let courier = Courier::new(&app.cfg).unwrap_or_else(|error| panic!("{error}"));
    app.with(courier)
        .follower(ui::Follows)
        .keeper(keep::Kept)
        .job("watches", Duration::from_secs(30), schedule::run)
        .job("batches", Duration::from_secs(20), unattended::run)
        .job("webhooks", Duration::from_secs(10), webhook::send::run)
        .job("looks", Duration::from_secs(60), follow::look::run)
        .job("news-letters", Duration::from_secs(300), follow::letters::run)
}

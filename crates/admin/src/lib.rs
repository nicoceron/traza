//! Help: why something failed, a conversation with whoever can solve it, and what people want
//! Traza to do better.

mod acting;
mod api;
mod failure;
mod feedback;
mod find;
mod seen;
mod status;
mod subject;
mod suggestion;
mod support;
mod ui;

use traza_web::{App, Failures, Routes};

pub fn routes() -> Routes {
    api::routes().merge(ui::routes())
}

pub fn install(app: App) -> App {
    app.with(Failures(Box::new(failure::hear))).with(ui::unread()).finder(find::Find)
}

//! Papers from the other side: private files, the values read from them, the forms a counterparty
//! fills in through a link, who owns a company, and the removal of what must not be kept.

mod answers;
mod api;
mod archive;
mod chain;
pub mod declaration;
pub mod document;
pub mod extraction;
pub mod files;
mod hooks;
pub mod inspect;
mod intake;
pub mod link;
pub mod ownership;
pub mod portal;
pub mod proof;
pub mod reader;
mod receipt;
pub mod request;
pub mod retention;
mod scan;
mod slug;
pub mod template;
mod visitor;
mod work;

use std::time::Duration;

use traza_kit::{Error, Result};
use traza_web::App;

use files::Store;
use reader::Reader;
use scan::Antivirus;

pub use api::routes;
pub use hooks::Hooks;
pub use slug::Slug;

/// The private files of an installation and what reads and checks them.
pub struct Records {
    pub files: Store,
    antivirus: Option<Antivirus>,
    reader: Reader,
}

impl Records {
    /// Works with the private files away from the threads that answer requests.
    pub async fn disk<T: Send + 'static>(
        &self,
        work: impl FnOnce(&Store) -> Result<T> + Send + 'static,
    ) -> Result<T> {
        let files = self.files.clone();
        tokio::task::spawn_blocking(move || work(&files)).await.map_err(Error::internal)?
    }
}

/// Adds the private files and their repeated work.
///
/// # Panics
/// When the settings of the antivirus are incomplete: starting without it would leave files
/// unchecked that someone believes are being checked.
pub fn install(app: App) -> App {
    let records = Records {
        files: Store::new(app.cfg.data.join("tenant-documents"), "traza-private"),
        antivirus: Antivirus::from_env().unwrap_or_else(|error| panic!("{error}")),
        reader: Reader::default(),
    };
    app.with(records)
        .finder(hooks::ByName)
        .job("documents", Duration::from_secs(20), work::run)
        .job("documents-recheck", Duration::from_secs(3600), work::recheck)
        .job("kyb-requests", Duration::from_secs(60), request::tidy)
}

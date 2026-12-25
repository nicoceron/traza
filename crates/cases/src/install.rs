//! Puts the case service, its finder and its repeated work into the application.

use std::time::Duration;

use traza_db::Actor;
use traza_web::App;

use crate::{Cases, drafts, keep::Kept, named, queue, ui::Shelved};

/// Versions indexed in one pass, so a large import never holds the database for long.
const BATCH: i64 = 200;

/// `cases` already carries the hooks of the other slices.
pub fn install(app: App, cases: Cases) -> App {
    app.with(cases)
        .finder(Shelved)
        .keeper(Kept)
        .job("índice de la cola de revisión", Duration::from_secs(30), |app| async move {
            while app.db.write(&Actor::system("review-queue"), |tx| queue::backfill(tx, BATCH))? {}
            Ok(())
        })
        .job("empresas que nombra cada caso", Duration::from_secs(30), |app| async move {
            while app.db.write(&Actor::system("case-search"), |tx| named::backfill(tx, BATCH))? {}
            Ok(())
        })
        .job("decisiones vencidas", Duration::from_secs(600), |app| async move {
            app.get::<Cases>().expire_decisions(&app.db).map(|_| ())
        })
        .job("textos sin guardar vencidos", Duration::from_secs(3600), |app| async move {
            while app.db.write(&Actor::system("draft-purge"), |tx| drafts::purge(tx, BATCH))? {}
            Ok(())
        })
}

//! Buyers, companies, contracts and official lists.

pub mod buyers;
pub mod called;
pub mod ciiu;
pub mod companies;
pub mod contracts;
pub mod entities;
mod finder;
pub mod followed;
mod hooks;
pub mod life;
pub mod lists;
pub mod names;
pub mod payments;
pub mod places;
pub mod portal;
mod ui;
pub mod unspsc;

use std::time::Duration;

use traza_db::Actor;
use traza_web::{App, Routes};

pub use hooks::Hooks;
pub use lists::{Screened, Subject, screen};
pub use ui::{addresses, files, parts, roads, search_line, unread_all};

/// Made-up tables with the columns of the real ones: public purchasing, the business registry and
/// the Colombian lists. The international lists are read from their own formats in `lists`.
pub const SAMPLES: &[&str] = &[
    include_str!("../sample/contracts.json"),
    include_str!("../sample/processes.json"),
    include_str!("../sample/plans.json"),
    include_str!("../sample/changes.json"),
    include_str!("../sample/pauses.json"),
    include_str!("../sample/guarantees.json"),
    include_str!("../sample/progress.json"),
    include_str!("../sample/payments.json"),
    include_str!("../sample/bids.json"),
    include_str!("../sample/suppliers.json"),
    include_str!("../sample/groups.json"),
    include_str!("../sample/large-companies.json"),
    include_str!("../sample/business-registry.json"),
    include_str!("../sample/establishments.json"),
    include_str!("../sample/fines-secop2.json"),
    include_str!("../sample/fines-secop1.json"),
    include_str!("../sample/fiscal.json"),
    include_str!("../sample/disciplinary.json"),
    include_str!("../sample/consumer-fines.json"),
    include_str!("../sample/health-fines.json"),
];

/// Hosts this slice asks when live reading is on. The ones of the United Nations are apart, in
/// [`lists::UN_HOSTS`].
pub const HOSTS: [&str; 5] =
    [traza_net::lake::PORTAL, lists::HOSTS[0], lists::HOSTS[1], lists::HOSTS[2], lists::HOSTS[3]];

pub fn routes() -> Routes {
    Routes::new()
        .merge(buyers::routes())
        .merge(companies::routes())
        .merge(entities::routes())
        .merge(lists::routes())
        .merge(ui::routes())
}

pub fn install(app: App) -> App {
    let app = app.with(payments::Boards::default()).finder(finder::Known);
    let app = app.job("comparación de pagos", Duration::from_secs(600), payments::prepare);
    app.job("copias de listas oficiales", Duration::from_secs(3600), |app| async move {
        let actor = Actor::system("market-upkeep");
        if app.db.read(&actor, buyers::any_old)? {
            app.db.write(&actor, buyers::forget_old)?;
        }
        lists::refresh_old(&app).await
    })
}

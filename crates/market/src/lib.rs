//! Buyers, companies, contracts and official lists.

use traza_web::{App, Routes};

/// Made-up tables with the columns of the real ones: public purchasing, the business registry and
/// the Colombian lists. The international lists are read from their own formats in `lists`.
pub const SAMPLES: &[&str] = &[
    include_str!("../sample/contracts.json"),
    include_str!("../sample/processes.json"),
    include_str!("../sample/plans.json"),
    include_str!("../sample/changes.json"),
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

pub fn routes() -> Routes {
    Routes::new()
}

pub fn install(app: App) -> App {
    app
}

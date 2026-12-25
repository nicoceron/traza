//! Pages of the market: who buys, who supplies and what the official lists say.

mod activity;
mod address;
mod announced;
mod buyer;
mod buyers;
mod parts;
mod save;

use traza_web::Routes;

pub(crate) fn routes() -> Routes {
    Routes::new().merge(buyers::routes()).merge(buyer::routes()).merge(save::routes())
}

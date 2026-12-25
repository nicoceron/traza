//! Pages of the market: who buys, who supplies and what the official lists say.

mod activity;
pub(crate) mod address;
mod announced;
mod buyer;
mod buyers;
mod company;
pub(crate) mod contract;
pub(crate) mod evidence;
pub mod files;
mod lists;
pub mod parts;
mod payments;
mod save;
mod screening;
mod suppliers;

use traza_web::Routes;

pub use parts::unread_all;
pub(crate) use parts::{explained, inside, step};

pub(crate) fn routes() -> Routes {
    Routes::new()
        .merge(buyers::routes())
        .merge(payments::routes())
        .merge(contract::routes())
        .merge(buyer::routes())
        .merge(save::routes())
        .merge(suppliers::routes())
        .merge(company::routes())
        .merge(screening::routes())
}

//! Pages of the market: who buys, who supplies and what the official lists say.

mod activity;
mod address;
mod announced;
mod buyer;
mod buyers;
mod company;
pub(crate) mod evidence;
mod lists;
mod parts;
mod save;
mod screening;
mod suppliers;

use traza_web::Routes;

pub use parts::unread_all;
pub(crate) use parts::{explained, step};

pub(crate) fn routes() -> Routes {
    Routes::new()
        .merge(buyers::routes())
        .merge(buyer::routes())
        .merge(save::routes())
        .merge(suppliers::routes())
        .merge(company::routes())
        .merge(screening::routes())
}

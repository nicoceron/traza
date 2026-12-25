//! Companies: what the public directories say about them and what the State contracted with them.

mod api;
pub mod directory;
pub mod known;
mod largest;
pub mod procurement;
pub mod published;
pub mod search;

pub(crate) use api::routes;
pub use directory::{Company, Directory};
pub use known::{find, look};
pub use largest::largest;
pub use search::{Answer, Asked, search};

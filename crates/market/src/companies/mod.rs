//! Companies: what the public directories say about them and what the State contracted with them.

mod api;
pub mod bids;
pub mod changes;
pub mod delivered;
mod described;
pub mod directory;
pub mod known;
mod largest;
mod named;
pub mod partners;
pub mod procurement;
pub mod published;
mod refresh;
pub mod search;
pub mod sellers;
pub mod shops;
pub mod trade;

pub(crate) use api::routes;
pub use described::{Described, Many, describe, describe_many, name_of, place_of, precedence};
pub use directory::{Company, Directory};
pub use known::{find, look};
pub use largest::largest;
pub use named::{Named, NamedMany, named_many};
pub use refresh::refresh;
pub use search::{Answer, Asked, Match, search};

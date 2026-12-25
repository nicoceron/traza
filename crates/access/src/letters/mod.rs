//! Letters about people and their account, and what each person wants to receive.

pub(crate) mod account;
mod reader;

pub(crate) use reader::{Pick, Wants, ask, confirm, preview, save, stop, sweep, wants};
pub use reader::{Reach, Reader, What, reach, reader, readers};

/// A name that somebody wrote, to put in a letter for somebody else. One that carries an address
/// could turn a letter of Traza into bait, so `other` takes its place.
pub(crate) fn tame(name: &str, other: &str) -> String {
    let name = name.split_whitespace().collect::<Vec<_>>().join(" ");
    let lower = name.to_lowercase();
    let address = ["http", "www.", "://", ".com", ".co/", ".net", ".org", "@"];
    let bait = address.iter().any(|sign| lower.contains(sign)) || name.chars().count() > 80;
    if bait || name.is_empty() { other.to_owned() } else { name }
}

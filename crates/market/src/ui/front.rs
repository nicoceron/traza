//! The address that a public body has for everybody, also for search engines. It says who it is in
//! words, and it ends in the account of SECOP II that tells it apart from any other.

use traza_kit::text::words;
use traza_web::{App, Page, ui::Section, viewer};

use super::parts::step;
use crate::payments;

/// Words of a name that its address carries.
const NAME: usize = 10;

/// `/entidades/alcaldia-de-ejemplo-709000201`. A body without an account has no address of its own,
/// because its name can change and nothing else identifies it.
pub fn address(key: &str, name: &str) -> Option<String> {
    let account = !key.is_empty() && key.bytes().all(|byte| byte.is_ascii_digit());
    account.then(|| {
        let name = initials(name);
        let mut words: Vec<String> = words(&name).into_iter().take(NAME).collect();
        words.push(key.to_owned());
        format!("/entidades/{}", words.join("-"))
    })
}

/// `E.S.E.` is one word of an address and not three.
fn initials(name: &str) -> String {
    let one = |word: &str| {
        let short = word.split('.').all(|part| part.chars().count() < 2);
        if short { word.replace('.', "") } else { word.to_owned() }
    };
    name.split_whitespace().map(one).collect::<Vec<_>>().join(" ")
}

/// The addresses of the bodies whose pages say how long they take to pay. `None` until this
/// installation knows them all.
pub fn addresses(app: &App) -> Option<Vec<String>> {
    let board = payments::board(app).ok().flatten()?;
    let known = board.entries.iter().filter_map(|entry| address(&entry.key, &entry.name));
    Some(known.collect())
}

/// The account in the last part of such an address, whatever it says before.
pub fn account(last: &str) -> Option<&str> {
    let account = last.rsplit('-').next()?;
    (!account.is_empty() && account.bytes().all(|byte| byte.is_ascii_digit())).then_some(account)
}

/// A page about what the State buys, under the list where whoever reads it looks for a body.
pub fn page(title: impl Into<String>) -> Page {
    let (list, name) = if viewer().is_none() {
        ("/entidades", "Entidades")
    } else {
        ("/customers", "Compradores")
    };
    Page::new(title, Section::Buyers).crumb(list, name)
}

/// Where a page sends whoever wants to know a body better. Someone who has come in goes to the page
/// that knows their work, and a visitor to the one that everybody shares.
pub fn href(key: &str, name: &str) -> String {
    let shared = if viewer().is_none() { address(key, name) } else { None };
    shared.unwrap_or_else(|| format!("/customers/{}", step(key)))
}

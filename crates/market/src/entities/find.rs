//! Finds companies and public bodies by name or by number.

use std::collections::BTreeMap;

use futures::future::try_join_all;
use traza_kit::{Error, Result, Str};
use traza_net::{Lake, lake::all};
use traza_source::capability;
use traza_web::App;

use super::{BODY, BODY_ACCOUNT, COMPANY, Key, ROWS, STATUS, TAX_NUMBER, bodies, too_many};
use crate::{
    companies::{Asked, Directory, describe_many},
    names::{Name, search_words},
    portal::refused,
};

/// What somebody looks for.
#[derive(Debug, Clone)]
pub struct Wanted {
    pub query: Str<1, 500>,
    /// Every kind when there is none.
    pub entity_types: Vec<String>,
    /// Says that the query is a number, and of which kind.
    pub identifier_scheme: Option<String>,
    pub statuses: Vec<String>,
}

/// Ways of naming the tax number.
const TAX_NUMBERS: [&str; 3] = [TAX_NUMBER, "NIT", "NIT_CO_BASE"];
/// Words that a source is asked for. The whole name is compared afterwards.
const WORDS: usize = 6;

impl Wanted {
    fn covers(&self, kind: &str) -> bool {
        self.entity_types.is_empty() || self.entity_types.iter().any(|wanted| wanted == kind)
    }
}

/// How well a name answers: the same one first, then the ones that contain it.
type Found = BTreeMap<Key, (bool, String)>;

/// Entities that answer, best first. A source that cannot be read stops the search, because
/// the answer has no place to say what is missing from it.
pub async fn find(app: &App, wanted: &Wanted) -> Result<Vec<Key>> {
    if !wanted.statuses.is_empty() && !wanted.statuses.iter().any(|status| status == STATUS) {
        return Ok(Vec::new());
    }
    let scheme = wanted.identifier_scheme.as_deref().map(|scheme| scheme.trim().to_uppercase());
    let found = match scheme.as_deref() {
        None => named(app, wanted).await?,
        Some(scheme) if TAX_NUMBERS.contains(&scheme) => numbered(app, wanted).await?,
        Some(BODY_ACCOUNT) => account(app, wanted).await?,
        Some(_) => {
            return Err(Error::invalid(
                "ENTITY_IDENTIFIER_SCHEME_UNSUPPORTED",
                "Traza busca por NIT o por la cuenta de una entidad en SECOP II.",
            )
            .on("identifier_scheme"));
        }
    };
    let mut found: Vec<(Key, (bool, String))> = found.into_iter().collect();
    found.sort_by(|(a, one), (b, other)| one.cmp(other).then_with(|| a.cmp(b)));
    Ok(found.into_iter().map(|(key, _)| key).collect())
}

async fn named(app: &App, wanted: &Wanted) -> Result<Found> {
    let asked = Name::new(&wanted.query).key();
    let mut words = search_words(&wanted.query);
    words.truncate(WORDS);
    let mut found = Found::new();
    if asked.is_empty() {
        return Ok(found);
    }
    let lake = app.get::<Lake>();
    let mut add = |key: Key, name: &str| {
        let name = Name::new(name).key();
        if !name.contains(&asked) {
            return;
        }
        let rank = (name != asked, name);
        let best = found.entry(key).or_insert_with(|| rank.clone());
        if rank < *best {
            *best = rank;
        }
    };
    if wanted.covers(COMPANY) {
        capability::require(app, capability::DIRECTORY)?;
        let read = |directory: &Directory| {
            let words = words.iter().map(|word| directory.named(word));
            directory.read(lake, all(words), ROWS + 1)
        };
        let readings = try_join_all(Directory::ALL.iter().map(read)).await?;
        capability::require(app, capability::DIRECTORY)?;
        if readings.iter().any(|read| !read.evidence.complete) {
            return Err(too_many());
        }
        for company in readings.iter().flat_map(|read| &read.companies) {
            add(Key::Company(company.nit.clone()), &company.name);
        }
    }
    if wanted.covers(BODY) {
        capability::require(app, capability::BUYERS)?;
        let bodies = bodies::named(lake, &words).await?;
        capability::require(app, capability::BUYERS)?;
        for body in &bodies {
            for name in &body.names {
                add(Key::Body(body.code.clone()), name);
            }
        }
    }
    Ok(found)
}

async fn numbered(app: &App, wanted: &Wanted) -> Result<Found> {
    let Asked::Nit(nit) = Asked::parse(&wanted.query)? else {
        return Err(refused("DIRECTORY_NIT_INVALID", "query"));
    };
    let mut found = Found::new();
    if wanted.covers(COMPANY) {
        capability::require(app, capability::DIRECTORY)?;
        let read = describe_many(app, std::slice::from_ref(&nit), Directory::ALL).await?;
        capability::require(app, capability::DIRECTORY)?;
        if let Some((_, error)) = read.failures.into_iter().next() {
            return Err(error);
        }
        if let Some(company) = read.companies.get(&nit).and_then(|companies| companies.first()) {
            found.insert(Key::Company(nit.clone()), (false, Name::new(&company.name).key()));
        }
    }
    if wanted.covers(BODY) {
        capability::require(app, capability::BUYERS)?;
        let bodies = bodies::numbered(app.get(), &nit).await?;
        capability::require(app, capability::BUYERS)?;
        found.extend(bodies.into_iter().map(ranked));
    }
    Ok(found)
}

async fn account(app: &App, wanted: &Wanted) -> Result<Found> {
    if !wanted.covers(BODY) {
        return Ok(Found::new());
    }
    capability::require(app, capability::BUYERS)?;
    let code = wanted.query.as_str().to_owned();
    let bodies = bodies::bodies_of(app.get(), &[code]).await?;
    capability::require(app, capability::BUYERS)?;
    Ok(bodies.into_iter().map(ranked).collect())
}

fn ranked(body: bodies::Body) -> (Key, (bool, String)) {
    let name = body.names.first().map(|name| Name::new(name).key()).unwrap_or_default();
    (Key::Body(body.code), (false, name))
}

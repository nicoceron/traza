//! Public bodies by their name, for whoever already knows which one they want.

use std::{cmp::Reverse, collections::BTreeMap, collections::HashMap};

use traza_kit::{Error, Result, nit, text::words};
use traza_net::{
    Evidence, Expr, Select,
    lake::{all, has_any},
};
use traza_web::App;

use super::search::{key, rows_of, usual_name};
use crate::{
    contracts::company,
    names::rank,
    places,
    portal::{self, CONTRACTS, FRESH},
};

/// Spellings that one question reads. Nobody looks further than the first pages.
const LIMIT: u32 = 1_000;

/// Words that people and SECOP II use for the same kind of body.
const ALIKE: [&[&str]; 2] =
    [&["alcaldia", "municipio", "distrito"], &["gobernacion", "departamento"]];

/// Words that every name has, which tell nothing.
const EMPTY: [&str; 8] = ["de", "del", "la", "las", "los", "el", "y", "e"];

pub struct Named {
    pub key: String,
    pub name: String,
    pub place: Option<String>,
    pub contracts: u64,
}

pub struct Found {
    /// The closest name first, and among equals the one with most contracts.
    pub bodies: Vec<Named>,
    pub evidence: Evidence,
}

#[derive(Default)]
struct Draft {
    names: BTreeMap<String, u64>,
    place: Option<String>,
    most: u64,
}

/// The bodies that have signed contracts with this name, or with this tax number.
pub async fn named(app: &App, text: &str) -> Result<Found> {
    let who = ["codigo_entidad", "nit_entidad", "nombre_entidad", "ciudad", "departamento"];
    let select = Select::from(CONTRACTS)
        .columns(who)
        .group(who)
        .count("contratos")
        .filter(asked(text)?)
        .desc("contratos")
        .limit(LIMIT)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let mut drafts: HashMap<String, Draft> = HashMap::new();
    for row in &rows {
        let Some(name) = row.string("nombre_entidad") else { continue };
        let nit = company(row, "nit_entidad");
        let count = row.integer("contratos").unwrap_or_default().unsigned_abs();
        let draft =
            drafts.entry(key(row.string("codigo_entidad"), nit.as_deref(), &name)).or_default();
        *draft.names.entry(name).or_default() += count;
        if count > draft.most {
            draft.most = count;
            draft.place = places::located(row.known("ciudad"), row.known("departamento"));
        }
    }
    let mut bodies: Vec<Named> = drafts
        .into_iter()
        .map(|(key, draft)| Named {
            key,
            contracts: draft.names.values().sum(),
            name: usual_name(draft.names).into_iter().next().unwrap_or_default(),
            place: draft.place,
        })
        .collect();
    bodies.sort_by_cached_key(|body| {
        let near =
            rank(text, &body.name, false).map_or([9, 0], |rank| [rank.order[0], rank.order[1]]);
        (near, Reverse(body.contracts), body.name.clone())
    });
    Ok(Found { bodies, evidence: rows.evidence })
}

fn asked(text: &str) -> Result<Expr> {
    if let Some(number) = nit::parse(text) {
        return Ok(rows_of(&[format!("nit-{}", number.base)], false, "nombre_entidad"));
    }
    let words: Vec<String> =
        words(text).into_iter().filter(|word| !EMPTY.contains(&word.as_str())).take(6).collect();
    if words.iter().map(String::len).sum::<usize>() < 3 {
        return Err(Error::validation(Some("q".into()), "BUYER_NAME_TOO_SHORT"));
    }
    Ok(all(words.iter().map(|word| {
        let alike = ALIKE.iter().find(|alike| alike.contains(&word.as_str()));
        has_any("nombre_entidad", alike.map_or(vec![word.as_str()], |alike| alike.to_vec()))
    })))
}

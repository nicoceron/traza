//! Public bodies as their contracts name them, one by account.

use std::collections::BTreeMap;

use traza_kit::Result;
use traza_net::{
    Expr, Rec, Select,
    lake::{all, has, one_of},
};
use traza_web::App;

use super::{ROWS, Table, too_many};
use crate::{
    buyers::search::usual_name,
    contracts::{company, spellings},
    places,
    portal::{self, CONTRACTS, FRESH, publication},
};

/// The buyer of some contracts.
pub struct Body {
    /// Its account in SECOP II.
    pub code: String,
    /// The most used first.
    pub names: Vec<String>,
    pub nit: Option<String>,
    pub city: Option<String>,
    pub department: Option<String>,
    pub(super) table: Table,
}

/// Accounts that one question carries, so that its address stays short.
const BATCH: usize = 100;

/// Bodies with these accounts, with every name they have used.
pub async fn bodies_of(app: &App, codes: &[String]) -> Result<Vec<Body>> {
    let mut out = Vec::new();
    for batch in codes.chunks(BATCH) {
        out.extend(read(app, one_of("codigo_entidad", numbers(batch))).await?);
    }
    Ok(out)
}

/// Bodies whose name has all these words.
pub async fn named(app: &App, words: &[String]) -> Result<Vec<Body>> {
    read(app, all(words.iter().map(|word| has("nombre_entidad", word)))).await
}

/// Buying units of the body with a tax number.
pub async fn numbered(app: &App, nit: &str) -> Result<Vec<Body>> {
    read(app, one_of("nit_entidad", numbers(&spellings(nit)))).await
}

fn numbers(texts: &[String]) -> Vec<i64> {
    texts.iter().filter_map(|text| text.parse().ok()).collect()
}

async fn read(app: &App, wanted: Expr) -> Result<Vec<Body>> {
    let who = ["codigo_entidad", "nombre_entidad", "nit_entidad", "departamento", "ciudad"];
    let select = Select::from(CONTRACTS)
        .columns(who)
        .group(who)
        .count("filas")
        .filter(wanted)
        .desc("filas")
        .limit(ROWS + 1)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    if !rows.evidence.complete {
        return Err(too_many());
    }
    let version = publication(app, CONTRACTS, 3600).await?.version();
    let mut found: BTreeMap<String, Vec<&Rec>> = BTreeMap::new();
    for row in &rows {
        // Without an account nothing tells the body apart.
        if let Some(code) = row.string("codigo_entidad") {
            found.entry(code).or_default().push(row);
        }
    }
    let body = |(code, rows_of_body): (String, Vec<&Rec>)| {
        let first = |column: &str| rows_of_body.iter().find_map(|row| row.text(column));
        let mut names: BTreeMap<String, u64> = BTreeMap::new();
        for row in &rows_of_body {
            if let Some(name) = row.string("nombre_entidad") {
                *names.entry(name).or_default() += row.integer("filas").unwrap_or(0).unsigned_abs();
            }
        }
        Body {
            code,
            names: usual_name(names),
            nit: rows_of_body.iter().find_map(|row| company(row, "nit_entidad")),
            city: first("ciudad").map(places::town),
            department: first("departamento").map(places::usual),
            table: Table {
                asset: format!("{}:{CONTRACTS}", traza_net::lake::PORTAL),
                version: version.clone(),
                page: portal::page(CONTRACTS),
                read_at: rows.evidence.fetched_at,
            },
        }
    };
    Ok(found.into_iter().map(body).filter(|body| !body.names.is_empty()).collect())
}

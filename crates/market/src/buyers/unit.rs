//! What a buying unit is called and where it is, for the pages that are not about its contracts.

use std::collections::BTreeMap;

use traza_kit::Result;
use traza_net::{Evidence, Select};
use traza_web::App;

use super::search::{rows_of, usual_name};
use crate::{
    places,
    portal::{self, CONTRACTS, FRESH},
};

pub struct Unit {
    /// The most used name first.
    pub names: Vec<String>,
    pub place: Option<String>,
    /// Usual name of its department.
    pub department: Option<String>,
    pub evidence: Evidence,
}

/// The unit with this key, unless it never signed a contract.
pub async fn unit(app: &App, key: &str) -> Result<Option<Unit>> {
    let who = ["nombre_entidad", "ciudad", "departamento"];
    let select = Select::from(CONTRACTS)
        .columns(who)
        .group(who)
        .count("filas")
        .filter(rows_of(&[key.to_owned()], false, "nombre_entidad"))
        .desc("filas")
        .limit(100)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let mut names: BTreeMap<String, u64> = BTreeMap::new();
    for row in &rows {
        if let Some(name) = row.string("nombre_entidad") {
            *names.entry(name).or_default() += row.integer("filas").unwrap_or(0).unsigned_abs();
        }
    }
    let most = rows.first();
    let department = most.and_then(|row| row.known("departamento"));
    let place = most.and_then(|row| places::located(row.known("ciudad"), department));
    let department = department.map(places::usual);
    let names = usual_name(names);
    let found = !names.is_empty();
    Ok(found.then_some(Unit { names, place, department, evidence: rows.evidence }))
}

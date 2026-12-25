//! Extensions and additions of the contracts a page shows.

use std::collections::BTreeMap;

use chrono::NaiveDate;
use rust_decimal::Decimal;
use traza_kit::Result;
use traza_net::{Select, lake::one_of};
use traza_web::App;

use crate::{
    contracts::Contract,
    portal::{self, CHANGES, FRESH},
};

const LIMIT: u32 = 500;

pub struct Change {
    /// Day it was approved. `None` while it is only a request.
    pub approved: Option<NaiveDate>,
    pub days: i64,
    pub value: Decimal,
}

/// Changes by contract, oldest first.
pub async fn changes(app: &App, contracts: &[Contract]) -> Result<BTreeMap<String, Vec<Change>>> {
    let mut found: BTreeMap<String, Vec<Change>> = BTreeMap::new();
    if contracts.is_empty() {
        return Ok(found);
    }
    let select = Select::from(CHANGES)
        .columns(["id_contrato", "fecha_de_aprobacion", "dias_extendidos", "valor_modificacion"])
        .filter(one_of("id_contrato", contracts.iter().map(|contract| contract.id.as_str())))
        .asc("id_contrato")
        .limit(LIMIT)
        .fresh(FRESH);
    for row in &portal::read(app, &select).await? {
        let Some(contract) = row.string("id_contrato") else { continue };
        found.entry(contract).or_default().push(Change {
            approved: row.date("fecha_de_aprobacion"),
            days: row.integer("dias_extendidos").unwrap_or(0),
            value: row.decimal("valor_modificacion").unwrap_or_default(),
        });
    }
    for changes in found.values_mut() {
        changes.sort_by_key(|change| (change.approved.is_none(), change.approved));
    }
    Ok(found)
}

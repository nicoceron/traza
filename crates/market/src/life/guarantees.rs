//! What insures a contract. The table also names who benefits, which can be a person, and those
//! columns are never asked for.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::Serialize;
use traza_kit::Result;
use traza_net::{Rec, Select};
use traza_web::App;

use super::{About, about};
use crate::{names::sentence, portal::GUARANTEES};

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Guarantee {
    /// What it answers for.
    pub covers: String,
    pub number: Option<String>,
    pub insurer: Option<String>,
    pub value: Option<Decimal>,
    pub made: Option<NaiveDate>,
    pub until: Option<NaiveDate>,
    pub state: Option<String>,
}

impl Guarantee {
    fn read(row: &Rec) -> Option<Self> {
        let covers = ["subtipopoliza", "tipopoliza"].iter().find_map(|name| row.known(name));
        Some(Self {
            covers: sentence(covers.unwrap_or("Garantía")),
            number: row.known("numeropoliza").map(str::to_owned),
            insurer: row.known("aseguradora").map(str::to_owned),
            value: row.decimal("valor").filter(|value| !value.is_zero()),
            made: ["fechaenviopoliza", "fechadecreacionpoliza"]
                .iter()
                .find_map(|name| row.date(name)),
            until: row.date("fechafinpoliza"),
            state: row.known("estado").map(sentence),
        })
    }
}

/// Guarantees of some contracts, the one that ends first at the top.
pub async fn guarantees(app: &App, contracts: &[String]) -> Result<About<Guarantee>> {
    let select = Select::from(GUARANTEES).columns([
        "id_contrato",
        "numeropoliza",
        "tipopoliza",
        "subtipopoliza",
        "estado",
        "aseguradora",
        "valor",
        "fechafinpoliza",
        "fechadecreacionpoliza",
        "fechaenviopoliza",
    ]);
    let mut found = about(app, select, "id_contrato", contracts, Guarantee::read).await?;
    for guarantees in found.of.values_mut() {
        guarantees.sort_by(|a, b| {
            let key = |one: &Guarantee| (one.until.is_none(), one.until);
            key(a).cmp(&key(b)).then_with(|| a.covers.cmp(&b.covers))
        });
        guarantees.dedup();
    }
    Ok(found)
}

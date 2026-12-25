//! What the body planned to receive and what it says that arrived.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::Serialize;
use traza_kit::Result;
use traza_net::{Rec, Select};
use traza_web::App;

use super::{About, about};
use crate::{names::sentence, portal::PROGRESS};

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Delivery {
    pub name: String,
    pub due: Option<NaiveDate>,
    pub came: Option<NaiveDate>,
    /// Percentages of the whole contract.
    pub planned: Option<Decimal>,
    pub real: Option<Decimal>,
}

impl Delivery {
    fn read(row: &Rec) -> Option<Self> {
        let name = ["descripci_n", "nombreplan"].iter().find_map(|name| row.known(name));
        Some(Self {
            name: name.map_or_else(|| "Entrega".into(), sentence),
            due: row.date("fechadeentregaesperada"),
            came: row.date("fechadeentregareal"),
            planned: row.decimal("porcentajedeavanceesperado"),
            real: row.decimal("porcentaje_de_avance_real"),
        })
    }
}

/// Deliveries of some contracts in the order in which they were planned.
pub async fn progress(app: &App, contracts: &[String]) -> Result<About<Delivery>> {
    let select = Select::from(PROGRESS).columns([
        "identificadorcontrato",
        "nombreplan",
        "descripci_n",
        "porcentajedeavanceesperado",
        "porcentaje_de_avance_real",
        "fechadeentregaesperada",
        "fechadeentregareal",
    ]);
    let mut found = about(app, select, "identificadorcontrato", contracts, Delivery::read).await?;
    for deliveries in found.of.values_mut() {
        deliveries.sort_by_key(|one| (one.due.is_none(), one.due, one.planned));
        deliveries.dedup();
    }
    Ok(found)
}

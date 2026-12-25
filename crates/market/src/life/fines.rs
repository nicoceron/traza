//! Fines that a body published about one of its contracts.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::Serialize;
use traza_kit::Result;
use traza_net::{Rec, Select};
use traza_web::App;

use super::{About, about, reason};
use crate::{lists::SECOP2, names::sentence};

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Fine {
    pub kind: String,
    pub act: Option<String>,
    pub on: Option<NaiveDate>,
    pub value: Option<Decimal>,
    pub state: Option<String>,
    pub why: Option<String>,
}

impl Fine {
    fn read(row: &Rec) -> Option<Self> {
        let kind = ["tipo_de_sancion", "tipo"].iter().find_map(|name| row.known(name));
        Some(Self {
            kind: sentence(kind.unwrap_or("Sanción")),
            act: row.known("numero_de_acto").map(str::to_owned),
            on: row.date("fecha_evento"),
            value: row.decimal("valor").filter(|value| !value.is_zero()),
            state: row.known("estado").map(str::to_owned),
            why: reason(row, &["descripcion_otro_tipo_de"]),
        })
    }
}

pub async fn fines(app: &App, contracts: &[String]) -> Result<About<Fine>> {
    let select = Select::from(SECOP2).columns([
        "id_contrato",
        "tipo",
        "tipo_de_sancion",
        "numero_de_acto",
        "fecha_evento",
        "valor",
        "estado",
        "descripcion_otro_tipo_de",
    ]);
    let mut found = about(app, select, "id_contrato", contracts, Fine::read).await?;
    for fines in found.of.values_mut() {
        fines.sort_by_key(|fine| (fine.on.is_none(), fine.on));
        fines.dedup();
    }
    Ok(found)
}

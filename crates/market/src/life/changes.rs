//! More time and more money for a contract that was already signed.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::Serialize;
use traza_kit::{Result, fmt};
use traza_net::{Rec, Select};
use traza_web::App;

use super::{About, about, reason};
use crate::portal::CHANGES;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Change {
    /// Identifier of the change, which the source repeats with every version of the contract.
    pub id: Option<String>,
    pub asked: Option<NaiveDate>,
    /// Day it was approved. `None` while it is only a request.
    pub approved: Option<NaiveDate>,
    pub days: i64,
    pub value: Decimal,
    pub why: Option<String>,
}

impl Change {
    fn read(row: &Rec) -> Option<Self> {
        Some(Self {
            id: row.string("identificador_modificacion"),
            asked: row.date("fecha_creacion"),
            approved: row.date("fecha_de_aprobacion"),
            days: row.integer("dias_extendidos").unwrap_or(0),
            value: row.decimal("valor_modificacion").unwrap_or_default(),
            why: reason(row, &["proposito_modificacion", "descripcion"]),
        })
    }

    /// `30 días más y $ 4.100.000 adicionales`, or nothing when it changed something else.
    pub fn brief(&self) -> Option<String> {
        let days = match self.days {
            1.. => Some(format!("{} más", fmt::count(self.days, "día", "días"))),
            ..0 => Some(format!("{} menos", fmt::count(-self.days, "día", "días"))),
            0 => None,
        };
        let value = match self.value {
            value if value > Decimal::ZERO => Some(format!("{} adicionales", fmt::cop(value))),
            value if value < Decimal::ZERO => Some(format!("{} menos", fmt::cop(-value))),
            _ => None,
        };
        match (days, value) {
            (Some(days), Some(value)) => Some(format!("{days} y {value}")),
            (days, value) => days.or(value),
        }
    }
}

/// Changes of some contracts, the oldest first and the requests at the end.
pub async fn changes(app: &App, contracts: &[String]) -> Result<About<Change>> {
    let select = Select::from(CHANGES).columns([
        "id_contrato",
        "identificador_modificacion",
        "fecha_creacion",
        "fecha_de_aprobacion",
        "dias_extendidos",
        "valor_modificacion",
        "proposito_modificacion",
        "descripcion",
    ]);
    let mut found = about(app, select, "id_contrato", contracts, Change::read).await?;
    for changes in found.of.values_mut() {
        // Of the same change, the row that says when it was approved comes first and stays.
        changes.sort_by_key(|change| (change.approved.is_none(), change.approved, change.asked));
        let mut seen = std::collections::HashSet::new();
        changes.retain(|change| change.id.as_ref().is_none_or(|id| seen.insert(id.clone())));
    }
    Ok(found)
}

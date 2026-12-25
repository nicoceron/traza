//! Contracts that stopped for a while.

use chrono::NaiveDate;
use serde::Serialize;
use traza_kit::{Result, text::fold};
use traza_net::{Rec, Select};
use traza_web::App;

use super::{About, about, reason};
use crate::portal::PAUSES;

/// One act that stopped a contract or let it go on.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Pause {
    pub stops: bool,
    pub on: NaiveDate,
    pub why: Option<String>,
}

/// A stretch in which a contract was stopped. Without an end, it still is.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Stop {
    pub from: NaiveDate,
    pub until: Option<NaiveDate>,
}

impl Pause {
    fn read(row: &Rec) -> Option<Self> {
        let kind = fold(row.known("tipo")?);
        let stops = kind.contains("suspen");
        if !stops && !["reanud", "reinic"].iter().any(|word| kind.contains(word)) {
            return None;
        }
        let on = row.date("fecha_de_aprobacion").or_else(|| row.date("fecha_de_creacion"))?;
        Some(Self { stops, on, why: reason(row, &["proposito_de_la_modificacion"]) })
    }
}

/// Stops and returns of some contracts, in the order in which they happened.
pub async fn pauses(app: &App, contracts: &[String]) -> Result<About<Pause>> {
    let select = Select::from(PAUSES).columns([
        "id_contrato",
        "tipo",
        "proposito_de_la_modificacion",
        "fecha_de_aprobacion",
        "fecha_de_creacion",
    ]);
    let mut found = about(app, select, "id_contrato", contracts, Pause::read).await?;
    for pauses in found.of.values_mut() {
        pauses.sort_by_key(|pause| (pause.on, !pause.stops));
        pauses.dedup();
    }
    Ok(found)
}

/// The stretches that those acts leave. A second stop before going on makes the first longer.
pub fn stops(pauses: &[Pause]) -> Vec<Stop> {
    let mut out: Vec<Stop> = Vec::new();
    for pause in pauses {
        let open = out.last_mut().filter(|stop| stop.until.is_none());
        match (pause.stops, open) {
            (true, None) => out.push(Stop { from: pause.on, until: None }),
            (false, Some(stop)) => stop.until = Some(pause.on),
            _ => {}
        }
    }
    out
}

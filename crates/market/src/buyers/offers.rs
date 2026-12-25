//! How many companies offer when a body asks for offers. The ones that it hires directly have no
//! closing day, so they do not count.

use std::collections::BTreeMap;

use traza_kit::{Result, time};
use traza_net::{
    Evidence, Select,
    lake::{all, gte, lt},
};
use traza_web::App;

use super::search::rows_of;
use crate::{
    payments::Span,
    portal::{self, FRESH, PROCESSES},
};

/// Processes that a body needs before Traza says how many offers it usually gets.
pub const LEAST: u64 = 5;

/// Processes by how many companies offered.
#[derive(Debug, Clone, Default)]
pub struct Tally(BTreeMap<u32, u64>);

impl Tally {
    fn add(&mut self, companies: u32, processes: u64) {
        *self.0.entry(companies).or_default() += processes;
    }

    pub fn processes(&self) -> u64 {
        self.0.values().sum()
    }

    /// Processes in which exactly so many companies offered.
    pub fn with(&self, companies: u32) -> u64 {
        self.0.get(&companies).copied().unwrap_or_default()
    }

    /// Companies that offered in half of the processes, at most.
    pub fn half(&self) -> Option<u32> {
        let wanted = self.processes().div_ceil(2);
        let mut seen = 0;
        self.0.iter().find_map(|(companies, processes)| {
            seen += processes;
            (seen >= wanted).then_some(*companies)
        })
    }
}

pub struct Offers {
    pub all: Tally,
    /// The same by the way of buying, the most used first.
    pub ways: Vec<(String, Tally)>,
    pub evidence: Evidence,
}

/// The processes of a body that stopped taking offers in the last twelve months.
pub async fn offers(app: &App, key: &str) -> Result<Offers> {
    let (from, _) = Span::Last.bounds();
    let group = ["modalidad_de_contratacion", "proveedores_unicos_con"];
    let select = Select::from(PROCESSES)
        .columns(group)
        .group(group)
        .count("filas")
        .filter(all([
            rows_of(&[key.to_owned()], true, "entidad"),
            gte("fecha_de_recepcion_de", from),
            lt("fecha_de_recepcion_de", time::today()),
        ]))
        .limit(5_000)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let mut total = Tally::default();
    let mut ways: BTreeMap<String, Tally> = BTreeMap::new();
    for row in &rows {
        let companies = row.integer("proveedores_unicos_con").and_then(|n| u32::try_from(n).ok());
        let Some(companies) = companies else { continue };
        let processes = row.integer("filas").unwrap_or_default().unsigned_abs();
        total.add(companies, processes);
        let way = row.string("modalidad_de_contratacion").unwrap_or_else(|| "Sin modalidad".into());
        ways.entry(way).or_default().add(companies, processes);
    }
    let mut ways: Vec<_> = ways.into_iter().collect();
    ways.sort_by_key(|(_, tally)| std::cmp::Reverse(tally.processes()));
    Ok(Offers { all: total, ways, evidence: rows.evidence })
}

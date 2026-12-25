//! All the municipalities, or all the departments, at the same moment.

use std::collections::BTreeMap;

use traza_kit::Result;
use traza_market::portal;
use traza_net::{
    Evidence,
    lake::{Select, Term, eq, starts},
};
use traza_territory::places::{Level, Place};
use traza_web::App;

use crate::{
    body,
    history::ALL,
    money::{Amounts, Budget},
    period::Cut,
};

/// A moment of which there are reports.
#[derive(Debug, Clone)]
pub struct Moment {
    pub cut: Cut,
    pub written: String,
    /// How many bodies reported it.
    pub bodies: i64,
}

#[derive(Debug, Clone, Copy)]
pub struct Row {
    pub place: &'static Place,
    /// Of the budget of the year.
    pub amounts: Amounts,
}

/// Every moment with reports, from the oldest to the newest.
pub async fn moments(app: &App, level: Level) -> Result<(Vec<Moment>, Evidence)> {
    let select = Select::from(portal::SPENDING)
        .columns(["periodo"])
        .field(Term::CountDistinct("codigo_entidad".into()), "entidades")
        .filter(eq("cuenta", ALL))
        .filter(starts("codigo_entidad", body::prefix(level)))
        .group(["periodo"])
        .limit(1000)
        .fresh(portal::FRESH);
    let rows = portal::read(app, &select).await?;
    let mut moments: BTreeMap<Cut, Moment> = BTreeMap::new();
    for row in &rows.rows {
        let Some(written) = row.string("periodo") else { continue };
        let Some(cut) = Cut::read(&written) else { continue };
        let bodies = row.integer("entidades").unwrap_or_default();
        let moment = moments.entry(cut).or_insert(Moment { cut, written: written.clone(), bodies });
        if moment.written < written {
            *moment = Moment { cut, written, bodies };
        }
    }
    Ok((moments.into_values().collect(), rows.evidence))
}

/// The newest moment that at least half of them reported. The last quarter has few reports until
/// its deadline, and comparing with those few would mislead.
pub fn usual(moments: &[Moment]) -> Option<&Moment> {
    let most = moments.iter().map(|moment| moment.bodies).max()?;
    moments.iter().rev().find(|moment| moment.bodies * 2 >= most)
}

/// What each one committed and paid until that moment, largest first.
pub async fn totals(app: &App, level: Level, moment: &Moment) -> Result<(Vec<Row>, Evidence)> {
    let columns = ["codigo_entidad", Budget::COLUMNS[0], Budget::COLUMNS[1]];
    let select = Amounts::ask(Select::from(portal::SPENDING).columns(columns))
        .filter(eq("cuenta", ALL))
        .filter(eq("periodo", &moment.written))
        .filter(starts("codigo_entidad", body::prefix(level)))
        .group(columns)
        .limit(20_000)
        .fresh(portal::FRESH);
    let rows = portal::read(app, &select).await?;
    let mut totals: BTreeMap<&'static str, Row> = BTreeMap::new();
    for row in &rows.rows {
        let place = row.text("codigo_entidad").and_then(body::place);
        let Some(place) = place.filter(|_| Budget::read(row) == Budget::This) else { continue };
        let known = totals.entry(place.code).or_insert(Row { place, amounts: Amounts::default() });
        known.amounts += Amounts::read(row);
    }
    let mut found: Vec<Row> = totals.into_values().filter(|row| !row.amounts.is_zero()).collect();
    found.sort_by_key(|row| std::cmp::Reverse(row.amounts.committed));
    Ok((found, rows.evidence))
}

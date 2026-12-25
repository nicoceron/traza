//! Categories that companies of one economic activity have sold to the State.

use std::collections::BTreeMap;

use traza_kit::Result;
use traza_net::{
    Evidence, Select,
    lake::{all, any, null, one_of},
};
use traza_web::App;

use crate::{
    companies::directory,
    contracts::NOT_BOUGHT,
    portal::{self, CONTRACTS, FRESH},
    unspsc::Class,
};

/// Companies that one question to the contracts can name.
const COMPANIES: u32 = 200;

pub struct Sold {
    pub companies: usize,
    /// The question to the registry. It is not complete when more companies have the activity.
    pub registry: Evidence,
    /// The contracts are another table, which can fail on its own.
    pub bought: Result<Bought>,
}

pub struct Bought {
    /// Families with their contracts, most frequent first.
    pub families: Vec<(Class, u64)>,
    pub evidence: Option<Evidence>,
}

/// Looks at the companies that renewed their registration most recently.
pub async fn sold_by(app: &App, activity: &str) -> Result<Sold> {
    let found = directory::latest(app, activity, COMPANIES).await?;
    let mut companies: Vec<String> =
        found.companies.into_iter().map(|company| company.nit).collect();
    companies.sort_unstable();
    companies.dedup();
    let count = companies.len();
    let bought = if count == 0 {
        Ok(Bought { families: Vec::new(), evidence: None })
    } else {
        bought_from(app, companies).await
    };
    Ok(Sold { companies: count, registry: found.evidence, bought })
}

async fn bought_from(app: &App, companies: Vec<String>) -> Result<Bought> {
    let bought = any([null("estado_contrato"), !one_of("estado_contrato", NOT_BOUGHT)]);
    let select = Select::from(CONTRACTS)
        .columns(["codigo_de_categoria_principal"])
        .group(["codigo_de_categoria_principal"])
        .count("filas")
        .filter(all([one_of("documento_proveedor", companies), bought]))
        .desc("filas")
        .limit(500)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let families = families(rows.rows.iter().filter_map(|row| {
        let class = Class::parse(row.text("codigo_de_categoria_principal")?)?;
        Some((class, row.integer("filas").unwrap_or(0).max(0) as u64))
    }));
    Ok(Bought { families, evidence: Some(rows.evidence) })
}

/// Adds up classes by family, most frequent first.
pub fn families(classes: impl Iterator<Item = (Class, u64)>) -> Vec<(Class, u64)> {
    let mut families: BTreeMap<Class, u64> = BTreeMap::new();
    for (class, count) in classes {
        *families.entry(class.family()).or_default() += count;
    }
    let mut out: Vec<(Class, u64)> = families.into_iter().collect();
    out.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    out
}

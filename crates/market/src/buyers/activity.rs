//! Categories that companies of one economic activity have sold to the State.

use std::collections::BTreeMap;

use traza_kit::Result;
use traza_net::{
    Lake, Select,
    lake::{all, any, eq, null, one_of},
};

use crate::{
    contracts::{NOT_BOUGHT, company},
    portal::{self, CONTRACTS, FRESH, REGISTRY},
    unspsc::Class,
};

/// Companies that one question to the contracts can name.
const COMPANIES: u32 = 200;

pub struct Sold {
    pub companies: usize,
    /// Whether every company with that activity was looked at.
    pub complete: bool,
    /// Families with their contracts, most frequent first. The contracts are another table, which
    /// can fail on its own.
    pub classes: Result<Vec<(Class, u64)>>,
}

/// Looks at the companies that renewed their registration most recently.
pub async fn sold_by(lake: &Lake, activity: &str) -> Result<Sold> {
    let select = Select::from(REGISTRY)
        .columns(["nit", "ultimo_ano_renovado"])
        .filter(all([
            eq("cod_ciiu_act_econ_pri", activity),
            eq("codigo_categoria_matricula", "01"),
            eq("estado_matricula", "ACTIVA"),
        ]))
        .desc("ultimo_ano_renovado")
        .asc("nit")
        .limit(COMPANIES)
        .fresh(FRESH);
    let rows = portal::read(lake, &select).await?;
    let mut companies: Vec<String> =
        rows.rows.iter().filter_map(|row| company(row, "nit")).collect();
    companies.sort_unstable();
    companies.dedup();
    let count = companies.len();
    let classes = if count == 0 { Ok(Vec::new()) } else { classes_of(lake, companies).await };
    Ok(Sold { companies: count, complete: rows.evidence.complete, classes })
}

async fn classes_of(lake: &Lake, companies: Vec<String>) -> Result<Vec<(Class, u64)>> {
    let bought = any([null("estado_contrato"), !one_of("estado_contrato", NOT_BOUGHT)]);
    let select = Select::from(CONTRACTS)
        .columns(["codigo_de_categoria_principal"])
        .group(["codigo_de_categoria_principal"])
        .count("filas")
        .filter(all([one_of("documento_proveedor", companies), bought]))
        .desc("filas")
        .limit(500)
        .fresh(FRESH);
    let rows = portal::read(lake, &select).await?;
    Ok(families(rows.rows.iter().filter_map(|row| {
        let class = Class::parse(row.text("codigo_de_categoria_principal")?)?;
        Some((class, row.integer("filas").unwrap_or(0).max(0) as u64))
    })))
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

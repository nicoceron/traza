//! Shops and branches that a company keeps in the business registry.

use chrono::NaiveDate;
use traza_kit::{Result, text::fold};
use traza_net::{Evidence, Rec, Select, lake::one_of};
use traza_web::App;

use super::directory::compact_date;
use crate::{
    contracts::spellings,
    places::town,
    portal::{self, FRESH, SHOPS},
};

const LIMIT: u32 = 100;

pub struct Shop {
    pub name: String,
    /// Chamber of commerce that registered it.
    pub chamber: Option<String>,
    /// State of the registration, as written.
    pub status: Option<String>,
    pub open: bool,
    /// CIIU code.
    pub activity: Option<String>,
    pub since: Option<NaiveDate>,
    pub renewed: Option<i64>,
}

pub struct Shops {
    /// Open ones first.
    pub shops: Vec<Shop>,
    pub complete: bool,
    pub evidence: Evidence,
}

/// The shops whose owner has a tax number.
pub async fn shops(app: &App, nit: &str) -> Result<Shops> {
    let select = Select::from(SHOPS)
        .columns([
            "razon_social",
            "camara_comercio",
            "estado_matricula",
            "cod_ciiu_act_econ_pri",
            "fecha_matricula",
            "ultimo_ano_renovado",
        ])
        .filter(one_of("nit_propietario", spellings(nit)))
        .asc("razon_social")
        .limit(LIMIT)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let mut shops: Vec<Shop> = rows.rows.iter().filter_map(Shop::read).collect();
    shops.sort_by_key(|shop| !shop.open);
    Ok(Shops { shops, complete: rows.evidence.complete, evidence: rows.evidence })
}

impl Shop {
    fn read(row: &Rec) -> Option<Self> {
        let status = row.string("estado_matricula");
        Some(Self {
            name: row.string("razon_social")?,
            chamber: row.string("camara_comercio").map(|name| town(&name)),
            open: status.as_deref().is_some_and(|status| fold(status) == "activa"),
            status,
            activity: row.string("cod_ciiu_act_econ_pri"),
            since: row.text("fecha_matricula").and_then(compact_date),
            renewed: row.integer("ultimo_ano_renovado"),
        })
    }
}

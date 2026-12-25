//! Purchases that buyers have announced: processes open today and plans for this year and the
//! next. They are shown beside past contracts and never matched with them.

use chrono::{Datelike, NaiveDate, TimeDelta};
use rust_decimal::Decimal;
use traza_cases::buyer::{Observation, Phase};
use traza_kit::{Result, text::fold, time};
use traza_net::{
    Evidence, Expr, Rec, Select,
    lake::{all, any, eq, gte, has, null, one_of, starts},
};
use traza_web::App;

use super::{
    records,
    rhythm::Month,
    search::{self, Search},
};
use crate::{
    contracts::company,
    places,
    portal::{self, FRESH, PLANS, PROCESSES},
};

const LIMIT: u32 = 200;

/// One announced purchase.
#[derive(Debug, Clone)]
pub struct Announcement {
    pub record: Observation,
    /// Key of the buying unit, the same one its contracts use.
    pub buyer: String,
    /// Base price of a process or planned value of a plan, in pesos.
    pub price: Option<Decimal>,
    pub way: Option<String>,
    /// Last day to answer, when the process publishes one.
    pub closes: Option<NaiveDate>,
    /// Month in which a plan expects to start.
    pub month: Option<Month>,
}

pub struct Announced {
    pub items: Vec<Announcement>,
    pub evidence: Evidence,
}

impl Announced {
    /// Those of one buying unit.
    #[must_use]
    pub fn only(mut self, buyer: &str) -> Self {
        self.items.retain(|item| item.buyer == buyer);
        self
    }
}

const PROCESS_COLUMNS: [&str; 15] = [
    ":id",
    "id_del_proceso",
    "entidad",
    "nit_entidad",
    "codigo_entidad",
    "departamento_entidad",
    "ciudad_entidad",
    "descripci_n_del_procedimiento",
    "codigo_principal_de_categoria",
    "estado_del_procedimiento",
    "fecha_de_publicacion_del",
    "fecha_de_recepcion_de",
    "precio_base",
    "modalidad_de_contratacion",
    "urlproceso",
];

const PLAN_COLUMNS: [&str; 13] = [
    ":id",
    "identificador_unico",
    "nombre_entidad",
    "nit_entidad",
    "codigo_entidad",
    "descripcion",
    "categorias_unspsc",
    "fecha_esperada_de_inicio",
    "fecha_esperada_de_recepcion",
    "valor_total_esperado",
    "modalidad",
    "annio",
    "url_proceso",
];

/// Processes open today that match a search, the first to close first.
pub async fn processes(app: &App, search: &Search) -> Result<Announced> {
    let mut parts = words(search, "descripci_n_del_procedimiento");
    if let Some(class) = &search.class {
        parts.push(starts("codigo_principal_de_categoria", &format!("V1.{class}")));
    }
    if let Some(names) = search.department.as_deref().and_then(places::published) {
        parts.push(one_of("departamento_entidad", names));
    }
    open(app, parts).await
}

/// Processes that one buying unit has open today, in the same order.
pub async fn processes_of(app: &App, buyer: &str) -> Result<Announced> {
    open(app, vec![search::rows_of(&[buyer.to_owned()], true, "entidad")]).await
}

async fn open(app: &App, mut parts: Vec<Expr>) -> Result<Announced> {
    let today = time::today();
    parts.push(eq("estado_de_apertura_del_proceso", "Abierto"));
    parts.push(gte("fecha_de_publicacion_del", today - TimeDelta::days(365)));
    parts.push(any([null("fecha_de_recepcion_de"), gte("fecha_de_recepcion_de", today)]));
    let select = Select::from(PROCESSES)
        .columns(PROCESS_COLUMNS)
        .filter(all(parts))
        .desc("fecha_de_publicacion_del")
        .asc(":id")
        .limit(LIMIT)
        .fresh(FRESH);
    let mut found = read(app, &select, Phase::Processes, |row| Details {
        name: "entidad",
        price: row.decimal("precio_base"),
        way: row.string("modalidad_de_contratacion"),
        closes: row.date("fecha_de_recepcion_de"),
        month: None,
    })
    .await?;
    found.items.sort_by_key(|item| (item.closes.is_none(), item.closes));
    Ok(found)
}

/// Plans of this year and the next that match a search and have not started yet, soonest
/// first. Plans do not say in which department the buyer is.
pub async fn plans(app: &App, search: &Search) -> Result<Announced> {
    planned(app, search, LIMIT).await
}

/// The same with enough of them to tell which ones are new.
pub async fn every_plan(app: &App, search: &Search) -> Result<Announced> {
    planned(app, search, 10 * LIMIT).await
}

async fn planned(app: &App, search: &Search, limit: u32) -> Result<Announced> {
    let today = time::today();
    let mut parts = words(search, "descripcion");
    if let Some(class) = &search.class {
        let digits = class.digits();
        parts.push(any([
            starts("categorias_unspsc", digits),
            starts("categorias_unspsc", &format!("V1.{digits}")),
            has("categorias_unspsc", &format!(";{digits}")),
        ]));
    }
    parts.push(gte("annio", i64::from(today.year())));
    let select = Select::from(PLANS)
        .columns(PLAN_COLUMNS)
        .filter(all(parts))
        .asc("annio")
        .asc(":id")
        .limit(limit)
        .fresh(FRESH);
    let mut found = read(app, &select, Phase::Plans, |row| Details {
        name: "nombre_entidad",
        price: row.decimal("valor_total_esperado"),
        way: row.string("modalidad"),
        closes: None,
        month: expected(row),
    })
    .await?;
    let this_month = Month::of(today);
    found.items.retain(|item| item.month.is_none_or(|month| month >= this_month));
    found.items.sort_by_key(|item| (item.month.is_none(), item.month));
    Ok(found)
}

/// The year of the plan and the month it names.
fn expected(row: &Rec) -> Option<Month> {
    let year = i32::try_from(row.integer("annio")?).ok()?;
    let name = fold(row.known("fecha_esperada_de_inicio")?);
    let january = Month::of(NaiveDate::from_ymd_opt(year, 1, 1)?);
    (0..12).map(|months| january.plus(months)).find(|month| month.name() == name)
}

fn words(search: &Search, column: &str) -> Vec<Expr> {
    search.needles().iter().map(|word| has(column, word)).collect()
}

/// What a page shows besides the published record.
struct Details {
    /// Column with the name of the buyer.
    name: &'static str,
    price: Option<Decimal>,
    way: Option<String>,
    closes: Option<NaiveDate>,
    month: Option<Month>,
}

async fn read(
    app: &App,
    select: &Select,
    phase: Phase,
    details: impl Fn(&Rec) -> Details,
) -> Result<Announced> {
    let answer = portal::read(app, select).await?;
    let fields = records::fields(phase);
    let items = answer
        .rows
        .iter()
        .filter_map(|row| {
            // A row without its basic facts cannot be shown or saved.
            let record = fields.observe(phase, row).ok()?;
            let more = details(row);
            let account = row.string("codigo_entidad");
            let nit = company(row, "nit_entidad");
            Some(Announcement {
                buyer: search::key(account, nit.as_deref(), row.known(more.name)?),
                record,
                price: more.price.filter(|price| !price.is_zero()),
                way: more.way,
                closes: more.closes,
                month: more.month,
            })
        })
        .collect();
    Ok(Announced { items, evidence: answer.evidence })
}

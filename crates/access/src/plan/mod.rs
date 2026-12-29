//! What each plan of the hosted service includes, and how much of it a workspace has used. The
//! numbers live in `plans.toml`, or in the file that `TRAZA_PLANS` names.

mod compared;
pub(crate) mod meter;
mod parts;
pub(crate) mod term;

use std::{fmt::Display, fs, path::Path, sync::OnceLock};

use serde::Deserialize;
use traza_kit::{Error, Result, choice};

pub use compared::{Compared, admit_company, compare, give_back, uncounted};
pub use meter::{AGAIN, Allowance, Use, admit, allowance, download, room, rows, spend, uses};
pub(crate) use meter::{admit_in, amount, count_call, people, thing};
pub(crate) use parts::{assistant, programs};
pub use parts::{notices, opens, product};

choice! {
    /// What a plan counts.
    pub enum Measure {
        People = "people" => "Personas",
        Watched = "watched" => "Lo que Traza sigue por ustedes",
        Checks = "checks" => "Empresas comparadas con listas",
        Rows = "rows" => "Filas descargadas",
        Questions = "questions" => "Preguntas al asistente",
        Calls = "calls" => "Respuestas a otros programas",
        Files = "files" => "Espacio para documentos",
    }
}

impl Measure {
    /// Whether it starts again each month.
    pub const fn monthly(self) -> bool {
        matches!(self, Self::Checks | Self::Rows | Self::Calls | Self::Questions)
    }
}

choice! {
    /// A part of Traza that a plan can include.
    pub enum Product {
        Buyer = "entidad" => "Cómo compra, cambia y paga cada entidad",
        Market = "mercado" => "Planes de compra, procesos abiertos, ofertas y ganadores",
        Contract = "contrato" => "La vida de cada contrato después de la firma",
        Place = "municipio" => "Dinero público y contratos de cada municipio",
        Company = "empresa" => "Todo lo publicado sobre una empresa en un informe",
        Everything = "estado" => "Una empresa buscada en todas las tablas del Atlas",
    }
}

/// One plan, as `plans.toml` writes it.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    pub id: String,
    pub name: String,
    pub line: String,
    pub usd_month: i64,
    pub usd_year: i64,
    pub cop_month: i64,
    pub cop_year: i64,
    people: i64,
    watched: i64,
    checks_month: i64,
    rows_month: i64,
    calls_month: i64,
    questions_month: i64,
    files_gb: f64,
    /// An assistant of their own can be connected.
    pub assistant: bool,
    /// Signed notices go to other programs.
    pub notices: bool,
    products: Vec<Product>,
}

impl Plan {
    /// How much of something the plan includes, in bytes for the files.
    pub const fn most(&self, what: Measure) -> i64 {
        match what {
            Measure::People => self.people,
            Measure::Watched => self.watched,
            Measure::Checks => self.checks_month,
            Measure::Rows => self.rows_month,
            Measure::Calls => self.calls_month,
            Measure::Questions => self.questions_month,
            Measure::Files => (self.files_gb * 1e9) as i64,
        }
    }

    pub fn includes(&self, product: Product) -> bool {
        plans().sold(product) && self.products.contains(&product)
    }

    /// Price in dollars.
    pub const fn usd(&self, every: Every) -> i64 {
        match every {
            Every::Month => self.usd_month,
            Every::Year => self.usd_year,
        }
    }

    /// Price in pesos.
    pub const fn cop(&self, every: Every) -> i64 {
        match every {
            Every::Month => self.cop_month,
            Every::Year => self.cop_year,
        }
    }
}

choice! {
    /// How often a plan is paid.
    #[derive(Default)]
    pub enum Every {
        #[default]
        Month = "month" => "al mes",
        Year = "year" => "al año",
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Trial {
    plan: String,
    days: i64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Free {
    /// Rows of each download.
    pub rows: i64,
    /// Public bodies followed by email.
    pub watched: i64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Before {
    plan: String,
    usd_month: i64,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Sold {
    entidad: bool,
    mercado: bool,
    contrato: bool,
    municipio: bool,
    empresa: bool,
    estado: bool,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Plans {
    /// Prices in pesos can be shown, because someone can send the invoice.
    pub pesos: bool,
    /// What a contract outside the plans costs at least. Without it no price is named.
    pub custom_usd_year: Option<i64>,
    trial: Trial,
    pub free: Free,
    before: Before,
    products: Sold,
    /// From the smallest to the largest.
    #[serde(rename = "plan")]
    pub all: Vec<Plan>,
}

impl Plans {
    pub fn find(&self, id: &str) -> Option<&Plan> {
        self.all.iter().find(|plan| plan.id == id)
    }

    /// The plan that a new workspace tries, and for how many days.
    pub fn trial(&self) -> (&Plan, i64) {
        (self.named(&self.trial.plan), self.trial.days)
    }

    /// What people who subscribed before there were plans have, and its price in dollars.
    pub fn before(&self) -> (&Plan, i64) {
        (self.named(&self.before.plan), self.before.usd_month)
    }

    pub const fn sold(&self, product: Product) -> bool {
        match product {
            Product::Buyer => self.products.entidad,
            Product::Market => self.products.mercado,
            Product::Contract => self.products.contrato,
            Product::Place => self.products.municipio,
            Product::Company => self.products.empresa,
            Product::Everything => self.products.estado,
        }
    }

    /// Place of a plan among all of them, from the smallest.
    pub fn rank(&self, plan: &Plan) -> usize {
        self.all.iter().position(|one| one.id == plan.id).unwrap_or_default()
    }

    /// The smallest plan that has something.
    pub fn first(&self, has: impl Fn(&Plan) -> bool) -> Option<&Plan> {
        self.all.iter().find(|plan| has(plan))
    }

    fn named(&self, id: &str) -> &Plan {
        self.find(id).expect("plans.toml names its own plans")
    }
}

/// The plans that come with this version of Traza.
const OWN: &str = include_str!("../../plans.toml");
static PLANS: OnceLock<Plans> = OnceLock::new();

/// The plans that this installation sells.
///
/// # Panics
/// When `plans.toml`, which is part of the program, is not well written.
pub fn plans() -> &'static Plans {
    PLANS.get_or_init(|| read(OWN).expect("plans.toml is well written"))
}

/// Sells the plans of a file instead of the ones that come with the program, so that prices and
/// limits can change without another version. It only works before anyone asks for the plans.
pub(crate) fn from_file(path: &Path) -> Result<()> {
    let wrong = |why: &dyn Display| {
        let message = format!("Los planes de {} no se pueden usar. {why}", path.display());
        Error::invalid("PLANS_INVALID", message)
    };
    let text = fs::read_to_string(path).map_err(|error| wrong(&error))?;
    let plans = read(&text).map_err(|error| wrong(&error))?;
    PLANS.set(plans).map_err(|_| Error::internal("the plans were already in use"))
}

fn read(text: &str) -> std::result::Result<Plans, String> {
    let plans: Plans = toml::from_str(text).map_err(|error| error.to_string())?;
    let repeated = |id: &str| plans.all.iter().filter(|plan| plan.id == id).count() > 1;
    if let Some(plan) = plans.all.iter().find(|plan| repeated(&plan.id)) {
        return Err(format!("El plan {} está dos veces.", plan.id));
    }
    for id in [&plans.trial.plan, &plans.before.plan] {
        if plans.find(id).is_none() {
            return Err(format!("Falta el plan {id}."));
        }
    }
    Ok(plans)
}

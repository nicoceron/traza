//! Public projects and the contracts that carry them out. Only contracts with companies.

use std::collections::HashMap;

use rust_decimal::Decimal;
use traza_kit::{Result, nit};
use traza_market::{contracts::NOT_BOUGHT, portal};
use traza_net::{
    Evidence, Rec,
    lake::{Select, company, eq, one_of},
};
use traza_web::App;

/// Column that proves that the other side of a contract is a company.
const PROOF: &str = "documentoproveedor";
/// Contracts of one project that a page can list.
const MOST: u32 = 5000;

/// A project as the national bank of projects describes it.
#[derive(Debug, Clone)]
pub struct Project {
    pub name: String,
    pub state: Option<String>,
    /// First and last year.
    pub horizon: Option<String>,
    /// Contracts with companies.
    pub contracts: u64,
}

#[derive(Debug, Clone)]
pub struct Contract {
    pub reference: String,
    pub supplier: String,
    pub nit: String,
    pub object: Option<String>,
    pub value: Option<Decimal>,
    pub year: Option<String>,
    pub state: Option<String>,
    pub url: Option<String>,
}

const ABOUT: [&str; 4] = ["bpin", "nombreproyecto", "estadoproyecto", "horizonte"];

/// Names of some projects by their number.
pub async fn named(app: &App, numbers: &[String]) -> Result<(HashMap<String, Project>, Evidence)> {
    let select = Select::from(portal::PROJECTS)
        .columns(ABOUT)
        .count("contratos")
        .filter(one_of("bpin", numbers))
        .filter(company(PROOF))
        .group(ABOUT)
        .limit(5000)
        .fresh(portal::FRESH);
    let rows = portal::read(app, &select).await?;
    let mut found: HashMap<String, Project> = HashMap::new();
    for row in &rows.rows {
        let Some((number, name)) = row.string("bpin").zip(row.string("nombreproyecto")) else {
            continue;
        };
        let contracts = row.integer("contratos").unwrap_or_default().unsigned_abs();
        let project = found.entry(number).or_insert_with(|| Project {
            name,
            state: row.string("estadoproyecto"),
            horizon: row.string("horizonte"),
            contracts: 0,
        });
        project.contracts += contracts;
    }
    Ok((found, rows.evidence))
}

/// Contracts of a project with companies, newest first.
pub async fn contracts(app: &App, number: &str) -> Result<(Vec<Contract>, Evidence)> {
    let select = Select::from(portal::PROJECTS)
        .columns([
            "referenciacontrato",
            "proveedor",
            PROOF,
            "objetodelcontrato",
            "valorcontrato",
            "vigenciacontrato",
            "estadocontrato",
            "urlproceso",
        ])
        .filter(eq("bpin", number))
        .filter(company(PROOF))
        .desc("vigenciacontrato")
        .asc("referenciacontrato")
        .limit(MOST)
        .fresh(portal::FRESH);
    let rows = portal::read(app, &select).await?;
    let mut contracts: Vec<Contract> = Vec::new();
    for contract in rows.rows.iter().filter_map(Contract::read) {
        let again =
            |known: &Contract| known.reference == contract.reference && known.nit == contract.nit;
        if !contracts.iter().any(again) {
            contracts.push(contract);
        }
    }
    Ok((contracts, rows.evidence))
}

impl Contract {
    fn read(row: &Rec) -> Option<Self> {
        Some(Self {
            reference: row.string("referenciacontrato")?,
            supplier: row.string("proveedor")?,
            nit: nit::company(row.text(PROOF)?)?,
            object: row.string("objetodelcontrato"),
            value: row.text("valorcontrato").and_then(pesos),
            year: row.string("vigenciacontrato"),
            state: row.string("estadocontrato"),
            url: row.text("urlproceso").filter(|url| url.starts_with("https://")).map(Into::into),
        })
    }

    /// Whether anything was bought with it.
    pub fn stands(&self) -> bool {
        self.state.as_deref().is_none_or(|state| !NOT_BOUGHT.contains(&state))
    }

    /// Its page here, when the reference is the number that SECOP II gives to contracts.
    pub fn href(&self) -> Option<String> {
        self.reference.starts_with("CO1.PCCNTR.").then(|| format!("/contratos/{}", self.reference))
    }
}

/// An amount written as `1234567`, `1234567.50`, `1.234.567,50` or `$ 1,234,567`.
fn pesos(text: &str) -> Option<Decimal> {
    let text: String = text.chars().filter(|c| !c.is_whitespace() && *c != '$').collect();
    let last = text.rfind(['.', ',']);
    let decimals = last.filter(|at| {
        let mark = &text[*at..=*at];
        let once = text.matches(mark).count() == 1;
        let after = text.len() - at - 1;
        let other = text[..*at].contains(['.', ',']);
        once && (after != 3 || other || *at > 3)
    });
    let digits = |part: &str| part.chars().filter(|c| !matches!(c, '.' | ',')).collect::<String>();
    let number = match decimals {
        Some(at) => format!("{}.{}", digits(&text[..at]), &text[at + 1..]),
        None => digits(&text),
    };
    number.trim_end_matches('.').parse().ok()
}

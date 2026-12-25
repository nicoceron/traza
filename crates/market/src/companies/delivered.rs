//! What one company sold to the State, ready to read: every contract once, and apart the ones
//! that do not count and the ones nobody can attribute.

use std::collections::BTreeMap;

use traza_kit::Result;
use traza_net::{
    Select,
    lake::{all, any, null, one_of},
};
use traza_web::App;

use super::procurement::{Link, Period, Procurement, of_company};
use crate::{
    contracts::{COLUMNS, Contract, NOT_BOUGHT, Total, spellings, unique},
    portal::{self, CONTRACTS, FRESH},
};

/// Contracts under other accounts that a page shows.
const ELSEWHERE: u32 = 100;

pub struct Delivered {
    /// Surely of the company, newest first.
    pub contracts: Vec<Contract>,
    /// They carry one of its accounts, and something prevents saying they are its own.
    pub doubtful: Vec<(Link, Contract)>,
    /// Drafts and cancelled contracts.
    pub not_bought: Vec<Contract>,
    /// Rows the source had repeated.
    pub repeated: usize,
    /// What the contracts that count add up to, by year of signature.
    pub years: BTreeMap<i32, Total>,
    /// Contracts with its number under an account that is not registered as its own.
    pub elsewhere: Result<Elsewhere>,
    pub procurement: Procurement,
}

pub struct Elsewhere {
    pub contracts: Vec<Contract>,
    pub complete: bool,
}

/// Reads the contracts of a company in a period.
pub async fn delivered(app: &App, nit: &str, period: Period) -> Result<Delivered> {
    let found = of_company(app, nit, period).await?;
    let elsewhere = elsewhere(app, &found).await;
    let signed = found.signed.as_ref();
    let rows = signed.map(|signed| signed.rows.as_slice()).unwrap_or_default();
    let links: BTreeMap<String, Link> =
        rows.iter().filter_map(|item| Some((item.row.string("id_contrato")?, item.link))).collect();
    let (every, repeated) =
        unique(rows.iter().filter_map(|item| Contract::read(&item.row)).collect());
    let mut out = Delivered {
        contracts: Vec::new(),
        doubtful: Vec::new(),
        not_bought: Vec::new(),
        repeated,
        years: BTreeMap::new(),
        elsewhere,
        procurement: found,
    };
    for contract in every {
        match links.get(&contract.id).copied().unwrap_or(Link::Lost) {
            Link::Own if contract.bought() => out.contracts.push(contract),
            Link::Own => out.not_bought.push(contract),
            link => out.doubtful.push((link, contract)),
        }
    }
    out.years = if out.cut() { counted(&out.procurement) } else { years(&out.contracts) };
    Ok(out)
}

fn years(contracts: &[Contract]) -> BTreeMap<i32, Total> {
    let mut years: BTreeMap<i32, Total> = BTreeMap::new();
    for contract in contracts {
        if let Some(day) = contract.signed {
            years.entry(chrono::Datelike::year(&day)).or_default().add(contract);
        }
    }
    years
}

/// The same totals as the source adds them up, for companies with too many contracts to read.
fn counted(found: &Procurement) -> BTreeMap<i32, Total> {
    let mut years: BTreeMap<i32, Total> = BTreeMap::new();
    let groups = found.signed.iter().flat_map(|signed| &signed.groups);
    for group in groups.filter(|group| found.group_link(group) == Link::Own) {
        if group.state.as_deref().is_some_and(|state| NOT_BOUGHT.contains(&state)) {
            continue;
        }
        let total = years.entry(group.year).or_default();
        total.contracts += group.distinct;
        total.priced += group.priced.min(group.distinct);
        total.value += group.value;
    }
    years
}

impl Delivered {
    /// Some contracts were not read one by one, because there are too many.
    pub fn cut(&self) -> bool {
        self.procurement.signed.as_ref().is_some_and(|signed| signed.cut)
    }

    pub fn total(&self) -> Total {
        let mut total = Total::default();
        for year in self.years.values() {
            total.contracts += year.contracts;
            total.priced += year.priced;
            total.value += year.value;
        }
        total
    }

    /// Contracts of its accounts without a signature date, which no year can count.
    pub fn undated(&self) -> u64 {
        self.procurement.signed.iter().flat_map(|signed| signed.undated.values()).sum()
    }
}

async fn elsewhere(app: &App, found: &Procurement) -> Result<Elsewhere> {
    let own = found.accounts.iter().map(|account| account.code.as_str());
    let select = Select::from(CONTRACTS)
        .columns(COLUMNS)
        .filter(all([
            one_of("documento_proveedor", spellings(&found.nit)),
            any([null("codigo_proveedor"), !one_of("codigo_proveedor", own)]),
            any([found.period.filter(), null("fecha_de_firma")]),
        ]))
        .desc("fecha_de_firma")
        .asc(":id")
        .limit(ELSEWHERE)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let (contracts, _) = unique(rows.rows.iter().filter_map(Contract::read).collect());
    let contracts = contracts.into_iter().filter(Contract::bought).collect();
    Ok(Elsewhere { contracts, complete: rows.evidence.complete })
}

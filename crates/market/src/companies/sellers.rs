//! Who already sold something to the State, the best public sign that they can supply it.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use chrono::NaiveDate;
use traza_kit::Result;
use traza_net::{
    Evidence, Rec, Select,
    lake::{Term, all, any, one_of},
};
use traza_web::App;

use crate::{
    buyers::search::{Contracts, Search, split, usual_name},
    contracts::{COLUMNS, Contract, Party, Total, spellings},
    portal::{self, CONTRACTS, FRESH},
};

const GROUP_LIMIT: u32 = 20_000;
/// Contracts read to show what the suppliers in view sold.
const CONTRACT_LIMIT: u32 = 1_000;

/// A supplier with contracts that match a search.
#[derive(Debug, Clone)]
pub struct Seller {
    /// See [`Party::key`].
    pub key: String,
    pub name: String,
    pub nit: Option<String>,
    /// Several companies that contracted together.
    pub group: bool,
    pub total: Total,
    pub last: Option<NaiveDate>,
    accounts: BTreeSet<String>,
    /// How many contracts carry each spelling of the name.
    names: BTreeMap<String, u64>,
}

pub struct Sellers {
    pub sellers: Vec<Seller>,
    /// Contracts with natural persons, who are counted and never listed.
    pub people: u64,
    pub evidence: Evidence,
}

traza_kit::choice! {
    /// How the list of suppliers is sorted. The page says it in words.
    pub enum Order {
        Often = "veces" => "Más contratos",
        Value = "valor" => "Mayor valor",
        Recent = "recientes" => "Contrato más reciente",
    }
}

impl Order {
    pub const fn caption(self) -> &'static str {
        match self {
            Self::Often => "Primero las que más contratos han firmado",
            Self::Value => "Primero las que más valor han contratado",
            Self::Recent => "Primero las que firmaron más recientemente",
        }
    }
}

/// Every supplier with a counted contract, in the order asked for.
pub async fn sellers(app: &App, search: &Search, order: Order) -> Result<Sellers> {
    search.check()?;
    let who = [
        "codigo_proveedor",
        "proveedor_adjudicado",
        "tipodocproveedor",
        "documento_proveedor",
        "es_grupo",
    ];
    let select = Select::from(CONTRACTS)
        .columns(who)
        .group(who)
        .field(Term::CountDistinct("id_contrato".into()), "contratos")
        .field(Term::CountFilled("valor_del_contrato".into()), "con_valor")
        .sum("valor_del_contrato", "valor")
        .field(Term::Max("fecha_de_firma".into()), "ultima")
        .filter(search.counted())
        .desc("contratos")
        .limit(GROUP_LIMIT)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let mut people = 0;
    let mut found: HashMap<String, Seller> = HashMap::new();
    for row in &rows {
        let party = Party::supplier(row);
        match party.key() {
            None => people += count(row, "contratos"),
            Some(key) => {
                found.entry(key.clone()).or_insert_with(|| Seller::new(key)).add(row, party);
            }
        }
    }
    let mut sellers: Vec<Seller> = found.into_values().map(Seller::finish).collect();
    sellers.sort_by(|a, b| {
        let first = match order {
            Order::Often => b.total.contracts.cmp(&a.total.contracts),
            Order::Value => b.total.value.cmp(&a.total.value),
            Order::Recent => b.last.cmp(&a.last),
        };
        first.then(b.total.value.cmp(&a.total.value)).then_with(|| a.key.cmp(&b.key))
    });
    Ok(Sellers { sellers, people, evidence: rows.evidence })
}

fn count(row: &Rec, column: &str) -> u64 {
    row.integer(column).unwrap_or(0).max(0).unsigned_abs()
}

impl Seller {
    fn new(key: String) -> Self {
        Self {
            key,
            name: String::new(),
            nit: None,
            group: false,
            total: Total::default(),
            last: None,
            accounts: BTreeSet::new(),
            names: BTreeMap::new(),
        }
    }

    fn add(&mut self, row: &Rec, party: Party) {
        let contracts = count(row, "contratos");
        self.total.contracts += contracts;
        self.total.priced += count(row, "con_valor");
        self.total.value += row.decimal("valor").unwrap_or_default();
        self.last = self.last.max(row.date("ultima"));
        self.nit = self.nit.take().or(party.nit);
        self.group |= party.group;
        self.accounts.extend(party.code);
        *self.names.entry(party.name).or_default() += contracts;
    }

    fn finish(mut self) -> Self {
        self.name =
            usual_name(std::mem::take(&mut self.names)).into_iter().next().unwrap_or_default();
        self
    }

    /// Replaces the totals with those of the contracts themselves, each counted once.
    pub fn count_from<'a>(&mut self, contracts: impl IntoIterator<Item = &'a Contract>) {
        self.total = Total::of(contracts);
    }
}

/// Counted contracts of the suppliers a page shows, newest first.
pub async fn contracts_of(app: &App, search: &Search, sellers: &[Seller]) -> Result<Contracts> {
    let accounts: Vec<&str> =
        sellers.iter().flat_map(|seller| &seller.accounts).map(String::as_str).collect();
    let numbers: Vec<String> =
        sellers.iter().filter_map(|seller| seller.nit.as_deref()).flat_map(spellings).collect();
    let who = any([one_of("codigo_proveedor", accounts), one_of("documento_proveedor", numbers)]);
    let select = Select::from(CONTRACTS)
        .columns(COLUMNS)
        .filter(all([who, search.counted()]))
        .desc("fecha_de_firma")
        .asc(":id")
        .limit(CONTRACT_LIMIT)
        .fresh(FRESH);
    split(portal::read(app, &select).await?)
}

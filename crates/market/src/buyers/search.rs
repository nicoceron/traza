//! Who buys what a person sells, how often, for how much and from whom.
//!
//! Every number here can be opened: the totals of a buyer are the totals of the contracts its
//! page lists, under the same filter.

use std::collections::{BTreeMap, HashMap};

use chrono::{Datelike, Months, NaiveDate};
use rust_decimal::Decimal;
use traza_kit::{Error, Result, text::fold, time};
use traza_net::{
    Evidence, Expr, Rec, Select,
    lake::{Term, all, any, gte, has, lt, null, one_of, starts},
};
use traza_web::App;

use super::{
    activity::families,
    rhythm::{self, Due, Month, Rhythm},
};
use crate::{
    contracts::{COLUMNS, Contract, NOT_BOUGHT, Party, Total, company, spellings, unique},
    payments::{self, Pace},
    places,
    portal::{self, CONTRACTS, FRESH},
    unspsc::Class,
};

/// Contracts of one buyer that a page lists.
const CONTRACT_LIMIT: u32 = 1_000;
const GROUP_LIMIT: u32 = 50_000;

/// What a person sells and where they look.
#[derive(Debug, Clone, Default)]
pub struct Search {
    pub text: String,
    pub class: Option<Class>,
    /// Department code.
    pub department: Option<String>,
    /// Calendar years back, counting this one. Only one means the last twelve months.
    pub years: i32,
}

/// Contracts of one buyer in one month.
#[derive(Debug, Clone, Default)]
struct MonthTotal {
    contracts: u64,
    rows: u64,
    priced: u64,
    value: Decimal,
}

#[derive(Debug, Clone)]
pub struct Buyer {
    /// See [`key`].
    pub key: String,
    pub name: String,
    pub other_names: Vec<String>,
    pub nit: Option<String>,
    pub department: Option<String>,
    pub city: Option<String>,
    pub total: Total,
    /// Rows above the number of different contracts.
    pub repeated: u64,
    pub last: Option<NaiveDate>,
    pub rhythm: Rhythm,
    months: BTreeMap<Month, MonthTotal>,
    /// How many contracts carry each spelling of the name.
    names: BTreeMap<String, u64>,
}

pub struct Buyers {
    pub buyers: Vec<Buyer>,
    pub evidence: Evidence,
}

traza_kit::choice! {
    /// How the list of buyers is sorted. The page says it in words.
    pub enum Order {
        Soon = "pronto" => "Compran pronto",
        Value = "valor" => "Mayor valor",
        Often = "veces" => "Más contratos",
        Recent = "recientes" => "Compra más reciente",
        Pays = "pagan" => "Pagan antes",
    }
}

impl Order {
    pub const fn caption(self) -> &'static str {
        match self {
            Self::Soon => "Primero las que deberían comprar antes",
            Self::Value => "Primero las que más valor han contratado",
            Self::Often => "Primero las que más contratos han firmado",
            Self::Recent => "Primero las que compraron más recientemente",
            Self::Pays => "Primero las que pagan antes, y al final las que tienen pocas facturas",
        }
    }
}

impl Search {
    /// Words to look for: accents and capitals do not matter, and plurals find singulars.
    pub fn needles(&self) -> Vec<String> {
        let mut out: Vec<String> = fold(&self.text)
            .split_whitespace()
            .map(|word| word.trim_matches(|c: char| !c.is_alphanumeric()))
            .filter(|word| word.chars().count() >= 3 && !EMPTY.contains(word))
            .map(singular)
            .collect();
        out.dedup();
        out
    }

    pub fn is_empty(&self) -> bool {
        self.needles().is_empty() && self.class.is_none()
    }

    pub fn check(&self) -> Result<()> {
        if self.is_empty() {
            return Err(Error::validation(Some("q".into()), "SEARCH_TOO_SHORT"));
        }
        if self.needles().len() > 6 {
            return Err(Error::validation(Some("q".into()), "SEARCH_TOO_LONG"));
        }
        Ok(())
    }

    /// First day that counts. One year back means the last twelve months, because in January the
    /// calendar year would have almost nothing.
    pub fn since(&self) -> NaiveDate {
        let today = time::today();
        if self.years <= 1 {
            return today.checked_sub_months(Months::new(12)).unwrap_or(today);
        }
        NaiveDate::from_ymd_opt(today.year() - self.years.min(5) + 1, 1, 1).unwrap_or_default()
    }

    /// Words, class and place, without dates or states.
    pub(crate) fn topic(&self) -> Expr {
        let mut parts: Vec<Expr> =
            self.needles().iter().map(|word| has("descripcion_del_proceso", word)).collect();
        if let Some(class) = &self.class {
            parts.push(starts("codigo_de_categoria_principal", &format!("V1.{class}")));
        }
        if let Some(names) = self.department.as_deref().and_then(places::published) {
            parts.push(one_of("departamento", names));
        }
        all(parts)
    }

    /// Signed contracts that count: not drafts, not cancelled, inside the period.
    pub(crate) fn counted(&self) -> Expr {
        let bought = any([null("estado_contrato"), !one_of("estado_contrato", NOT_BOUGHT)]);
        all([self.topic(), self.period(), bought])
    }

    fn period(&self) -> Expr {
        let tomorrow = time::today() + chrono::TimeDelta::days(1);
        all([gte("fecha_de_firma", self.since()), lt("fecha_de_firma", tomorrow)])
    }
}

/// Words that say nothing about a product.
const EMPTY: [&str; 12] =
    ["del", "las", "los", "para", "por", "con", "una", "uno", "que", "sin", "sus", "sobre"];

/// Drops a plural ending so that both numbers are found.
fn singular(word: &str) -> String {
    let long = word.chars().count() >= 5;
    let bare = ["les", "res", "nes", "des"]
        .iter()
        .find(|ending| word.ends_with(**ending))
        .and_then(|_| word.strip_suffix("es"))
        .filter(|bare| bare.chars().count() >= 5);
    match (long, bare, word.strip_suffix('s')) {
        (true, Some(bare), _) => bare.to_owned(),
        (true, None, Some(bare)) => bare.to_owned(),
        _ => word.to_owned(),
    }
}

/// Every buyer with a counted contract, in the order asked for.
pub async fn buyers(app: &App, search: &Search, order: Order) -> Result<Buyers> {
    search.check()?;
    let who = ["codigo_entidad", "nombre_entidad", "nit_entidad", "departamento", "ciudad"];
    let select = Select::from(CONTRACTS)
        .columns(who)
        .group(who)
        .group_term(Term::Month("fecha_de_firma".into()), "mes")
        .count("filas")
        .field(Term::CountDistinct("id_contrato".into()), "contratos")
        .field(Term::CountFilled("valor_del_contrato".into()), "con_valor")
        .sum("valor_del_contrato", "valor")
        .field(Term::Max("fecha_de_firma".into()), "ultima")
        .filter(search.counted())
        .desc("mes")
        .limit(GROUP_LIMIT)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let mut found: HashMap<String, Buyer> = HashMap::new();
    for row in &rows {
        let Some(name) = row.string("nombre_entidad") else { continue };
        let nit = company(row, "nit_entidad");
        let key = key(row.string("codigo_entidad"), nit.as_deref(), &name);
        found
            .entry(key.clone())
            .or_insert_with(|| Buyer::new(key, name.clone(), row))
            .add(row, &name, nit);
    }
    let today = Month::of(time::today());
    let mut buyers: Vec<Buyer> = found.into_values().map(|buyer| buyer.finish(today)).collect();
    sort(&mut buyers, order);
    if let Some(board) = payments::board(app)?.filter(|_| order == Order::Pays) {
        buyers.sort_by_cached_key(|buyer| {
            let pace = board.pace(&buyer.key);
            let (half, most) = (pace.and_then(Pace::half), pace.and_then(Pace::most));
            (half.is_none(), half, most)
        });
    }
    Ok(Buyers { buyers, evidence: rows.evidence })
}

fn sort(buyers: &mut [Buyer], order: Order) {
    buyers.sort_by(|a, b| {
        let first = match order {
            Order::Soon => {
                let wait = |buyer: &Buyer| match buyer.rhythm.due {
                    Due::Ahead => (0, buyer.rhythm.next),
                    due => (due as i32, None),
                };
                wait(a).cmp(&wait(b)).then(b.last.cmp(&a.last))
            }
            Order::Value => b.total.value.cmp(&a.total.value),
            Order::Often => b.total.contracts.cmp(&a.total.contracts),
            Order::Recent | Order::Pays => b.last.cmp(&a.last),
        };
        first.then(b.total.value.cmp(&a.total.value)).then_with(|| a.key.cmp(&b.key))
    });
}

impl Buyer {
    fn new(key: String, name: String, row: &Rec) -> Self {
        Self {
            key,
            name,
            other_names: Vec::new(),
            nit: None,
            department: row.string("departamento"),
            city: row.string("ciudad"),
            total: Total::default(),
            repeated: 0,
            last: None,
            rhythm: rhythm::read([], Month::of(time::today())),
            months: BTreeMap::new(),
            names: BTreeMap::new(),
        }
    }

    /// Adds one month.
    fn add(&mut self, row: &Rec, name: &str, nit: Option<String>) {
        let count = |column: &str| row.integer(column).unwrap_or(0).max(0) as u64;
        *self.names.entry(name.to_owned()).or_default() += count("contratos");
        self.nit = self.nit.take().or(nit);
        let signed = row.date("ultima");
        self.last = self.last.max(signed);
        let Some(month) = row.date("mes").or(signed).map(Month::of) else { return };
        let total = self.months.entry(month).or_default();
        total.contracts += count("contratos");
        total.rows += count("filas");
        total.priced += count("con_valor");
        total.value += row.decimal("valor").unwrap_or_default();
    }

    fn finish(mut self, today: Month) -> Self {
        for month in self.months.values() {
            self.total.contracts += month.contracts;
            self.total.priced += month.priced;
            self.total.value += month.value;
            self.repeated += month.rows - month.contracts.min(month.rows);
        }
        self.rhythm = rhythm::read(self.months.keys().copied(), today);
        let usual = usual_name(std::mem::take(&mut self.names));
        self.name = usual.first().cloned().unwrap_or_default();
        self.other_names = usual.into_iter().skip(1).collect();
        self
    }

    /// Replaces the totals with those of the contracts themselves, each counted once.
    pub fn count_from<'a>(&mut self, contracts: impl IntoIterator<Item = &'a Contract>) {
        self.total = Total::of(contracts);
    }
}

/// Names from the one most contracts carry to the least used.
pub(crate) fn usual_name(names: BTreeMap<String, u64>) -> Vec<String> {
    let mut names: Vec<(String, u64)> = names.into_iter().collect();
    names.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| b.0.cmp(&a.0)));
    names.into_iter().map(|(name, _)| name).collect()
}

/// Contracts that match a search, newest first and once each.
pub struct Contracts {
    pub contracts: Vec<Contract>,
    /// Rows the source had repeated.
    pub repeated: usize,
    /// Drafts and cancelled contracts, listed apart.
    pub not_bought: Vec<Contract>,
    /// Contracts without a signature date, which cannot be placed in the period.
    pub undated: Vec<Contract>,
    pub evidence: Evidence,
}

impl Contracts {
    pub fn complete(&self) -> bool {
        self.evidence.complete
    }

    /// The newest one, or any that does not count when there is no other.
    pub fn any(&self) -> Option<&Contract> {
        self.contracts.first().or(self.undated.first()).or(self.not_bought.first())
    }

    /// Names of the buyer, the most used first.
    pub fn buyer_names(&self) -> Vec<String> {
        let mut names = BTreeMap::new();
        for contract in self.contracts.iter().chain(&self.undated).chain(&self.not_bought) {
            *names.entry(contract.buyer.name.clone()).or_default() += 1;
        }
        usual_name(names)
    }

    /// How often these were signed. It says something only about a single buying unit.
    pub fn rhythm(&self) -> Rhythm {
        let signed = self.contracts.iter().filter_map(|contract| contract.signed);
        rhythm::read(signed.map(Month::of), Month::of(time::today()))
    }

    /// Those of one buying unit, newest first.
    pub fn of_buyer<'a>(&'a self, key: &'a str) -> impl Iterator<Item = &'a Contract> {
        self.contracts.iter().filter(move |contract| key_of(contract) == key)
    }
}

/// Counted contracts of the buyers a page shows.
pub async fn contracts_of(app: &App, search: &Search, keys: &[String]) -> Result<Contracts> {
    let select = Select::from(CONTRACTS)
        .columns(COLUMNS)
        .filter(all([accounts(keys), search.counted()]))
        .desc("fecha_de_firma")
        .asc(":id")
        .limit(CONTRACT_LIMIT)
        .fresh(FRESH);
    split(portal::read(app, &select).await?)
}

/// Everything one buyer published about a search, also what does not count as a purchase.
pub async fn history(app: &App, search: &Search, key: &str) -> Result<Contracts> {
    let dates = any([search.period(), null("fecha_de_firma")]);
    let select = Select::from(CONTRACTS)
        .columns(COLUMNS)
        .filter(all([accounts(&[key.to_owned()]), search.topic(), dates]))
        .desc("fecha_de_firma")
        .asc(":id")
        .limit(CONTRACT_LIMIT)
        .fresh(FRESH);
    split(portal::read(app, &select).await?)
}

/// Tells the contracts that count from the ones that do not.
pub(crate) fn split(rows: traza_net::Rows) -> Result<Contracts> {
    let (all, repeated) = unique(rows.rows.iter().filter_map(Contract::read).collect());
    let (bought, not_bought): (Vec<_>, Vec<_>) = all.into_iter().partition(Contract::bought);
    let (contracts, undated) = bought.into_iter().partition(|contract| contract.signed.is_some());
    Ok(Contracts { contracts, repeated, not_bought, undated, evidence: rows.evidence })
}

/// What identifies a buying unit: its account in SECOP II, or its tax number, or its name when
/// the source left the others out. Units of one institution share a tax number and buy on
/// their own, so the account comes first.
pub fn key(account: Option<String>, nit: Option<&str>, name: &str) -> String {
    match (account.filter(|account| account.bytes().all(|b| b.is_ascii_digit())), nit) {
        (Some(account), _) => account,
        (None, Some(nit)) => format!("nit-{nit}"),
        (None, None) => format!("nombre-{name}"),
    }
}

/// Key of the unit that bought with a contract.
pub fn key_of(contract: &Contract) -> String {
    let Party { code, nit, name, .. } = &contract.buyer;
    key(code.clone(), nit.as_deref(), name)
}

/// Rows of the buying units with these keys, in a table of contracts.
fn accounts(keys: &[String]) -> Expr {
    rows_of(keys, false, "nombre_entidad")
}

/// The same for a table that writes their tax number as `text`, with the column of their `name`.
pub(crate) fn rows_of(keys: &[String], text: bool, name: &str) -> Expr {
    let numbers = |keys: &[&str]| -> Vec<i64> {
        keys.iter().filter_map(|key| key.parse::<i64>().ok()).collect()
    };
    let (mut codes, mut nits, mut names) = (Vec::new(), Vec::new(), Vec::new());
    for key in keys {
        match (key.strip_prefix("nit-"), key.strip_prefix("nombre-")) {
            (Some(nit), _) => nits.extend(spellings(nit)),
            (None, Some(name)) => names.push(name),
            (None, None) => codes.push(key.as_str()),
        }
    }
    let nits: Vec<&str> = nits.iter().map(String::as_str).collect();
    let mut parts = vec![one_of("codigo_entidad", numbers(&codes))];
    if !nits.is_empty() {
        parts.push(if text {
            one_of("nit_entidad", nits)
        } else {
            one_of("nit_entidad", numbers(&nits))
        });
    }
    if !names.is_empty() {
        parts.push(one_of(name, names));
    }
    any(parts)
}

/// Classes that appear in the contracts of a search, to narrow it down.
pub async fn classes(app: &App, search: &Search) -> Result<Vec<(Class, u64)>> {
    search.check()?;
    let select = Select::from(CONTRACTS)
        .columns(["codigo_de_categoria_principal"])
        .group(["codigo_de_categoria_principal"])
        .count("filas")
        .filter(search.counted())
        .desc("filas")
        .limit(500)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    Ok(families(rows.rows.iter().filter_map(|row| {
        let class = Class::parse(row.text("codigo_de_categoria_principal")?)?;
        Some((class, row.integer("filas").unwrap_or(0).max(0) as u64))
    })))
}

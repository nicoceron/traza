//! Contracts a company signed with the State, through its accounts in SECOP II.
//!
//! The way from a company to a contract is exact: its tax number, the accounts registered with
//! that number and the contracts of those accounts. Names never join anything. A contract that
//! cannot be attributed is counted apart, with its reason.

use std::collections::{BTreeMap, BTreeSet};

use chrono::{Datelike, NaiveDate};
use rust_decimal::Decimal;
use traza_kit::{At, Error, Result, nit, sha256};
use traza_net::{
    Evidence, Expr, Rec, Rows, Select,
    lake::{Term, all, gte, lt, null, one_of},
};
use traza_web::App;

use crate::{
    contracts::{COLUMNS, spellings},
    portal::{self, CONTRACTS, FRESH, PROVIDERS, Publication, kept, publication},
};

/// Accounts of one company that an answer covers.
pub const ACCOUNTS: usize = 10;
/// Contracts read one by one. The rest are only counted and added up by the source.
pub const CONTRACT_ROWS: usize = 1_000;
const REGISTRY_ROWS: usize = 50;
const REVERSE_ROWS: usize = 100;

/// Days that count, without the last one.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Period {
    pub from: NaiveDate,
    pub until: NaiveDate,
}

traza_kit::choice! {
    /// Whether a contract belongs to the company, or why nobody can tell.
    pub enum Link {
        Own = "matched" => "Es de la empresa",
        Early = "contract_signed_before_provider_registration" => "Se firmó antes de que la empresa abriera esa cuenta en SECOP II",
        Lost = "provider_code_reverse_lookup_inconsistent" => "SECOP II no confirma de quién es la cuenta",
        Shared = "provider_code_shared_with_another_identifier" => "La cuenta aparece también con el NIT de otra empresa",
        Undated = "provider_registration_date_missing" => "SECOP II no dice desde cuándo es de la empresa esa cuenta",
        Unsplit = "temporal_split_requires_complete_rows" => "Son demasiados para saber cuáles se firmaron después de abrir la cuenta",
    }
}

/// Everything the two tables say about one company in a period.
#[derive(Debug, Clone)]
pub struct Procurement {
    pub nit: String,
    pub period: Period,
    pub registry: Registry,
    pub accounts: Vec<Account>,
    /// `None` when no contract was asked for: the company has no account, or too many.
    pub signed: Option<Signed>,
    /// The tables did not change between the first reading and the last.
    pub steady: bool,
    /// The registry of suppliers and the contracts, as they stood.
    pub tables: [Publication; 2],
    pub steps: Vec<Step>,
    pub evidence: Vec<Evidence>,
}

/// Rows of the registry of suppliers that carry the number.
#[derive(Debug, Clone, Default)]
pub struct Registry {
    pub rows: usize,
    pub without_code: usize,
    pub unsupported_code: usize,
    pub codes: usize,
}

/// One account of the company.
#[derive(Debug, Clone)]
pub struct Account {
    pub code: String,
    /// Why its contracts cannot be attributed. `None` when they can.
    pub doubt: Option<Link>,
    /// First day the registry gives for it.
    pub since: Option<NaiveDate>,
}

#[derive(Debug, Clone)]
pub struct Signed {
    /// Newest first, at most [`CONTRACT_ROWS`].
    pub rows: Vec<Linked>,
    /// Every contract is in `rows` and the source counts the same.
    pub complete: bool,
    /// There were more rows than the ones read.
    pub cut: bool,
    pub groups: Vec<Group>,
    /// Contracts without a signature date, by account.
    pub undated: BTreeMap<String, u64>,
}

/// One published contract with what ties it to the company.
#[derive(Debug, Clone)]
pub struct Linked {
    pub link: Link,
    pub code: String,
    pub signed: NaiveDate,
    pub row: Rec,
}

/// Contracts of one account, year and state, added up by the source.
#[derive(Debug, Clone)]
pub struct Group {
    pub code: String,
    pub year: i32,
    pub state: Option<String>,
    pub records: u64,
    pub ids: u64,
    pub distinct: u64,
    pub priced: u64,
    pub value: Decimal,
}

/// One reading that took part in the answer.
#[derive(Debug, Clone)]
pub struct Step {
    pub role: &'static str,
    dataset: String,
    pub url: String,
    pub query_sha256: Option<String>,
    pub read_at: At,
    pub sha256: String,
    pub size: u64,
}

impl Period {
    /// One calendar year.
    pub fn year(year: i32) -> Self {
        Self { from: first_day(year), until: first_day(year + 1) }
    }

    /// Everything since SECOP II began.
    pub fn every() -> Self {
        Self::last(traza_kit::time::today().year() - 2014)
    }

    /// This year and the ones before it, up to `years`.
    pub fn last(years: i32) -> Self {
        let year = traza_kit::time::today().year();
        Self { from: first_day(year - years.max(1) + 1), until: first_day(year + 1) }
    }

    fn contains(&self, day: NaiveDate) -> bool {
        self.from <= day && day < self.until
    }

    /// Contracts signed on these days.
    pub(super) fn filter(&self) -> Expr {
        all([gte("fecha_de_firma", self.from), lt("fecha_de_firma", self.until)])
    }
}

fn first_day(year: i32) -> NaiveDate {
    NaiveDate::from_ymd_opt(year, 1, 1).unwrap_or_default()
}

/// Reads the contracts of one company. When a table changes halfway everything is read again,
/// once, so that counts and rows come from the same version.
pub async fn of_company(app: &App, nit: &str, period: Period) -> Result<Procurement> {
    let found = read(app, nit, period, FRESH).await?;
    if found.steady { Ok(found) } else { read(app, nit, period, 0).await }
}

async fn read(app: &App, nit: &str, period: Period, fresh: u64) -> Result<Procurement> {
    let mut steps = Vec::new();
    let mut evidence = Vec::new();
    for (dataset, role) in
        [(PROVIDERS, "registry_metadata_before"), (CONTRACTS, "contracts_metadata_before")]
    {
        steps.push(Step::described(role, &publication(app, dataset, 3600).await?));
    }
    let rows = portal::read(app, &registered_with(nit).fresh(fresh)).await?;
    if rows.rows.len() > REGISTRY_ROWS {
        return Err(too_many("COMPANY_PROCUREMENT_REGISTRY_BOUND_EXCEEDED"));
    }
    steps.push(Step::asked("provider_registry", &rows));
    let (registry, dates) = registry(&rows);
    evidence.push(rows.evidence);
    let codes: Vec<String> = dates.keys().cloned().collect();
    let mut accounts: Vec<Account> = Vec::new();
    let mut signed = None;
    if (1..=ACCOUNTS).contains(&codes.len()) {
        let rows = portal::read(app, &holders(&codes).fresh(fresh)).await?;
        if rows.rows.len() > REVERSE_ROWS {
            return Err(too_many("COMPANY_PROCUREMENT_REVERSE_BOUND_EXCEEDED"));
        }
        steps.push(Step::asked("provider_reverse", &rows));
        accounts = dates.iter().map(|(code, dates)| account(code, dates, &rows, nit)).collect();
        let ask = |select: Select| async move { portal::read(app, &select.fresh(fresh)).await };
        let (groups, undated, rows) = tokio::try_join!(
            ask(grouped(&codes, period)),
            ask(without_date(&codes)),
            ask(contracts(&codes, period)),
        )?;
        steps.push(Step::asked("contract_groups", &groups));
        steps.push(Step::asked("undated_contract_groups", &undated));
        steps.push(Step::asked("contract_rows", &rows));
        signed = Some(Signed::new(&accounts, period, &groups, &undated, &rows)?);
        evidence.push(rows.evidence);
    }
    let tables = [
        described_after(app, PROVIDERS, &steps).await?,
        described_after(app, CONTRACTS, &steps).await?,
    ];
    let steady = tables.iter().all(|table| unchanged(table, &steps));
    for (table, role) in tables.iter().zip(["registry_metadata_after", "contracts_metadata_after"])
    {
        steps.push(Step::described(role, table));
    }
    let nit = nit.to_owned();
    Ok(Procurement { nit, period, registry, accounts, signed, steady, tables, steps, evidence })
}

fn too_many(code: &'static str) -> Error {
    Error::unavailable(
        code,
        "Esta empresa aparece demasiadas veces en el registro de proveedores de SECOP II. Traza no puede atribuirle contratos con seguridad.",
    )
}

/// When the rows of a table were read.
fn readings<'a>(steps: &'a [Step], dataset: &'a str) -> impl Iterator<Item = At> + 'a {
    steps
        .iter()
        .filter(move |step| step.dataset == dataset && step.query_sha256.is_some())
        .map(|step| step.read_at)
}

/// The description of a table read after its last row, from the store when it already was.
async fn described_after(app: &App, dataset: &str, steps: &[Step]) -> Result<Publication> {
    let last = readings(steps, dataset).max();
    let age = last.map_or(3600, |last| (*At::now() - *last).num_seconds().max(0));
    publication(app, dataset, age.unsigned_abs()).await
}

/// Whether a table already had its current rows at the first reading. A stored copy is one
/// version by itself.
fn unchanged(table: &Publication, steps: &[Step]) -> bool {
    match (table.updated_at, readings(steps, &table.dataset).min()) {
        (Some(updated), Some(first)) => updated <= first || table.read_at == first,
        _ => true,
    }
}

impl Step {
    fn described(role: &'static str, table: &Publication) -> Self {
        let (sha256, size) = kept(&(&table.dataset, &table.revision, &table.columns));
        Self {
            role,
            dataset: table.dataset.clone(),
            url: table.url(),
            query_sha256: None,
            read_at: table.read_at,
            sha256,
            size,
        }
    }

    fn asked(role: &'static str, rows: &Rows) -> Self {
        let body: Vec<_> = rows.rows.iter().map(Rec::map).collect();
        let (sha256_of_rows, size) = kept(&body);
        Self {
            role,
            dataset: rows.evidence.dataset.clone(),
            url: rows.evidence.url.clone(),
            query_sha256: Some(sha256(&rows.evidence.query)),
            read_at: rows.evidence.fetched_at,
            sha256: sha256_of_rows,
            size,
        }
    }
}

fn registered_with(nit: &str) -> Select {
    Select::from(PROVIDERS)
        .columns([":id", "nit", "codigo", "fecha_creacion"])
        .filter(one_of("nit", spellings(nit)))
        .asc(":id")
        .limit(REGISTRY_ROWS as u32 + 1)
}

/// Every row that carries one of the accounts, whoever it belongs to.
fn holders(codes: &[String]) -> Select {
    Select::from(PROVIDERS)
        .columns([":id", "nit", "codigo"])
        .filter(one_of("codigo", codes))
        .asc(":id")
        .limit(REVERSE_ROWS as u32 + 1)
}

fn grouped(codes: &[String], period: Period) -> Select {
    Select::from(CONTRACTS)
        .columns(["codigo_proveedor", "estado_contrato"])
        .group(["codigo_proveedor", "estado_contrato"])
        .group_term(Term::Year("fecha_de_firma".into()), "anio")
        .count("filas")
        .field(Term::CountFilled("id_contrato".into()), "con_numero")
        .field(Term::CountDistinct("id_contrato".into()), "distintos")
        .field(Term::CountFilled("valor_del_contrato".into()), "con_valor")
        .sum("valor_del_contrato", "valor")
        .filter(all([one_of("codigo_proveedor", codes), period.filter()]))
        .asc("codigo_proveedor")
        .limit(5_000)
}

fn without_date(codes: &[String]) -> Select {
    Select::from(CONTRACTS)
        .columns(["codigo_proveedor"])
        .group(["codigo_proveedor"])
        .count("filas")
        .filter(all([one_of("codigo_proveedor", codes), null("fecha_de_firma")]))
        .asc("codigo_proveedor")
        .limit(ACCOUNTS as u32 + 1)
}

fn contracts(codes: &[String], period: Period) -> Select {
    Select::from(CONTRACTS)
        .columns(COLUMNS)
        .filter(all([one_of("codigo_proveedor", codes), period.filter()]))
        .desc("fecha_de_firma")
        .asc(":id")
        .limit(CONTRACT_ROWS as u32 + 1)
}

/// Accounts that the registry of suppliers ties to the number of a company or a person, with
/// what prevents saying that they are its own.
pub async fn accounts(app: &App, number: &str) -> Result<Vec<Account>> {
    let (_, dates) = registry(&portal::read(app, &registered_with(number)).await?);
    let codes: Vec<String> = dates.keys().cloned().collect();
    if codes.is_empty() {
        return Ok(Vec::new());
    }
    let holders = portal::read(app, &holders(&codes)).await?;
    Ok(dates.iter().map(|(code, dates)| account(code, dates, &holders, number)).collect())
}

/// Accounts are whole numbers. Zero is what the source writes for none.
fn supported(code: &str) -> bool {
    (1..=32).contains(&code.len())
        && code.bytes().all(|b| b.is_ascii_digit())
        && code.bytes().any(|b| b != b'0')
}

/// Counts the rows of the registry and gathers the dates of every account.
fn registry(rows: &Rows) -> (Registry, BTreeMap<String, Vec<Option<NaiveDate>>>) {
    let mut registry = Registry { rows: rows.rows.len(), ..Registry::default() };
    let mut dates: BTreeMap<String, Vec<Option<NaiveDate>>> = BTreeMap::new();
    for row in rows {
        match row.string("codigo") {
            None => registry.without_code += 1,
            Some(code) if supported(&code) => {
                dates.entry(code).or_default().push(row.date("fecha_creacion"));
            }
            Some(_) => registry.unsupported_code += 1,
        }
    }
    registry.codes = dates.len();
    (registry, dates)
}

/// An account belongs to the company when nobody else holds it and its opening day is known.
pub fn account(code: &str, dates: &[Option<NaiveDate>], holders: &Rows, nit: &str) -> Account {
    let owners: BTreeSet<Option<String>> = holders
        .rows
        .iter()
        .filter(|row| row.string("codigo").as_deref() == Some(code))
        .map(|row| row.text("nit").and_then(nit::parse).map(|nit| nit.base))
        .collect();
    let own = Some(nit.to_owned());
    let dated: Option<Vec<NaiveDate>> = dates.iter().copied().collect();
    let since = dated.and_then(|dates| dates.into_iter().min());
    let doubt = if owners.iter().any(|owner| *owner != own) {
        Some(Link::Shared)
    } else if owners.is_empty() {
        Some(Link::Lost)
    } else if since.is_none() {
        Some(Link::Undated)
    } else {
        None
    };
    Account { code: code.to_owned(), doubt, since: since.filter(|_| doubt.is_none()) }
}

impl Account {
    /// Whether the registry gives the account to this number and to nobody else.
    pub fn own(&self) -> bool {
        !matches!(self.doubt, Some(Link::Shared | Link::Lost))
    }

    /// What a contract of this account signed on a day is to the company.
    pub fn link(&self, signed: NaiveDate) -> Link {
        match (self.doubt, self.since) {
            (Some(doubt), _) => doubt,
            (None, Some(since)) if signed < since => Link::Early,
            _ => Link::Own,
        }
    }

    /// The same for all the contracts of a year, when nobody looks at them one by one.
    fn link_of_year(&self, year: i32) -> Link {
        let (first, next) = (first_day(year), first_day(year + 1));
        match (self.doubt, self.since) {
            (Some(doubt), _) => doubt,
            (None, Some(since)) if since >= next => Link::Early,
            (None, Some(since)) if since > first => Link::Unsplit,
            _ => Link::Own,
        }
    }
}

impl Group {
    fn read(row: &Rec) -> Option<Self> {
        let count = |column: &str| row.integer(column).unwrap_or(0).max(0).unsigned_abs();
        Some(Self {
            code: row.string("codigo_proveedor")?,
            year: row.date("anio")?.year(),
            state: row.string("estado_contrato"),
            records: count("filas"),
            ids: count("con_numero"),
            distinct: count("distintos"),
            priced: count("con_valor"),
            value: row.decimal("valor").unwrap_or_default(),
        })
    }
}

impl Signed {
    fn new(
        accounts: &[Account],
        period: Period,
        groups: &Rows,
        undated: &Rows,
        rows: &Rows,
    ) -> Result<Self> {
        let changed = || {
            Error::unavailable(
                "COMPANY_PROCUREMENT_SOURCE_CHANGED",
                "SECOP II respondió algo distinto a lo que se le preguntó. Repite la consulta en unos minutos.",
            )
        };
        let holder = |code: &str| accounts.iter().find(|account| account.code == code);
        let mut linked = Vec::new();
        for row in rows.rows.iter().take(CONTRACT_ROWS) {
            let code = row.string("codigo_proveedor").ok_or_else(changed)?;
            let signed = row.date("fecha_de_firma").ok_or_else(changed)?;
            let account = holder(&code).filter(|_| period.contains(signed)).ok_or_else(changed)?;
            linked.push(Linked { link: account.link(signed), code, signed, row: row.clone() });
        }
        let groups: Vec<Group> = groups.rows.iter().filter_map(Group::read).collect();
        let cut = rows.rows.len() > CONTRACT_ROWS;
        let counted = |code: &str| -> u64 {
            groups.iter().filter(|group| group.code == code).map(|group| group.records).sum()
        };
        let agree = accounts.iter().all(|account| {
            let listed = linked.iter().filter(|item| item.code == account.code).count();
            listed as u64 == counted(&account.code)
        });
        let undated = undated.rows.iter().filter_map(|row| {
            Some((row.string("codigo_proveedor")?, row.integer("filas")?.unsigned_abs()))
        });
        let undated = undated.collect();
        Ok(Self { rows: linked, complete: agree && !cut, cut, groups, undated })
    }
}

impl Procurement {
    pub fn account(&self, code: &str) -> Option<&Account> {
        self.accounts.iter().find(|account| account.code == code)
    }

    /// Contracts by what ties them to the company. Every dated contract is in one place only.
    pub fn counts(&self) -> BTreeMap<Link, u64> {
        let mut out = BTreeMap::new();
        let Some(signed) = &self.signed else { return out };
        if signed.complete {
            for item in &signed.rows {
                *out.entry(item.link).or_default() += 1;
            }
            return out;
        }
        for group in &signed.groups {
            let link = self.group_link(group);
            *out.entry(link).or_default() += group.records;
        }
        out
    }

    /// What ties the contracts of one group to the company.
    pub fn group_link(&self, group: &Group) -> Link {
        self.account(&group.code).map_or(Link::Lost, |account| account.link_of_year(group.year))
    }
}

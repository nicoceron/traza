//! What a body reported since there is data: its totals at the end of every quarter.

use std::collections::BTreeMap;

use traza_kit::Result;
use traza_market::portal;
use traza_net::{
    Evidence, Rows,
    lake::{Select, eq, one_of},
};
use traza_web::App;

use crate::{
    money::{Amounts, Budget},
    period::Cut,
};

/// The account that adds up all the others.
pub const ALL: &str = "2";

/// What public money is spent for, by the account that adds it up: its name and what it means.
pub const FUNCTIONS: [(&str, &str, &str); 4] = [
    ("2.3", "Inversión", "Obras, programas y servicios para la gente"),
    ("2.1", "Funcionamiento", "Sueldos, servicios y gastos de la administración"),
    ("2.2", "Deuda", "Cuotas e intereses de sus créditos"),
    ("2.4", "Operación comercial", "Producir y vender servicios, como agua o energía"),
];

/// The totals of one report.
#[derive(Debug, Clone)]
pub struct Report {
    pub cut: Cut,
    /// The period as the source writes it, which is how its detail is asked for.
    pub written: String,
    /// What each budget adds up to.
    pub totals: BTreeMap<Budget, Amounts>,
    /// The budget of the year, by account of [`FUNCTIONS`].
    functions: BTreeMap<String, Amounts>,
}

pub struct History {
    /// Name under which the body reports.
    pub name: Option<String>,
    /// From the oldest to the newest.
    pub reports: Vec<Report>,
    pub evidence: Evidence,
}

impl Report {
    pub fn total(&self, budget: Budget) -> Amounts {
        self.totals.get(&budget).copied().unwrap_or_default()
    }

    pub fn function(&self, account: &str) -> Amounts {
        self.functions.get(account).copied().unwrap_or_default()
    }
}

impl History {
    pub async fn read(app: &App, code: &str) -> Result<Self> {
        let columns =
            ["periodo", "cuenta", "nombre_entidad", Budget::COLUMNS[0], Budget::COLUMNS[1]];
        let accounts = FUNCTIONS.iter().map(|(account, _, _)| *account).chain([ALL]);
        let select = Amounts::ask(Select::from(portal::SPENDING).columns(columns))
            .filter(eq("codigo_entidad", code))
            .filter(one_of("cuenta", accounts))
            .group(columns)
            .limit(20_000)
            .fresh(portal::FRESH);
        Ok(Self::of(portal::read(app, &select).await?))
    }

    fn of(rows: Rows) -> Self {
        let mut reports: BTreeMap<Cut, Report> = BTreeMap::new();
        let mut name: Option<(Cut, String)> = None;
        for row in &rows.rows {
            let read = row.text("periodo").and_then(|text| Some((text, Cut::read(text)?)));
            let (Some((written, cut)), Some(account)) = (read, row.text("cuenta")) else {
                continue;
            };
            let new = || Report {
                cut,
                written: written.to_owned(),
                totals: BTreeMap::new(),
                functions: BTreeMap::new(),
            };
            let report = reports.entry(cut).or_insert_with(new);
            // The same quarter under another spelling is the same report again.
            if report.written.as_str() < written {
                *report = new();
            } else if report.written != written {
                continue;
            }
            let (budget, amounts) = (Budget::read(row), Amounts::read(row));
            if account == ALL {
                *report.totals.entry(budget).or_default() += amounts;
            } else if budget == Budget::This {
                *report.functions.entry(account.to_owned()).or_default() += amounts;
            }
            if let Some(found) = row.string("nombre_entidad")
                && name.as_ref().is_none_or(|(known, _)| *known < cut)
            {
                name = Some((cut, found));
            }
        }
        let reports = reports.into_values().filter(|report| !report.totals.is_empty()).collect();
        Self { name: name.map(|(_, name)| name), reports, evidence: rows.evidence }
    }

    /// The report that somebody asked for, or the nearest one that exists.
    pub fn choose(&self, year: Option<i32>, month: Option<u32>) -> Option<&Report> {
        let of_year = |year| self.reports.iter().filter(move |report| report.cut.year == year);
        let last = self.reports.last()?;
        let Some(year) = year.filter(|year| of_year(*year).next().is_some()) else {
            return Some(last);
        };
        let exact = of_year(year).find(|report| Some(report.cut.month) == month);
        exact.or_else(|| of_year(year).next_back())
    }

    /// The same moment of every year, newest first.
    pub fn alike(&self, cut: Cut) -> Vec<&Report> {
        self.reports.iter().rev().filter(|report| report.cut.month == cut.month).collect()
    }
}

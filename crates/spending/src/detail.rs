//! One report of one body, expense by expense.
//!
//! The accounts are a tree and the source publishes every level of it: the total, the total of
//! what is invested, what was spent on salaries, and each expense on its own. Adding all the rows
//! would count each peso several times, so the splits only use the last level of each branch, and
//! they are compared with the total that the body itself reported.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use traza_kit::{Result, text::fold};
use traza_market::portal;
use traza_net::{
    Evidence, Rec, Rows,
    lake::{Select, eq},
};
use traza_web::App;

use crate::{
    history::Report,
    money::{Amounts, Budget},
    period::Cut,
    sectors,
    words::written,
};

/// Rows of one report that Traza asks for. The biggest cities have fewer.
const MOST: u32 = 50_000;

/// One expense: what it was for, where its money came from and the project it belongs to.
#[derive(Debug, Clone)]
pub struct Line {
    pub account: String,
    pub name: String,
    /// Part of the body that spends it, such as the council.
    pub section: Option<String>,
    pub budget: Budget,
    /// The budget with the words of the source.
    pub term: Option<String>,
    /// Code and name of what the money produces, only for investment.
    pub product: Option<(String, String)>,
    pub source: Option<String>,
    /// Number of the project in the national bank of projects.
    pub project: Option<String>,
    pub amounts: Amounts,
}

/// Every expense of one report.
pub struct Detail {
    /// The last level of each branch, so their sum is the total of the body.
    pub lines: Vec<Line>,
    /// What the body reported as its own totals.
    pub totals: BTreeMap<Budget, Amounts>,
    /// Names of the accounts of the third level, such as the salaries of what is invested.
    kinds: HashMap<String, String>,
    pub evidence: Evidence,
}

/// Something the money went to or came from, and how much.
#[derive(Debug, Clone)]
pub struct Share {
    pub key: String,
    pub name: String,
    pub amounts: Amounts,
}

/// Text of a column. The source writes `0` and `NO APLICA` where there is nothing to say.
fn said(row: &Rec, column: &str) -> Option<String> {
    let text = row.known(column)?;
    let nothing = text.bytes().all(|b| matches!(b, b'0' | b'.' | b'-' | b' '))
        || matches!(fold(text).as_str(), "ninguno" | "ninguna" | "sin bpin");
    (!nothing).then(|| text.to_owned())
}

const COLUMNS: [&str; 9] = [
    "cuenta",
    "nombre_cuenta",
    "nom_seccion_presupuestal",
    Budget::COLUMNS[0],
    Budget::COLUMNS[1],
    "cod_programatico_mga",
    "nom_programatico_mga",
    "nom_fuentes_financiacion",
    "bpin",
];

impl Detail {
    pub async fn read(app: &App, code: &str, report: &Report) -> Result<Self> {
        let select = Amounts::ask(Select::from(portal::SPENDING).columns(COLUMNS))
            .filter(eq("codigo_entidad", code))
            .filter(eq("periodo", &report.written))
            .group(COLUMNS)
            .asc("cuenta")
            .limit(MOST)
            .fresh(portal::FRESH);
        Ok(Self::of(portal::read(app, &select).await?))
    }

    /// What a body spent on one project, at each moment that it reported.
    pub async fn of_project(
        app: &App,
        code: &str,
        project: &str,
    ) -> Result<(Vec<(Cut, Self)>, Evidence)> {
        let columns = || ["periodo"].into_iter().chain(COLUMNS);
        let select = Amounts::ask(Select::from(portal::SPENDING).columns(columns()))
            .filter(eq("codigo_entidad", code))
            .filter(eq("bpin", project))
            .group(columns())
            .limit(MOST)
            .fresh(portal::FRESH);
        let rows = portal::read(app, &select).await?;
        let mut cuts: BTreeMap<Cut, (String, Vec<Rec>)> = BTreeMap::new();
        for row in rows.rows {
            let Some(written) = row.string("periodo") else { continue };
            let Some(cut) = Cut::read(&written) else { continue };
            let known = cuts.entry(cut).or_insert_with(|| (written.clone(), Vec::new()));
            if known.0 < written {
                *known = (written.clone(), Vec::new());
            }
            if known.0 == written {
                known.1.push(row);
            }
        }
        let evidence = rows.evidence;
        let detail = |rows| Self::of(Rows { rows, evidence: evidence.clone() });
        let details = cuts.into_iter().map(|(cut, (_, rows))| (cut, detail(rows))).collect();
        Ok((details, evidence))
    }

    fn of(rows: Rows) -> Self {
        let lines: Vec<Line> = rows.rows.iter().filter_map(line).collect();
        let mut totals: BTreeMap<Budget, Amounts> = BTreeMap::new();
        let mut kinds = HashMap::new();
        for line in &lines {
            match line.account.split('.').count() {
                1 => *totals.entry(line.budget).or_default() += line.amounts,
                3 => {
                    kinds.entry(line.account.clone()).or_insert_with(|| line.name.clone());
                }
                _ => {}
            }
        }
        Self { lines: last_level(lines), totals, kinds, evidence: rows.evidence }
    }

    /// Expenses of the budget of the year, or of what earlier years left unpaid.
    pub fn of_budget(&self, budget: Budget) -> impl Iterator<Item = &Line> {
        self.lines.iter().filter(move |line| line.budget == budget)
    }

    pub fn sum(&self, budget: Budget) -> Amounts {
        self.of_budget(budget).map(|line| line.amounts).sum()
    }

    pub fn total(&self, budget: Budget) -> Amounts {
        self.totals.get(&budget).copied().unwrap_or_default()
    }

    /// Whether the expenses of the year add up to the total.
    pub fn adds_up(&self) -> bool {
        self.evidence.complete && self.sum(Budget::This).close_to(&self.total(Budget::This))
    }

    /// Whether there is something to split at all.
    pub fn has_lines(&self) -> bool {
        self.of_budget(Budget::This).any(|line| line.account.contains('.'))
    }

    /// Salaries, purchases, transfers: what kind of expense each one is, whatever it is for.
    pub fn kinds(&self) -> Vec<Share> {
        self.split(|line| {
            let account: Vec<&str> = line.account.splitn(4, '.').take(3).collect();
            let name = self.kinds.get(&account.join("."))?;
            Some((fold(name), written(name)))
        })
    }

    /// What is invested, by sector.
    pub fn sectors(&self) -> Vec<Share> {
        self.split(|line| {
            let sector = sectors::of_product(&line.product.as_ref()?.0)?;
            Some((sector.to_owned(), sectors::name(sector)))
        })
    }

    /// What a sector paid for.
    pub fn products(&self, sector: &str) -> Vec<Share> {
        self.split(|line| {
            let (code, name) = line.product.as_ref()?;
            code.starts_with(sector).then(|| (code.clone(), written(name)))
        })
    }

    /// Who spends it inside the body: its offices, its council, its comptroller.
    pub fn sections(&self) -> Vec<Share> {
        self.split(|line| line.section.as_ref().map(|name| (fold(name), written(name))))
    }

    /// Where the money came from.
    pub fn sources(&self) -> Vec<Share> {
        self.split(|line| line.source.as_ref().map(|name| (fold(name), written(name))))
    }

    /// Projects with their number, of one sector or of all.
    pub fn projects(&self, sector: Option<&str>) -> Vec<Share> {
        self.split(|line| {
            let own =
                |sector| line.product.as_ref().is_some_and(|(code, _)| code.starts_with(sector));
            let project = line.project.as_ref().filter(|_| sector.is_none_or(own))?;
            Some((project.clone(), project.clone()))
        })
    }

    /// Adds up the expenses of the year by what `key` says of each one, largest first.
    fn split(&self, key: impl Fn(&Line) -> Option<(String, String)>) -> Vec<Share> {
        let mut shares: BTreeMap<String, Share> = BTreeMap::new();
        for line in self.of_budget(Budget::This) {
            let Some((key, name)) = key(line) else { continue };
            let share = shares.entry(key.clone());
            share.or_insert(Share { key, name, amounts: Amounts::default() }).amounts +=
                line.amounts;
        }
        let mut shares: Vec<Share> =
            shares.into_values().filter(|share| !share.amounts.is_zero()).collect();
        shares
            .sort_by_key(|share| std::cmp::Reverse((share.amounts.committed, share.amounts.paid)));
        shares
    }
}

fn line(row: &Rec) -> Option<Line> {
    let product = said(row, "cod_programatico_mga").map(|code| {
        let name = said(row, "nom_programatico_mga").unwrap_or_else(|| code.clone());
        (code, name)
    });
    Some(Line {
        account: row.text("cuenta")?.trim_end_matches('.').to_owned(),
        name: row.string("nombre_cuenta").unwrap_or_default(),
        section: said(row, "nom_seccion_presupuestal"),
        budget: Budget::read(row),
        term: said(row, Budget::COLUMNS[1]),
        product,
        source: said(row, "nom_fuentes_financiacion"),
        project: said(row, "bpin").filter(|number| number.len() >= 6),
        amounts: Amounts::read(row),
    })
}

/// Leaves out the accounts that are the sum of others.
///
/// Each part of the body reports a tree of its own for each budget. In some of them the account of
/// the last level comes twice, once whole and once split by product and source, and then only the
/// split stays.
fn last_level(lines: Vec<Line>) -> Vec<Line> {
    let mut trees: BTreeMap<_, Vec<Line>> = BTreeMap::new();
    for line in lines {
        trees.entry((line.section.clone(), line.budget, line.term.clone())).or_default().push(line);
    }
    let mut out = Vec::new();
    for tree in trees.into_values() {
        let accounts: BTreeSet<String> = tree.iter().map(|line| line.account.clone()).collect();
        // A point comes before any digit, so the first branch of an account comes right after it.
        let branches = |account: &str| {
            let inside = format!("{account}.");
            accounts.range(inside.clone()..).next().is_some_and(|next| next.starts_with(&inside))
        };
        let mut last: BTreeMap<String, Vec<Line>> = BTreeMap::new();
        for line in tree.into_iter().filter(|line| !branches(&line.account)) {
            last.entry(line.account.clone()).or_default().push(line);
        }
        out.extend(last.into_values().flat_map(without_repeats));
    }
    out
}

fn without_repeats(lines: Vec<Line>) -> Vec<Line> {
    let plain =
        |line: &Line| line.product.is_none() && line.source.is_none() && line.project.is_none();
    let (whole, split): (Vec<Line>, Vec<Line>) = lines.into_iter().partition(plain);
    let sum = |lines: &[Line]| lines.iter().map(|line| line.amounts).sum::<Amounts>();
    if !split.is_empty() && sum(&whole).close_to(&sum(&split)) {
        return split;
    }
    whole.into_iter().chain(split).collect()
}

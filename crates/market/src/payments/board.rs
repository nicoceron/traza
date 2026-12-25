//! How long every public body takes to pay, side by side. Reading all the invoices takes a while,
//! so the answer comes from the stored copy and stays ready until that copy or the day changes.

use std::{
    collections::{BTreeMap, HashMap, HashSet},
    hash::{BuildHasher, RandomState},
    sync::Arc,
};

use chrono::NaiveDate;
use parking_lot::Mutex;
use traza_kit::{Error, Result, nit, text::fold, time};
use traza_net::{
    Evidence, Lake, Select,
    lake::{LocalTable, Visited, all, any, company, gte, null},
};
use traza_web::{App, Shared};

use super::{
    pace::{Pace, Span},
    read::void,
};
use crate::{
    buyers::search::{key, usual_name},
    places,
    portal::{self, CONTRACTS, PAYMENTS, SMALL},
};

/// One body and how long it took in the last twelve months.
#[derive(Debug, Clone)]
pub struct Entry {
    pub key: String,
    pub name: String,
    pub place: Option<String>,
    /// Usual name of its department.
    pub department: Option<String>,
    pub pace: Pace,
}

/// Every body that received invoices of companies in the last twelve months.
#[derive(Debug, Default)]
pub struct Board {
    /// Those with enough paid invoices, the ones that pay sooner first.
    pub entries: Vec<Entry>,
    /// How many bodies do not have enough.
    pub few: usize,
    /// The invoices of all of them together.
    pub all: Pace,
    pub evidence: Vec<Evidence>,
    paces: HashMap<String, Pace>,
}

impl Board {
    /// The payments of one body, also when they are few.
    pub fn pace(&self, key: &str) -> Option<&Pace> {
        self.paces.get(key)
    }

    /// Bodies with enough invoices that take less than this one.
    pub fn sooner(&self, key: &str) -> Option<usize> {
        let half = self.pace(key)?.half()?;
        Some(self.entries.iter().take_while(|entry| entry.pace.half() < Some(half)).count())
    }
}

/// What the board was made from.
type Made = (String, Option<String>, NaiveDate);

/// The last board, which other questions reuse.
#[derive(Default)]
pub struct Boards(Mutex<Option<(Made, bool, Arc<Board>)>>);

struct Tables {
    payments: Arc<LocalTable>,
    contracts: Option<Arc<LocalTable>>,
}

impl Tables {
    /// `None` while nobody has downloaded the payments.
    fn open(app: &App) -> Result<Option<Self>> {
        portal::open(app, PAYMENTS)?;
        let lake = app.get::<Lake>();
        let Some(payments) = lake.local(PAYMENTS)? else { return Ok(None) };
        Ok(Some(Self { payments, contracts: lake.local(CONTRACTS)? }))
    }

    fn made(&self) -> Made {
        let generation = |table: &Arc<LocalTable>| table.manifest.generation.clone();
        (generation(&self.payments), self.contracts.as_ref().map(generation), time::today())
    }

    fn small(&self) -> bool {
        let rows = |table: &Arc<LocalTable>| table.manifest.rows;
        rows(&self.payments) <= SMALL && self.contracts.as_ref().map_or(0, rows) <= SMALL
    }
}

/// Whether this installation has a copy of the payments, which the board needs.
pub fn possible(app: &App) -> Result<bool> {
    Ok(Tables::open(app)?.is_some())
}

/// The board when it is ready. A small copy is read right here, and [`prepare`] reads a large
/// one while people go on with the board of the copy before.
pub fn board(app: &App) -> Result<Option<Arc<Board>>> {
    let Some(tables) = Tables::open(app)? else { return Ok(None) };
    let (made, sample) = (tables.made(), tables.payments.manifest.sample);
    let kept = app.get::<Boards>().0.lock().clone();
    match kept {
        Some((of, _, board)) if of == made => Ok(Some(board)),
        _ if tables.small() => refresh(app, &tables).map(Some),
        // Made-up invoices never answer for the real ones.
        Some((_, was, board)) if was == sample => Ok(Some(board)),
        _ => Ok(None),
    }
}

/// Reads the invoices again after a new copy arrives or a day passes.
pub async fn prepare(app: Shared) -> Result<()> {
    let Ok(Some(tables)) = Tables::open(&app) else { return Ok(()) };
    let made = tables.made();
    if app.get::<Boards>().0.lock().as_ref().is_some_and(|(of, ..)| *of == made) {
        return Ok(());
    }
    let work = tokio::task::spawn_blocking(move || refresh(&app, &tables).map(drop));
    work.await.map_err(Error::internal)?
}

fn refresh(app: &App, tables: &Tables) -> Result<Arc<Board>> {
    let board = Arc::new(read(tables)?);
    let kept = (tables.made(), tables.payments.manifest.sample, board.clone());
    *app.get::<Boards>().0.lock() = Some(kept);
    Ok(board)
}

/// What the rows say about one body.
#[derive(Default)]
struct Draft {
    names: BTreeMap<String, u64>,
    pace: Pace,
}

fn read(tables: &Tables) -> Result<Board> {
    let (from, _) = Span::Last.bounds();
    let paid = "fecha_real_de_pago";
    let select = Select::from(PAYMENTS)
        .columns([
            "codigo_entidad",
            "nit_entidad",
            "nombre_entidad",
            "id_del_contrato",
            "id_de_pago",
            "estado",
            "fecha_de_recepcion",
            paid,
        ])
        .filter(all([
            company("documento_proveedor"),
            any([gte(paid, from), all([null(paid), gte("fecha_de_recepcion", from)])]),
        ]));
    let today = time::today();
    let hash = RandomState::new();
    let mut seen = HashSet::new();
    let mut drafts: HashMap<String, Draft> = HashMap::new();
    let mut together = Pace::default();
    let mut rows = 0;
    tables.payments.walk(&select, |row| {
        rows += 1;
        let Some(name) = row.text(2) else { return Ok(()) };
        // The source sometimes repeats a payment.
        let payment = row.text(3).zip(row.integer(4).filter(|payment| *payment != 0));
        if payment.is_some_and(|payment| !seen.insert(hash.hash_one(payment))) {
            return Ok(());
        }
        let account = row.integer(0).map(|account| account.to_string());
        let nit = row.text(1).and_then(nit::company);
        let draft = drafts.entry(key(account, nit.as_deref(), name)).or_default();
        *draft.names.entry(name.to_owned()).or_default() += 1;
        let (received, paid) = (day(row, 6), day(row, 7));
        let void = row.text(5).is_some_and(void);
        draft.pace.count(void, received, paid, today);
        together.count(void, received, paid, today);
        Ok(())
    })?;
    let mut evidence = vec![whole(&tables.payments, select, rows)?];
    let mut known = match &tables.contracts {
        None => HashMap::new(),
        Some(contracts) => {
            let (known, read) = described(contracts, &drafts)?;
            evidence.push(read);
            known
        }
    };
    let mut board = Board { all: together, evidence, ..Board::default() };
    for (key, draft) in drafts {
        board.paces.insert(key.clone(), draft.pace.clone());
        if !draft.pace.known() {
            board.few += usize::from(!draft.pace.is_empty());
            continue;
        }
        let known = known.remove(&key).unwrap_or_default();
        let names = if known.names.is_empty() { draft.names } else { known.names };
        let name = usual_name(names).into_iter().next().unwrap_or_default();
        let (place, department) = (known.place, known.department);
        board.entries.push(Entry { key, name, place, department, pace: draft.pace });
    }
    board.entries.sort_by_cached_key(|entry| {
        let pace = &entry.pace;
        (pace.half(), pace.most(), std::cmp::Reverse(pace.paid()), fold(&entry.name))
    });
    Ok(board)
}

/// Dates are kept as the portal writes them, with the day first.
fn day(row: &Visited<'_>, column: usize) -> Option<NaiveDate> {
    row.text(column)?.get(..10)?.parse().ok()
}

/// What the contracts of a body say about it.
#[derive(Default)]
struct Known {
    names: BTreeMap<String, u64>,
    place: Option<String>,
    department: Option<String>,
    most: u64,
}

/// Names and places as the pages of the bodies write them.
fn described(
    contracts: &LocalTable,
    wanted: &HashMap<String, Draft>,
) -> Result<(HashMap<String, Known>, Evidence)> {
    let who = ["codigo_entidad", "nit_entidad", "nombre_entidad", "ciudad", "departamento"];
    let select = Select::from(CONTRACTS).columns(who).group(who).count("filas");
    let mut found: HashMap<String, Known> = HashMap::new();
    let mut groups = 0;
    contracts.walk(&select, |row| {
        groups += 1;
        let Some(name) = row.text(2) else { return Ok(()) };
        let account = row.integer(0).map(|account| account.to_string());
        let nit = row.integer(1).and_then(|nit| nit::company(&nit.to_string()));
        let key = key(account, nit.as_deref(), name);
        if !wanted.contains_key(&key) {
            return Ok(());
        }
        let rows = row.integer(5).unwrap_or_default().unsigned_abs();
        let known = found.entry(key).or_default();
        *known.names.entry(name.to_owned()).or_default() += rows;
        if rows > known.most {
            let real = |text: &&str| !fold(text).starts_with("no defin");
            let department = row.text(4).filter(real);
            known.most = rows;
            known.place = places::located(row.text(3).filter(real), department);
            known.department = department.map(places::usual);
        }
        Ok(())
    })?;
    Ok((found, whole(contracts, select, groups)?))
}

/// Where the rows of a walk came from. It went through all of them.
fn whole(table: &LocalTable, select: Select, rows: usize) -> Result<Evidence> {
    let one = table.select(&select.limit(1))?.evidence;
    Ok(Evidence { rows, complete: true, ..one })
}

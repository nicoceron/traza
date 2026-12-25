//! Complete copies of the main tables. Only the command line opens them. While they are open,
//! Traza brings one table after another and asks every few hours what changed in each one.

use std::{collections::HashMap, sync::Arc, time::Duration};

use chrono::TimeDelta;
use parking_lot::Mutex;
use traza_db::{Actor, Db, Tx};
use traza_kit::{At, Error, Result, fmt};
use traza_net::Lake;
use traza_web::{App, Shared};

use crate::{
    supply::{Supplier, Supply},
    tables::{self, GROUPS, Group, Planned},
};

/// What the copies always leave free: this much, or a tenth of a small disk.
const FREE: u64 = 20_000_000_000;
/// How long to wait before trying again a table that failed, and failed again.
const LATER: [TimeDelta; 4] =
    [TimeDelta::minutes(10), TimeDelta::hours(1), TimeDelta::hours(6), TimeDelta::hours(24)];
const SETTING: &str = "data_tables";

/// Where each table is.
#[derive(Debug, Clone)]
pub enum Stage {
    /// It is being asked or its rows are arriving.
    Coming {
        rows: u64,
    },
    /// It is complete and the source had nothing new.
    Kept {
        checked: At,
    },
    Failed {
        why: String,
        again: At,
        times: usize,
    },
}

impl Stage {
    fn due(&self, every: Option<u32>) -> bool {
        match self {
            Self::Coming { .. } => true,
            Self::Failed { again, .. } => At::now() >= *again,
            Self::Kept { checked } => At::now() - *checked >= pause(every),
        }
    }
}

/// How long a table rests, from how often its publisher says that it changes.
fn pause(every: Option<u32>) -> TimeDelta {
    match every {
        Some(1) => TimeDelta::hours(6),
        Some(days) => TimeDelta::days(i64::from(days / 4).max(1)),
        None => TimeDelta::days(7),
    }
}

/// The groups that the owner chose. Without a choice, all those that wait for nothing.
fn chosen(tx: &Tx) -> Result<Vec<&'static Group>> {
    let names: Vec<String> = tx.setting(SETTING)?.unwrap_or_default();
    let picked = |group: &&Group| {
        group.waits.is_none() && (names.is_empty() || names.iter().any(|name| name == group.name))
    };
    Ok(GROUPS.iter().filter(picked).collect())
}

/// Saves which groups come, with the names that the owner typed. None means all of them.
pub fn choose(tx: &Tx, names: &[String]) -> Result<()> {
    let open = GROUPS.iter().filter(|group| group.waits.is_none());
    for name in names {
        let Some(group) = GROUPS.iter().find(|group| group.name == name.as_str()) else {
            let known = open.map(|group| group.name).collect::<Vec<_>>().join(", ");
            return Err(Error::invalid(
                "TABLES_UNKNOWN",
                format!("Traza no conoce las tablas de {name}. Puedes pedir {known}."),
            ));
        };
        if let Some(waits) = group.waits {
            return Err(Error::forbidden("TABLES_CLOSED", waits));
        }
    }
    tx.set_setting(SETTING, &names)
}

/// The tables of the chosen groups, in order.
pub fn wanted(db: &Db) -> Result<Vec<Planned>> {
    let groups = db.read(&Actor::system("supply"), chosen)?;
    let picked = |table: &Planned| groups.iter().any(|group| group.name == table.group.name);
    Ok(tables::planned()?.into_iter().filter(picked).collect())
}

pub struct Bringer {
    stages: Mutex<HashMap<&'static str, Stage>>,
    /// Rows of each request, when they are not those of the plan.
    page: Option<u32>,
}

impl Bringer {
    pub fn new(page: Option<u32>) -> Self {
        Self { stages: Mutex::default(), page }
    }

    pub fn stage(&self, id: &str) -> Option<Stage> {
        self.stages.lock().get(id).cloned()
    }

    /// The next table that has to be asked, in the order of the list.
    fn next(&self, app: &App) -> Result<Option<Planned>> {
        if app.get::<Arc<Supplier>>().now() != Supply::Full {
            self.stages.lock().clear();
            return Ok(None);
        }
        let due = |table: &Planned| {
            self.stage(table.id()).is_none_or(|stage| stage.due(table.plan.every))
        };
        Ok(wanted(&app.db)?.into_iter().find(due))
    }

    async fn bring(&self, app: &App, table: &Planned) {
        let id = table.id();
        let times = match self.stage(id) {
            Some(Stage::Failed { times, .. }) => times,
            _ => 0,
        };
        let now = |stage| self.stages.lock().insert(id, stage);
        now(Stage::Coming { rows: 0 });
        let lake = app.get::<Lake>();
        let done = match room(app, table) {
            Ok(()) => {
                let order = Arc::new(table.order(self.page));
                lake.bring(&order, |rows| drop(now(Stage::Coming { rows }))).await
            }
            Err(error) => Err(error),
        };
        match done {
            Ok(()) => now(Stage::Kept { checked: At::now() }),
            // Someone closed the copies meanwhile. What arrived waits until they open again.
            Err(error) if error.is("BULK_LOCKED") || error.is("LIVE_DATA_OFF") => {
                self.stages.lock().remove(id)
            }
            Err(error) => {
                tracing::warn!(table = id, %error, "table not copied");
                let later = LATER[times.min(LATER.len() - 1)];
                now(Stage::Failed {
                    why: error.message().to_owned(),
                    again: At::now() + later,
                    times: times + 1,
                })
            }
        };
    }
}

/// Refuses a table that would fill the disk.
fn room(app: &App, table: &Planned) -> Result<()> {
    let copy = app.get::<Lake>().size(table.id()).unwrap_or(0);
    let kept = FREE.min(fs4::total_space(&app.cfg.data)? / 10);
    let needed = kept + table.plan.bytes.max(copy);
    let free = fs4::available_space(&app.cfg.data)?;
    if free >= needed {
        return Ok(());
    }
    Err(Error::unavailable(
        "DISK_FULL",
        format!(
            "Quedan {} en el disco y para copiar esta tabla hacen falta {}.",
            fmt::bytes(free),
            fmt::bytes(needed)
        ),
    ))
}

/// Brings what is due, one table at a time, for as long as Traza is open.
pub async fn keep_up(app: Shared) {
    let bringer = app.get::<Arc<Bringer>>();
    loop {
        match bringer.next(&app) {
            Ok(Some(table)) => bringer.bring(&app, &table).await,
            Ok(None) => tokio::time::sleep(Duration::from_secs(2)).await,
            Err(error) => {
                tracing::warn!(%error, "tables not brought");
                tokio::time::sleep(Duration::from_mins(1)).await;
            }
        }
    }
}

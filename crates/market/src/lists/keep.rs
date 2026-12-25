//! The copy of each list kept in this installation, and when it is read again.

use std::{
    sync::Arc,
    time::{Duration, Instant},
};

use chrono::TimeDelta;
use futures::{StreamExt, stream::FuturesUnordered};
use serde::{Deserialize, Serialize};
use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result, digest};
use traza_net::{
    Access, Lake,
    lake::{LocalTable, Manifest},
};
use traza_source::capability;
use traza_web::{App, Shared};

use super::{
    Failure, LISTS, List, Source,
    entry::{Entry, Trust, Who},
    read::{Reading, closed, made_up, read},
};
use crate::portal;

/// A copy older than this is read again before it is used.
pub(super) const CURRENT: TimeDelta = TimeDelta::hours(24);
/// Beyond this a copy can still find somebody, but no longer says that nobody is there.
const TRUSTED: TimeDelta = TimeDelta::days(7);
/// After a failure people get the copy, or the same failure, instead of waiting for the source.
const PAUSE: Duration = Duration::from_secs(60);

/// How long a question waits for a list that somebody else is already reading.
const TURN: Duration = Duration::from_secs(8);

/// One file or table that a list was read from.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Part {
    pub url: String,
    pub read_at: At,
    pub sha256: String,
    pub bytes: u64,
    /// Digest of what was kept from it.
    pub kept_sha256: String,
}

/// What is known about a stored copy besides its names.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Copy {
    generation: String,
    pub read_at: At,
    /// Date the source gives to its list, as it writes it.
    pub published: Option<String>,
    pub parts: Vec<Part>,
    /// Codes of what could not be read. A complete copy has none.
    pub gaps: Vec<String>,
    /// Companies and people, without counting their other names.
    pub records: u64,
    pub companies: u64,
    /// Other names of companies that the source trusts.
    pub other_names: u64,
    pub sample: bool,
    /// Version of the stored table that the copy was made from, when it was one.
    made_from: Option<String>,
}

/// A list as this installation has it now.
pub(super) struct Kept {
    pub copy: Copy,
    pub table: Arc<LocalTable>,
    /// It was read from the source just now.
    pub fetched: bool,
    /// Why the copy could not be renewed.
    pub failure: Option<Error>,
}

impl Kept {
    /// What keeps this copy from saying that somebody is not on the list.
    pub fn gaps(&self) -> Vec<String> {
        let mut gaps = self.copy.gaps.clone();
        gaps.extend(too_old(self.copy.read_at));
        gaps
    }
}

/// The code of a reading so old that finding nobody in it proves nothing.
pub(super) fn too_old(read_at: At) -> Option<String> {
    (At::now() - read_at > TRUSTED).then(|| "LIST_COPY_OLD".to_owned())
}

fn actor() -> Actor {
    Actor::system("official-lists")
}

/// The best copy there is: renewed when it is old and the source answers.
pub(super) async fn current(app: &App, list: &'static List) -> Result<Kept> {
    if let Some(kept) = usable(app, list)? {
        return Ok(kept);
    }
    let old = stored(app, list)?;
    let Ok(mut turn) = tokio::time::timeout(TURN, list.turn.lock()).await else {
        return old.ok_or_else(|| {
            Error::unavailable(
                "SOURCE_BUSY",
                "Traza todavía está leyendo esta lista. Repite la consulta en un minuto.",
            )
        });
    };
    // Somebody else may have read it while this question waited.
    if let Some(kept) = usable(app, list)? {
        return Ok(kept);
    }
    let failure = match &*turn {
        Some(last) if last.at.elapsed() < PAUSE => last.error.clone(),
        _ => match renew(app, list, &mut turn).await {
            Ok(kept) => return Ok(kept),
            Err(error) => error,
        },
    };
    match old {
        Some(old) => Ok(Kept { failure: Some(failure), ..old }),
        None => Err(failure),
    }
}

/// Starts reading the lists that have no current copy, waits for them at most `patience` and says
/// which ones were read. A reading that takes longer goes on by itself, so the next question
/// finds it done.
pub async fn ready(app: &Shared, lists: &[&'static List], patience: Duration) -> Vec<&'static str> {
    if capability::require(app, capability::SCREENING).is_err() {
        return Vec::new();
    }
    let started = lists.iter().filter(|list| !list.only_people()).map(|list| {
        let (app, list) = (app.clone(), *list);
        tokio::spawn(async move {
            let kept = current(&app, list).await;
            kept.is_ok_and(|kept| kept.fetched).then_some(list.id)
        })
    });
    let mut readings: FuturesUnordered<_> = started.collect();
    let mut read = Vec::new();
    let all = async {
        while let Some(done) = readings.next().await {
            read.extend(done.ok().flatten());
        }
    };
    if tokio::time::timeout(patience, all).await.is_err() {
        tracing::info!("some official lists are still being read");
    }
    read
}

/// The copy of every list that this installation has now, without asking any source.
pub fn held(app: &App) -> Result<Vec<(&'static List, Option<Copy>)>> {
    LISTS.iter().map(|list| Ok((list, stored(app, list)?.map(|kept| kept.copy)))).collect()
}

/// The stored copy, when there is no reason to read the list again.
fn usable(app: &App, list: &List) -> Result<Option<Kept>> {
    let Some(kept) = stored(app, list)? else { return Ok(None) };
    let current = At::now() - kept.copy.read_at < CURRENT
        && kept.copy.made_from == made_from(app.get::<Lake>(), list)?;
    Ok(current.then_some(kept))
}

/// Version of the stored table behind a list, when the installation has that table.
pub(super) fn made_from(lake: &Lake, list: &List) -> Result<Option<String>> {
    let (Source::Table(dataset) | Source::People(dataset)) = list.source else { return Ok(None) };
    Ok(lake.local(dataset)?.map(|table| table.manifest.generation.clone()))
}

/// The copy that this installation has of what it shows now. Made-up names never answer for a
/// real list, so they are kept apart.
fn stored(app: &App, list: &List) -> Result<Option<Kept>> {
    let lake = app.get::<Lake>();
    let sample = made_up(lake, list);
    let Some(table) = lake.local(&list.table(sample))? else { return Ok(None) };
    let copy: Option<Option<String>> = app.db.read(&actor(), |tx| {
        tx.one(
            "SELECT copy_json FROM market_list WHERE list_id = ? AND sample = ?",
            (list.id, sample),
            |row| row.get(0),
        )
    })?;
    let Some(text) = copy.flatten() else { return Ok(None) };
    let copy: Copy = serde_json::from_str(&text)?;
    let same = copy.generation == table.manifest.generation;
    Ok(same.then_some(Kept { copy, table, fetched: false, failure: None }))
}

fn failed_since(tx: &Tx, list: &List, since: At) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM market_list
         WHERE list_id = ? AND NOT sample AND error_code IS NOT NULL AND tried_at > ?",
        (list.id, since.stamp()),
    )
}

/// Reads a list from its source and keeps it, or notes why it could not.
async fn renew(app: &App, list: &'static List, turn: &mut Option<Failure>) -> Result<Kept> {
    let read = match closed(app, list) {
        Some(error) => Err(error),
        None => read(app, list.source).await.and_then(|reading| save(app, list, reading)),
    };
    if let Err(error) = &read
        && !portal::switched_off(error)
    {
        tracing::warn!(list = list.id, code = error.code(), "official list not read");
        *turn = Some(Failure { at: Instant::now(), error: error.clone() });
        app.db.write(&actor(), |tx| {
            tx.run(
                "INSERT INTO market_list (list_id, sample, tried_at, error_code)
                 VALUES (?, ?, ?, ?) ON CONFLICT (list_id, sample) DO UPDATE
                 SET tried_at = excluded.tried_at, error_code = excluded.error_code",
                (list.id, made_up(app.get(), list), tx.now().stamp(), error.code()),
            )
        })?;
    }
    read
}

fn save(app: &App, list: &List, reading: Reading) -> Result<Kept> {
    let now = At::now();
    let companies = |entry: &&Entry| entry.who != Some(Who::Person);
    let count = |keep: &dyn Fn(&&Entry) -> bool| {
        reading.entries.iter().filter(|entry| keep(entry)).count() as u64
    };
    let copy = Copy {
        generation: format!("{}-{}", now.timestamp_millis(), &digest(&reading.parts)[..12]),
        read_at: reading.parts.iter().map(|part| part.read_at).min().unwrap_or(now),
        published: reading.published,
        gaps: reading.gaps,
        records: count(&|entry| entry.trust == Trust::Main),
        companies: count(&|entry| companies(entry) && entry.trust == Trust::Main),
        other_names: count(&|entry| companies(entry) && entry.trust == Trust::Strong),
        parts: reading.parts,
        sample: reading.sample,
        made_from: reading.made_from,
    };
    let manifest = Manifest {
        dataset: list.table(copy.sample),
        name: list.name().to_owned(),
        generation: copy.generation.clone(),
        started_at: now,
        finished_at: None,
        source_updated_at: copy.published.as_deref().and_then(At::parse),
        columns: Entry::columns(),
        excluded: Vec::new(),
        rows: 0,
        expected: Some(reading.entries.len() as u64),
        sha256: String::new(),
        sample: copy.sample,
    };
    let lake = app.get::<Lake>();
    let mut loader = lake.loader(manifest)?;
    let rows = reading.entries.iter().map(Entry::row).collect::<Result<Vec<_>>>();
    let written = rows
        .and_then(|rows| {
            rows.chunks(5_000).try_for_each(|page| loader.append(page, &digest(&page)))
        })
        .and_then(|()| loader.index(["sorted", "plain", "number", "account"]));
    if let Err(error) = written {
        loader.discard();
        return Err(error);
    }
    let table = lake.publish(loader)?;
    app.db.write(&actor(), |tx| {
        tx.run(
            "INSERT INTO market_list (list_id, sample, tried_at, copy_json) VALUES (?, ?, ?, ?)
             ON CONFLICT (list_id, sample) DO UPDATE SET tried_at = excluded.tried_at,
             error_code = NULL, copy_json = excluded.copy_json",
            (list.id, copy.sample, tx.now().stamp(), serde_json::to_string(&copy)?),
        )
    })?;
    Ok(Kept { copy, table, fetched: reading.live, failure: None })
}

/// Renews the copies that are close to a day old, one after another. It needs permission for
/// complete downloads, because nobody is asking for these lists in particular.
pub async fn refresh_old(app: &App) -> Result<()> {
    let paused = capability::require(app, capability::SCREENING).is_err();
    if paused || app.get::<Lake>().net().access() != Access::Bulk {
        return Ok(());
    }
    let readable = |list: &&List| !list.only_people() && closed(app, list).is_none();
    for list in LISTS.iter().filter(readable) {
        let current = stored(app, list)?
            .is_some_and(|kept| At::now() - kept.copy.read_at < CURRENT - TimeDelta::hours(4));
        let failed =
            app.db.read(&actor(), |tx| failed_since(tx, list, tx.now() - TimeDelta::hours(1)))?;
        if current || failed {
            continue;
        }
        let mut turn = list.turn.lock().await;
        // A source that fails keeps its last copy and never stops the others.
        if let Err(error) = renew(app, list, &mut turn).await {
            tracing::info!(list = list.id, code = error.code(), "list kept as it was");
        }
    }
    Ok(())
}

//! The copy of each list kept in this installation, and when it is read again.

use std::{sync::Arc, time::Duration};

use chrono::TimeDelta;
use futures::future::join_all;
use serde::{Deserialize, Serialize};
use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result, digest};
use traza_net::{
    Access, Fetch, Lake, Net,
    lake::{LocalTable, Manifest, PORTAL},
};
use traza_web::{App, Shared};
use url::Url;

use super::{
    LISTS, List, Source, bank, colombia,
    entry::{Entry, Trust, Who},
    eu, ofac, un,
};
use crate::portal::{self, CONTRACTS, kept};

/// A copy older than this is read again before it is used.
const CURRENT: TimeDelta = TimeDelta::hours(24);
/// Beyond this a copy can still find somebody, but no longer says that nobody is there.
const TRUSTED: TimeDelta = TimeDelta::days(7);
/// After a failure people get the copy at once instead of waiting for the source again.
const PAUSE: TimeDelta = TimeDelta::minutes(2);

/// How long a question waits for a list that somebody else is already reading.
const TURN: Duration = Duration::from_secs(8);

const EU_TOKEN: &str = "TRAZA_EU_SANCTIONS_TOKEN";
const BANK_KEY: &str = "TRAZA_WORLD_BANK_KEY";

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
        if At::now() - self.copy.read_at > TRUSTED {
            gaps.push("LIST_COPY_OLD".into());
        }
        gaps
    }
}

struct Reading {
    entries: Vec<Entry>,
    parts: Vec<Part>,
    published: Option<String>,
    gaps: Vec<String>,
    made_from: Option<String>,
    sample: bool,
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
    let Ok(_turn) = tokio::time::timeout(TURN, list.turn.lock()).await else {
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
    match renew(app, list).await {
        Ok(kept) => Ok(kept),
        Err(error) => match old {
            Some(old) => Ok(Kept { failure: Some(error), ..old }),
            None => Err(error),
        },
    }
}

/// Starts reading the lists that have no current copy and waits for them at most `patience`.
/// A reading that takes longer goes on by itself, so the next question finds it done.
pub async fn ready(app: &Shared, lists: &[&'static List], patience: Duration) {
    let readings = lists.iter().filter(|list| !list.only_people()).map(|list| {
        let (app, list) = (app.clone(), *list);
        tokio::spawn(async move { current(&app, list).await.is_ok() })
    });
    if tokio::time::timeout(patience, join_all(readings)).await.is_err() {
        tracing::info!("some official lists are still being read");
    }
}

/// The copy of every list that this installation has now, without asking any source.
pub fn held(app: &App) -> Result<Vec<(&'static List, Option<Copy>)>> {
    LISTS.iter().map(|list| Ok((list, stored(app, list)?.map(|kept| kept.copy)))).collect()
}

/// The stored copy, when there is no reason to read the list again.
fn usable(app: &App, list: &List) -> Result<Option<Kept>> {
    let Some(kept) = stored(app, list)? else { return Ok(None) };
    let now = At::now();
    let current = now - kept.copy.read_at < CURRENT
        && kept.copy.made_from == made_from(app.get::<Lake>(), list)?;
    let resting = app.db.read(&actor(), |tx| failed_since(tx, list, now - PAUSE))?;
    Ok((current || resting).then_some(kept))
}

/// Version of the stored table behind a list, when the installation has that table.
fn made_from(lake: &Lake, list: &List) -> Result<Option<String>> {
    let (Source::Table(dataset) | Source::People(dataset)) = list.source else { return Ok(None) };
    Ok(lake.local(dataset)?.map(|table| table.manifest.generation.clone()))
}

fn demonstration(lake: &Lake) -> bool {
    portal::sample(lake, CONTRACTS)
}

fn stored(app: &App, list: &List) -> Result<Option<Kept>> {
    let lake = app.get::<Lake>();
    let Some(table) = lake.local(&list.table())? else { return Ok(None) };
    let copy: Option<Option<String>> = app.db.read(&actor(), |tx| {
        tx.one("SELECT copy_json FROM market_list WHERE list_id = ?", [list.id], |row| row.get(0))
    })?;
    let Some(text) = copy.flatten() else { return Ok(None) };
    let copy: Copy = serde_json::from_str(&text)?;
    // Made-up names never answer for a real list.
    let honest = !copy.sample || demonstration(lake);
    let same = copy.generation == table.manifest.generation;
    Ok((honest && same).then_some(Kept { copy, table, fetched: false, failure: None }))
}

fn failed_since(tx: &Tx, list: &List, since: At) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM market_list WHERE list_id = ? AND error_code IS NOT NULL AND tried_at > ?",
        (list.id, since.stamp()),
    )
}

/// Why this installation would not ask the source of a list, when that is so.
pub fn closed(app: &App, list: &List) -> Option<Error> {
    let lake = app.get::<Lake>();
    let file = match list.source {
        Source::Ofac => Some(ofac::MAIN),
        Source::Un => Some(un::FILE),
        Source::Eu => Some(eu::FILE),
        Source::Bank => Some(bank::FILE),
        Source::Table(_) | Source::People(_) => None,
    };
    let here = match file {
        Some(url) => demonstration(lake) && sample(url).is_some(),
        None => matches!(made_from(lake, list), Ok(Some(_))),
    };
    if here {
        return None;
    }
    let url = file.and_then(|url| Url::parse(url).ok());
    let host = url.as_ref().and_then(Url::host_str).unwrap_or(PORTAL);
    let refused = (!lake.net().allows(host))
        .then(|| Error::forbidden("SOURCE_NOT_ALLOWED", "Traza no lee esta lista."));
    match list.source {
        // Nobody has confirmed yet that it may be read, whether sources are on or off.
        Source::Un if refused.is_some() => refused,
        _ if lake.net().access() == Access::Off => Some(Net::off()),
        _ if refused.is_some() => refused,
        Source::Eu => secret(EU_TOKEN).err(),
        Source::Bank => secret(BANK_KEY).err(),
        _ => None,
    }
}

/// Reads a list from its source and keeps it, or notes why it could not.
async fn renew(app: &App, list: &'static List) -> Result<Kept> {
    let read = match closed(app, list) {
        Some(error) => Err(error),
        None => read(app, list.source).await.and_then(|reading| save(app, list, reading)),
    };
    if let Err(error) = &read
        && !portal::switched_off(error)
    {
        tracing::warn!(list = list.id, code = error.code(), "official list not read");
        app.db.write(&actor(), |tx| {
            tx.run(
                "INSERT INTO market_list (list_id, tried_at, error_code) VALUES (?, ?, ?)
                 ON CONFLICT (list_id) DO UPDATE
                 SET tried_at = excluded.tried_at, error_code = excluded.error_code",
                (list.id, tx.now().stamp(), error.code()),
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
        dataset: list.table(),
        name: list.name().to_owned(),
        generation: copy.generation.clone(),
        started_at: now,
        finished_at: None,
        source_updated_at: copy.published.as_deref().and_then(moment),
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
            "INSERT INTO market_list (list_id, tried_at, copy_json) VALUES (?, ?, ?)
             ON CONFLICT (list_id) DO UPDATE SET tried_at = excluded.tried_at,
             error_code = NULL, copy_json = excluded.copy_json",
            (list.id, tx.now().stamp(), serde_json::to_string(&copy)?),
        )
    })?;
    Ok(Kept { copy, table, fetched: true, failure: None })
}

/// A date a source gives to its list. `None` when it is not a moment in time.
pub(super) fn moment(text: &str) -> Option<At> {
    At::parse(text)
}

async fn read(app: &App, source: Source) -> Result<Reading> {
    match source {
        Source::Ofac => ofac(app).await,
        Source::Un => {
            let (body, mut part) = file(app, Fetch::new(address(un::FILE)?)).await?;
            let found = un::read(&body)?;
            part.kept_sha256 = kept(&found.entries).0;
            let gaps = (found.left_out > 0).then(|| "UN_ENTITY_SCHEMA_PARTIAL".to_owned());
            let mut reading = Reading::of(app, found.entries, part);
            reading.published = found.generated;
            reading.gaps.extend(gaps);
            Ok(reading)
        }
        Source::Eu => {
            let mut url = address(eu::FILE)?;
            url.query_pairs_mut().append_pair("token", &secret(EU_TOKEN)?);
            let (body, part) = file(app, Fetch::new(url).max_bytes(eu::BYTES).timeout(90)).await?;
            let (entries, published) = eu::read(&body)?;
            Ok(Reading { published, ..Reading::of(app, entries, part) })
        }
        Source::Bank => {
            let mut fetch = Fetch::new(address(bank::FILE)?);
            if !demonstration(app.get::<Lake>()) {
                fetch = fetch.header("apikey", secret(BANK_KEY)?);
            }
            let (body, part) = file(app, fetch).await?;
            Ok(Reading::of(app, bank::read(&body)?, part))
        }
        Source::Table(dataset) => table(app.get::<Lake>(), dataset).await,
        Source::People(_) => Err(Error::internal("this list is asked about one person at a time")),
    }
}

impl Reading {
    fn of(app: &App, entries: Vec<Entry>, mut part: Part) -> Self {
        part.kept_sha256 = kept(&entries).0;
        Self {
            entries,
            parts: vec![part],
            published: None,
            gaps: Vec::new(),
            made_from: None,
            sample: demonstration(app.get::<Lake>()),
        }
    }
}

/// The main names are needed. Without the other names the copy says that it is incomplete, and
/// without the countries it only has less to tell two companies apart.
async fn ofac(app: &App) -> Result<Reading> {
    let (body, part) = file(app, Fetch::new(address(ofac::MAIN)?)).await?;
    let mut entries = ofac::main(&body)?;
    let (names, places) = tokio::join!(
        file(app, Fetch::new(address(ofac::OTHER_NAMES)?)),
        file(app, Fetch::new(address(ofac::PLACES)?)),
    );
    if let Ok(countries) = places.and_then(|(body, _)| ofac::countries(&body)) {
        for entry in &mut entries {
            entry.country = countries.get(&entry.record).cloned();
        }
    }
    let mut reading = Reading::of(app, Vec::new(), part);
    reading.parts[0].kept_sha256 = kept(&entries).0;
    let names = names.and_then(|(body, part)| Ok((ofac::other_names(&body, &entries)?, part)));
    reading.entries = entries;
    match names {
        Ok((names, mut part)) => {
            part.kept_sha256 = kept(&names).0;
            reading.parts.push(part);
            reading.entries.extend(names);
        }
        Err(error) => reading.gaps.push(error.code().to_owned()),
    }
    Ok(reading)
}

async fn table(lake: &Lake, dataset: &str) -> Result<Reading> {
    let published = portal::publication(lake, dataset, 3600).await?;
    let (entries, rows) = colombia::read(lake, dataset).await?;
    let local = lake.local(dataset)?;
    let part = Part {
        url: portal::page(dataset),
        read_at: rows.evidence.fetched_at,
        sha256: rows.evidence.sha256.clone(),
        bytes: kept(&rows.rows).1,
        kept_sha256: kept(&entries).0,
    };
    Ok(Reading {
        entries,
        parts: vec![part],
        published: published.updated_at.map(|at| at.stamp()),
        gaps: (!rows.evidence.complete).then(|| "LIST_CUT".to_owned()).into_iter().collect(),
        made_from: local.as_ref().map(|table| table.manifest.generation.clone()),
        sample: local.is_some_and(|table| table.manifest.sample),
    })
}

fn address(url: &str) -> Result<Url> {
    Url::parse(url).map_err(Error::internal)
}

/// A key the operator sets for a source that asks for one.
fn secret(name: &str) -> Result<String> {
    std::env::var(name).ok().filter(|key| !key.trim().is_empty()).ok_or_else(|| {
        Error::unavailable(
            "LIST_KEY_MISSING",
            "Esta fuente pide una clave que falta en la instalación de Traza.",
        )
    })
}

/// One file of a list, or its made-up counterpart in a demonstration.
async fn file(app: &App, fetch: Fetch) -> Result<(Vec<u8>, Part)> {
    let lake = app.get::<Lake>();
    let mut address = fetch.url.clone();
    address.set_query(None);
    let part = |sha256: String, bytes: usize, read_at: At| Part {
        url: address.to_string(),
        read_at,
        sha256,
        bytes: bytes as u64,
        kept_sha256: String::new(),
    };
    if demonstration(lake)
        && let Some(text) = sample(address.as_str())
    {
        let part = part(traza_kit::sha256(text), text.len(), At::now());
        return Ok((text.as_bytes().to_vec(), part));
    }
    let reply = lake.net().get(fetch.fresh(CURRENT.num_seconds().unsigned_abs() / 2)).await?;
    let part = part(reply.sha256.clone(), reply.bytes.len(), reply.fetched_at);
    Ok((reply.bytes.to_vec(), part))
}

/// Made-up files. The list of the European Union has none on purpose, so that a demonstration
/// also shows what happens when a list cannot be read.
fn sample(url: &str) -> Option<&'static str> {
    match url {
        ofac::MAIN => Some(include_str!("../../sample/lists/ofac-sdn.csv")),
        ofac::OTHER_NAMES => Some(include_str!("../../sample/lists/ofac-alt.csv")),
        ofac::PLACES => Some(include_str!("../../sample/lists/ofac-add.csv")),
        un::FILE => Some(include_str!("../../sample/lists/onu.xml")),
        bank::FILE => Some(include_str!("../../sample/lists/banco-mundial.json")),
        _ => None,
    }
}

/// Renews the copies that are close to a day old, one after another. It needs permission for
/// complete downloads, because nobody is asking for these lists in particular.
pub async fn refresh_old(app: &App) -> Result<()> {
    if app.get::<Lake>().net().access() != Access::Bulk {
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
        let _turn = list.turn.lock().await;
        // A source that fails keeps its last copy and never stops the others.
        if let Err(error) = renew(app, list).await {
            tracing::info!(list = list.id, code = error.code(), "list kept as it was");
        }
    }
    Ok(())
}

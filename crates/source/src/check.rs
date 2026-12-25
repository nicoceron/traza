//! Compares each source with what its readers expect, and closes it when they cannot use it.

use std::collections::BTreeMap;

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result, canonical, choice, digest};
use traza_net::{
    Access, Lake,
    lake::{Kind, Manifest},
};
use traza_web::{App, Shared};

use crate::{
    adoption,
    capability::{self, BUYERS, DECISIONS, DIRECTORY, LOOKUP, SPENDING},
    catalog, contract,
    incident::{self, Active, Failure, Proof, SourceProof},
    layer::{self, Edition},
    reader::{self, COMPANIES, Changes, Table},
};

/// Groups that read tables of the national portal.
pub const GROUPS: [&str; 5] = [LOOKUP, DIRECTORY, BUYERS, DECISIONS, SPENDING];
/// How often a stored file is read whole, and how often the portal is asked without a person.
const DAILY: TimeDelta = TimeDelta::hours(24);
const LAYERS: &str = "retained-city-geo/1";
/// How the contract calls the file with the data of a layer.
const FEATURES: &str = "features.parquet";

choice! {
    /// Where a table was looked at.
    pub enum Place {
        Stored = "stored" => "En la copia de esta instalación",
        Published = "published" => "En la fuente",
    }
}

/// What a table looked like when it was compared.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Seen {
    pub dataset: String,
    pub place: Place,
    pub observed_at: At,
    /// When the source last changed its rows.
    pub updated_at: Option<At>,
    pub columns: Vec<(String, Kind)>,
    /// Digest of the description that was read, or of the stored rows.
    pub sha256: String,
}

/// One table of a group and how it differs from what its reader expects.
pub struct Found {
    pub table: &'static Table,
    pub seen: Seen,
    pub changes: Changes,
}

/// Looks at the stored copy of a table.
pub fn stored(lake: &Lake, table: &Table) -> Result<Option<Seen>> {
    Ok(lake.local(table.dataset)?.map(|copy| seen(&copy.manifest)))
}

fn seen(manifest: &Manifest) -> Seen {
    Seen {
        dataset: manifest.dataset.clone(),
        place: Place::Stored,
        observed_at: At::now(),
        updated_at: manifest.source_updated_at,
        columns: manifest.columns.clone(),
        sha256: digest(&(&manifest.generation, &manifest.sha256)),
    }
}

/// Asks the portal what a table looks like now. It reads the description, never the rows.
pub async fn published(lake: &Lake, table: &Table) -> Result<Seen> {
    let now = lake.schema_within(table.dataset, 0).await?;
    Ok(Seen {
        dataset: table.dataset.into(),
        place: Place::Published,
        observed_at: now.fetched_at,
        updated_at: now.updated_at,
        columns: now.columns.iter().map(|(name, kind)| (name.clone(), Kind::of(kind))).collect(),
        sha256: now.sha256,
    })
}

/// The last time a table was compared.
pub fn last(tx: &Tx, dataset: &str, place: Place) -> Result<Option<Seen>> {
    tx.doc(
        "SELECT payload_json FROM source_table_check WHERE dataset = ? AND place = ?",
        (dataset, place),
    )
}

pub(crate) fn remember(tx: &Tx, seen: &Seen) -> Result<()> {
    tx.run(
        "INSERT INTO source_table_check VALUES (?1, ?2, ?3, ?4)
         ON CONFLICT (dataset, place) DO UPDATE SET checked_at = ?3, payload_json = ?4",
        (&seen.dataset, seen.place, seen.observed_at, canonical(seen)),
    )?;
    Ok(())
}

/// The report of a change that a group cannot work with. Only the groups that the installation
/// may close on its own have one.
pub(crate) fn failure(id: &str, found: &Found, observation: String) -> Option<Failure> {
    let (source, code) = match id {
        BUYERS => (found.table.dataset.to_owned(), "BUYER_SCHEMA_CHANGED"),
        DIRECTORY if found.table == &COMPANIES => {
            (found.table.identity(), "DIRECTORY_SCHEMA_DRIFT")
        }
        _ => return None,
    };
    (!found.changes.breaking.is_empty()).then(|| Failure {
        capability_id: id.into(),
        source_id: source,
        producer_version: found.table.version.into(),
        expected_schema_sha256: found.table.schema_sha256(),
        revision_id: None,
        manifest_sha256: None,
        category: "required_metadata_schema".into(),
        code: code.into(),
        observation_id: observation,
        observed_schema_sha256: Some(digest(&found.seen.columns)),
        response_sha256: Some(found.seen.sha256.clone()),
        observed_at: found.seen.observed_at,
        evidence: None,
    })
}

/// The only identity that may report a change of format.
pub(crate) fn monitor() -> Actor {
    Actor::system("source-monitor")
}

/// Asks the portal about every table of a group. A change that its readers cannot work with
/// closes the group for everyone.
///
/// When nobody asked for it, a group that reads its own stored copy stays open: the copy is
/// still good, and a broken one would be noticed as soon as it arrives.
pub async fn look(app: &App, id: &str, asked: bool) -> Result<Vec<Found>> {
    look_at(app, id, reader::tables(id).iter(), asked).await
}

/// The same, for some of the tables of a group.
pub(crate) async fn look_at(
    app: &App,
    id: &str,
    tables: impl Iterator<Item = &'static Table>,
    asked: bool,
) -> Result<Vec<Found>> {
    let lake = app.get::<Lake>();
    let mut all = Vec::new();
    for table in tables {
        let seen = published(lake, table).await?;
        all.push(Found { table, changes: table.compare(&seen.columns), seen });
    }
    app.db.write(&monitor(), |tx| {
        for found in &all {
            remember(tx, &found.seen)?;
            let closes = asked || !matches!(lake.local(found.table.dataset), Ok(Some(_)));
            let failure = failure(id, found, format!("look:{}", tx.id("table")));
            if let Some(failure) = failure.filter(|_| closes) {
                incident::record(tx, &failure)?;
            }
        }
        Ok(())
    })?;
    Ok(all)
}

/// Runs a read of a group and notices when the source rejects it because it changed.
///
/// The group must be open before the read and after it, so a pause that arrives while the source
/// answers also counts.
pub async fn read<T>(app: &App, id: &str, work: impl Future<Output = Result<T>>) -> Result<T> {
    const SUSPICIOUS: [&str; 3] =
        ["SOURCE_REJECTED_QUERY", "SOURCE_FORMAT_CHANGED", "COLUMN_MISSING"];
    capability::require(app, id)?;
    let answer = work.await;
    if let Err(error) = &answer
        && SUSPICIOUS.iter().any(|code| error.is(code))
        && let Err(error) = look(app, id, false).await
    {
        tracing::warn!(%error, capability = id, "a source that failed could not be compared");
    }
    capability::require(app, id)?;
    answer
}

/// Looks at every new copy of a table, keeps stored files whole and, where complete downloads
/// are allowed, asks the portal once a day. A check that fails does not stop the others.
pub async fn watch(app: Shared) -> Result<()> {
    let Some(lake) = app.find::<Lake>() else { return Ok(()) };
    let mut checks = vec![compare_copies(&app, lake), adoption::settle(&app, lake)];
    for binding in catalog::ALL.iter() {
        if let Some(name) = catalog::layer_of(&binding.capability_id) {
            checks.push(check_layer(&app, lake, &binding.capability_id, name));
        }
    }
    if lake.net().access() == Access::Bulk {
        for id in GROUPS {
            if due(&app, id)? {
                checks.push(look(&app, id, false).await.map(drop));
            }
        }
    }
    checks.into_iter().collect()
}

/// Compares each stored copy once, for every group that reads it.
fn compare_copies(app: &App, lake: &Lake) -> Result<()> {
    let readers: Vec<(&str, &'static Table)> =
        GROUPS.iter().flat_map(|id| reader::tables(id).iter().map(|table| (*id, table))).collect();
    let mut news: Vec<Seen> = Vec::new();
    for (_, table) in &readers {
        // A copy that cannot be opened does not keep the others from being compared.
        let Ok(Some(seen)) = stored(lake, table) else { continue };
        let last = app.db.read(&monitor(), |tx| last(tx, table.dataset, Place::Stored))?;
        let known = last.is_some_and(|last| last.sha256 == seen.sha256);
        if !known && news.iter().all(|new| new.dataset != seen.dataset) {
            news.push(seen);
        }
    }
    if news.is_empty() {
        return Ok(());
    }
    app.db.write(&monitor(), |tx| {
        for seen in news {
            for (id, table) in readers.iter().filter(|(_, table)| table.dataset == seen.dataset) {
                let found =
                    Found { table, changes: table.compare(&seen.columns), seen: seen.clone() };
                if let Some(failure) = failure(id, &found, format!("copy:{id}:{}", seen.sha256)) {
                    incident::record(tx, &failure)?;
                }
            }
            remember(tx, &seen)?;
        }
        Ok(())
    })
}

/// Whether nobody has asked the portal about a group in a day.
fn due(app: &App, id: &str) -> Result<bool> {
    app.db.read(&monitor(), |tx| {
        for table in reader::tables(id) {
            let last = last(tx, table.dataset, Place::Published)?;
            if last.is_none_or(|last| last.observed_at + DAILY < tx.now()) {
                return Ok(true);
            }
        }
        Ok(false)
    })
}

/// Digest and size a stored file had when it was first seen.
struct Known {
    manifest_sha256: String,
    sha256: String,
    bytes: u64,
    checked_at: At,
}

impl Known {
    fn find(tx: &Tx, dataset: &str) -> Result<Option<Self>> {
        tx.one(
            "SELECT manifest_sha256, sha256, bytes, checked_at FROM source_file WHERE dataset = ?",
            [dataset],
            |row| {
                Ok(Self {
                    manifest_sha256: row.get(0)?,
                    sha256: row.get(1)?,
                    bytes: row.get::<_, i64>(2)?.max(0) as u64,
                    checked_at: row.get(3)?,
                })
            },
        )
    }

    /// Whether it describes this same publication. A file that is gone is still the same one.
    fn covers(&self, edition: &Edition) -> bool {
        edition.table.as_ref().is_none_or(|table| digest(table) == self.manifest_sha256)
    }
}

/// Reads the file of a layer whole, once a day, and closes the layer when it changed. Only the
/// edition in use counts, because replacing a damaged one is how a layer opens again.
fn check_layer(app: &App, lake: &Lake, id: &str, name: &str) -> Result<()> {
    let Some(edition) = layer::in_use(lake, name)? else { return Ok(()) };
    let known = app.db.read(&monitor(), |tx| Known::find(tx, &edition.dataset))?;
    let known = known.filter(|known| known.covers(&edition));
    let recent = |known: &Known| At::now() < known.checked_at + DAILY;
    if edition.table.is_some() && known.as_ref().is_some_and(recent) {
        return Ok(());
    }
    // A file that is gone counts as an empty one.
    let (sha256, bytes) =
        lake.served(&edition.dataset)?.unwrap_or_else(|| (traza_kit::sha256(""), 0));
    // Seen before the transaction starts, because nobody can report what has not happened yet.
    let broken = known.filter(|known| known.sha256 != sha256);
    let broken = broken.map(|known| damage(id, &edition, &known, &sha256));
    app.db.write(&monitor(), |tx| {
        if let Some(broken) = &broken {
            return incident::record(tx, broken).map(drop);
        }
        // Never seen whole, so there is nothing to compare it with.
        let Some(table) = &edition.table else { return Ok(()) };
        tx.run(
            "INSERT INTO source_file VALUES (?1, ?2, ?3, ?4, ?5, ?5)
             ON CONFLICT (dataset) DO UPDATE SET manifest_sha256 = ?2, sha256 = ?3, bytes = ?4,
                 seen_at = CASE manifest_sha256 WHEN ?2 THEN seen_at ELSE ?5 END, checked_at = ?5",
            (&edition.dataset, digest(table), &sha256, bytes as i64, tx.now()),
        )?;
        Ok(())
    })
}

/// The report of a stored file that is not the one that was published.
fn damage(id: &str, edition: &Edition, known: &Known, found: &str) -> Failure {
    let Edition { revision, manifest_sha256, dataset, .. } = edition;
    let specification = contract::find(id)
        .and_then(|contract| contract.original["spec_sha256"].as_str())
        .map_or_else(|| digest(&id), str::to_owned);
    Failure {
        capability_id: id.into(),
        source_id: format!("{id}:{revision}"),
        producer_version: LAYERS.into(),
        expected_schema_sha256: specification.clone(),
        revision_id: Some(revision.clone()),
        manifest_sha256: Some(manifest_sha256.clone()),
        category: "retained_artifact_integrity".into(),
        code: "GEO_ARTIFACT_DIGEST_MISMATCH".into(),
        observation_id: format!("file:{dataset}:{found}"),
        observed_schema_sha256: None,
        response_sha256: None,
        observed_at: At::now(),
        evidence: Some(json!({
            "layer_id": catalog::layer_of(id),
            "revision_id": revision,
            "spec_sha256": specification,
            "manifest_sha256": manifest_sha256,
            "artifact": FEATURES,
            "expected_sha256": known.sha256,
            "observed_sha256": found,
            "bytes": known.bytes,
        })),
    }
}

/// Checks again everything that closed a source. It fails with what is still wrong.
pub async fn prove(app: &App, id: &str, open: &[Active]) -> Result<Proof> {
    let lake = app.get::<Lake>();
    let started_at = At::now();
    let mut sources: BTreeMap<&str, SourceProof> = BTreeMap::new();
    for item in open {
        let failure = &item.incident.first_observation;
        let source = failure.source_id.as_str();
        if sources.get(source).is_some_and(|proof| proof.repairs(failure)) {
            continue;
        }
        let found = over(app, lake, id, failure).await?;
        // One source can have a damaged file and also a new format.
        let proof = match sources.remove(source) {
            Some(proof) => proof.and(found),
            None => found,
        };
        sources.insert(source, proof);
    }
    Ok(Proof {
        incident_ids: open.iter().map(|item| item.incident.incident_id.clone()).collect(),
        snapshot_sha256: incident::snapshot(open),
        started_at,
        completed_at: At::now(),
        sources: sources.into_values().collect(),
        geo_current: None,
    })
}

/// Checks that one failure is over.
async fn over(app: &App, lake: &Lake, id: &str, failure: &Failure) -> Result<SourceProof> {
    if !failure.is_damage() {
        return matches(app, lake, id, failure).await;
    }
    if !replaced(app, lake, id)? {
        return whole(app, lake, id, failure);
    }
    let now = matches(app, lake, id, failure).await?;
    let verified = json!({"revision_id": now.response_sha256, "files": []});
    Ok(SourceProof { revision_id: None, manifest_sha256: None, verified: Some(verified), ..now })
}

fn proof(failure: &Failure) -> SourceProof {
    SourceProof {
        capability_id: failure.capability_id.clone(),
        source_id: failure.source_id.clone(),
        producer_version: failure.producer_version.clone(),
        expected_schema_sha256: failure.expected_schema_sha256.clone(),
        revision_id: failure.revision_id.clone(),
        manifest_sha256: failure.manifest_sha256.clone(),
        response_sha256: None,
        observed_at: At::now(),
        verified: None,
    }
}

/// Whether the damaged file belongs to a version that nobody reads here any more. What counts then
/// is the table that readers use instead.
fn replaced(app: &App, lake: &Lake, id: &str) -> Result<bool> {
    let nobody = |tx: &Tx| Ok(adoption::in_use(tx, lake)?.is_none());
    Ok(id == DIRECTORY && app.db.read(&monitor(), nobody)?)
}

/// Whether a table has the columns its reader needs again, where readers look for them.
async fn matches(app: &App, lake: &Lake, id: &str, failure: &Failure) -> Result<SourceProof> {
    let table = reader::tables(id)
        .iter()
        .find(|table| failure.source_id == table.dataset || failure.source_id == table.identity())
        .filter(|table| table.schema_sha256() == failure.expected_schema_sha256)
        .ok_or_else(incident::no_evidence)?;
    let seen = match stored(lake, table)? {
        Some(seen) => seen,
        None => {
            let seen = published(lake, table).await?;
            // The pages tell what the source said last, whether or not it opens.
            app.db.write(&monitor(), |tx| remember(tx, &seen))?;
            seen
        }
    };
    if let Some(change) = table.compare(&seen.columns).breaking.first() {
        return Err(Error::unavailable(
            "CAPABILITY_SCHEMA_PROBE_FAILED",
            format!(
                "{} sigue sin la columna {} como Traza la necesita.",
                table.role, change.column
            ),
        ));
    }
    Ok(SourceProof {
        response_sha256: Some(seen.sha256),
        observed_at: seen.observed_at,
        ..proof(failure)
    })
}

/// Whether the file that readers use now is whole.
fn whole(app: &App, lake: &Lake, id: &str, failure: &Failure) -> Result<SourceProof> {
    let still = || {
        Error::unavailable(
            "CAPABILITY_SCHEMA_PROBE_FAILED",
            "El archivo guardado sigue dañado. Descárgalo de nuevo antes de volver a abrir.",
        )
    };
    let artifact = failure.evidence.as_ref().map(|damage| &damage["artifact"]);
    let (dataset, revision, manifest_sha256, expected, stored_at) = match catalog::layer_of(id) {
        Some(name) => {
            let edition = layer::in_use(lake, name)?.ok_or_else(still)?;
            let table = edition.table.as_ref().ok_or_else(still)?;
            let stored_at = table.finished_at.unwrap_or(table.started_at);
            let known = app.db.read(&monitor(), |tx| Known::find(tx, &edition.dataset))?;
            let expected = known.filter(|known| known.covers(&edition)).map(|known| known.sha256);
            (edition.dataset, edition.revision, edition.manifest_sha256, expected, Some(stored_at))
        }
        None => {
            let current = app.db.read(&monitor(), |tx| adoption::in_use(tx, lake))?;
            let current = current.ok_or_else(still)?;
            let expected = Some(current.artifact_sha256);
            let generation = current.generation_id;
            (COMPANIES.dataset.into(), generation, current.manifest_sha256, expected, None)
        }
    };
    let (sha256, bytes) = lake.served(&dataset)?.ok_or_else(still)?;
    if expected.is_some_and(|expected| expected != sha256) {
        return Err(still());
    }
    Ok(SourceProof {
        manifest_sha256: Some(manifest_sha256),
        verified: Some(json!({
            "revision_id": revision,
            "stored_at": stored_at,
            "files": [{ "artifact": artifact, "sha256": sha256, "bytes": bytes }],
        })),
        ..proof(failure)
    })
}

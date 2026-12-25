//! Versions of the directory of companies.
//!
//! Until somebody accepts one, readers use the newest download. From then on each new download
//! waits, and readers stay on the accepted version until a person compares the two and decides.

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Key, Tx, sealed};
use traza_kit::{At, Error, Result, digest};
use traza_net::{
    Lake, Select,
    lake::{LocalTable, Term, Version},
};

use crate::{
    adoption::{self, Head},
    contract,
    reader::COMPANIES,
    record::Sealed,
};

pub(crate) const PROJECTION: &str = COMPANIES.version;
pub(crate) const DATASET: &str = COMPANIES.dataset;
/// Largest version that people can review.
pub(crate) const ROWS: u64 = 250_000;
pub(crate) const BYTES: u64 = 100_000_000;
/// How many versions stay on disk, and how much they may take together.
const KEPT: usize = 100;
const KEPT_BYTES: u64 = 1_000_000_000;

/// The rules a version was checked against. A version checked against others cannot be used.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Rules {
    pub projection: String,
    pub source_id: String,
    pub reader_sha256: String,
    pub adapter_sha256: String,
    pub meaning_contract_sha256: String,
    pub rights_sha256: String,
}

impl Rules {
    pub(crate) fn current() -> Result<Self> {
        let meaning = contract::find(PROJECTION).ok_or_else(rules_changed)?;
        Ok(Self {
            projection: PROJECTION.into(),
            source_id: COMPANIES.identity(),
            reader_sha256: digest(&"traza-lake-table/1"),
            adapter_sha256: digest(&json!({
                "version": PROJECTION,
                "columns": COMPANIES.schema_sha256(),
                "needs": COMPANIES.needs,
            })),
            meaning_contract_sha256: meaning.contract_sha256.clone(),
            rights_sha256: digest(&json!({
                "source_id": COMPANIES.identity(),
                "license_id": "CC_40_BY_SA",
            })),
        })
    }
}

/// One exact copy of the directory that was checked and can be accepted.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Generation {
    pub schema_version: String,
    pub generation_id: String,
    pub contract: Rules,
    pub artifact_sha256: String,
    pub artifact_bytes: u64,
    pub manifest_sha256: String,
    /// Digest of what the source published, whenever it was downloaded.
    pub source_revision: String,
    pub observed_at: At,
    /// Different companies in it.
    pub candidate_count: u64,
    pub retained_observations: u64,
    pub staged_at: At,
    pub staged_by: String,
    pub sha256: String,
}

impl Generation {
    /// Names the content, whoever stored it and whenever they did.
    fn identity(&self) -> String {
        let mut value = json!(self);
        if let Some(fields) = value.as_object_mut() {
            for field in ["sha256", "generation_id", "staged_at", "staged_by"] {
                fields.remove(field);
            }
        }
        format!("generation-{}", digest(&value))
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Listing {
    pub head: Head,
    pub items: Vec<Generation>,
    pub next_before: Option<String>,
}

pub(crate) fn damaged() -> Error {
    Error::integrity(
        "SOURCE_GENERATION_INVALID",
        "El registro de una versión cambió después de guardarse.",
    )
}

fn rules_changed() -> Error {
    Error::conflict(
        "SOURCE_GENERATION_CONTRACT_CHANGED",
        "Traza ahora lee esta tabla de otra forma. Revisa la descarga más reciente.",
    )
}

/// Every version that was stored to be reviewed, newest first.
pub fn list(tx: &Tx, before: Option<&str>, limit: usize) -> Result<Listing> {
    tx.require("source:operate")?;
    let after = before.map(|id| find(tx, id)).transpose()?;
    let (at, id) = after.map(|item| (item.staged_at, item.generation_id)).unzip();
    let rows = tx.all(
        &format!(
            "{ROW} WHERE g.projection = ?1
               AND (?2 IS NULL OR (g.staged_at, g.generation_id) < (?2, ?3))
             ORDER BY g.staged_at DESC, g.generation_id DESC LIMIT ?4"
        ),
        (PROJECTION, at, id, limit as i64 + 1),
        Sealed::from_row,
    )?;
    let mut items = rows.iter().map(open).collect::<Result<Vec<_>>>()?;
    let more = items.len() > limit;
    items.truncate(limit);
    let next_before = items.last().filter(|_| more).map(|last| last.generation_id.clone());
    Ok(Listing { head: adoption::head(tx)?, items, next_before })
}

const ROW: &str = "SELECT g.payload_json, g.sha256, json_object(
        'generation_id', g.generation_id, 'artifact_sha256', g.artifact_sha256,
        'artifact_bytes', g.artifact_bytes)
    FROM source_generation g";

fn open(row: &Sealed) -> Result<Generation> {
    row.open::<Generation>()
        .filter(|item| item.identity() == item.generation_id)
        .ok_or_else(damaged)
}

pub fn find(tx: &Tx, id: &str) -> Result<Generation> {
    tx.require("source:operate")?;
    stored(tx, id)?
        .ok_or_else(|| Error::missing("SOURCE_GENERATION_NOT_FOUND", "Esa versión no existe."))
}

pub(crate) fn stored(tx: &Tx, id: &str) -> Result<Option<Generation>> {
    let row = tx.one(&format!("{ROW} WHERE g.generation_id = ?"), [id], Sealed::from_row)?;
    row.as_ref().map(open).transpose()
}

/// Stores the newest download as a version that can be reviewed. Nothing changes for readers.
pub fn stage(tx: &Tx, lake: &Lake, key: &Key) -> Result<Generation> {
    tx.require("source:operate")?;
    let request = digest(&json!({"projection": PROJECTION, "action": "stage_retained"}));
    if let Some(done) = staged(tx, key, &request)? {
        return Ok(done);
    }
    let copy = newest(lake)?.ok_or_else(|| {
        Error::unavailable(
            "SOURCE_GENERATIONS_UNAVAILABLE",
            "Esta instalación no tiene descargado el directorio de empresas.",
        )
    })?;
    let generation = register(tx, describe(tx, lake, &copy)?)?;
    let receipt = Staged {
        schema_version: "source-stage/1",
        tenant_id: tx.tenant()?.into(),
        operation_key_sha256: digest(&key.as_str()),
        actor_id: tx.principal_id()?.into(),
        projection: PROJECTION.into(),
        request_sha256: request,
        generation_id: generation.generation_id.clone(),
        generation_sha256: generation.sha256.clone(),
        recorded_at: tx.now().stamp(),
    };
    tx.run(
        "INSERT INTO source_generation_stage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &receipt.tenant_id,
            &receipt.operation_key_sha256,
            &receipt.actor_id,
            &receipt.projection,
            &receipt.request_sha256,
            &receipt.generation_id,
            &receipt.generation_sha256,
            &receipt.recorded_at,
            digest(&receipt),
        ),
    )?;
    make_room(tx, lake)?;
    Ok(generation)
}

/// Ties a key to the version it stored, whatever is downloaded later.
#[derive(Serialize)]
struct Staged {
    schema_version: &'static str,
    tenant_id: String,
    operation_key_sha256: String,
    actor_id: String,
    projection: String,
    request_sha256: String,
    generation_id: String,
    generation_sha256: String,
    recorded_at: String,
}

fn staged(tx: &Tx, key: &Key, request: &str) -> Result<Option<Generation>> {
    let row = tx.one(
        "SELECT * FROM source_generation_stage WHERE tenant_id = ? AND operation_key_sha256 = ?",
        (tx.tenant()?, digest(&key.as_str())),
        |row| {
            let receipt = Staged {
                schema_version: "source-stage/1",
                tenant_id: row.get(0)?,
                operation_key_sha256: row.get(1)?,
                actor_id: row.get(2)?,
                projection: row.get(3)?,
                request_sha256: row.get(4)?,
                generation_id: row.get(5)?,
                generation_sha256: row.get(6)?,
                recorded_at: row.get(7)?,
            };
            Ok((receipt, row.get::<_, String>(8)?))
        },
    )?;
    let Some((receipt, sha256)) = row else { return Ok(None) };
    let generation = stored(tx, &receipt.generation_id)?
        .filter(|item| item.sha256 == receipt.generation_sha256)
        .filter(|_| digest(&receipt) == sha256 && receipt.request_sha256 == request);
    if generation.is_none() {
        return Err(Error::integrity(
            "SOURCE_STAGE_INVALID",
            "El registro de esta copia cambió después de guardarse.",
        ));
    }
    if receipt.actor_id != tx.principal_id()? {
        return Err(Error::conflict(
            "SOURCE_STAGE_OPERATION_MISMATCH",
            "Esa clave ya la usó otra persona.",
        ));
    }
    Ok(generation)
}

/// The newest download. Before anybody accepts a version that is the one in use.
pub(crate) fn newest(lake: &Lake) -> Result<Option<Version>> {
    if lake.accepted(DATASET)?.is_some() {
        return Ok(lake.versions(DATASET)?.into_iter().next());
    }
    lake.keep(DATASET)
}

/// Checks a copy and says what it holds.
fn describe(tx: &Tx, lake: &Lake, copy: &Version) -> Result<Generation> {
    let table = lake.version(DATASET, &copy.sha256)?;
    let gone = COMPANIES.compare(&table.manifest.columns).breaking;
    if let Some(change) = gone.first() {
        return Err(Error::conflict(
            "SOURCE_GENERATION_SCHEMA_CHANGED",
            format!("A esta descarga le falta la columna {} o cambió su tipo.", change.column),
        ));
    }
    if copy.bytes > BYTES || !(1..=ROWS).contains(&table.manifest.rows) {
        return Err(Error::invalid(
            "SOURCE_GENERATION_STORAGE_BOUND",
            "La descarga está vacía o es demasiado grande para revisarla.",
        ));
    }
    let mut generation = Generation {
        schema_version: "source-generation/1".into(),
        generation_id: String::new(),
        contract: Rules::current()?,
        artifact_sha256: copy.sha256.clone(),
        artifact_bytes: copy.bytes,
        manifest_sha256: digest(&copy.manifest),
        source_revision: copy.manifest.sha256.clone(),
        observed_at: copy.downloaded_at(),
        candidate_count: companies(&table)?,
        retained_observations: table.manifest.rows,
        staged_at: tx.now(),
        staged_by: tx.principal_id()?.into(),
        sha256: String::new(),
    };
    generation.generation_id = generation.identity();
    Ok(generation)
}

fn companies(table: &LocalTable) -> Result<u64> {
    let counted = Select::from(DATASET).field(Term::CountDistinct("nit".into()), "n").limit(1);
    let count = table.select(&counted)?.first().and_then(|row| row.integer("n"));
    Ok(count.unwrap_or_default().max(0) as u64)
}

/// Saves a version once. Storing the same content again keeps who stored it first.
fn register(tx: &Tx, mut generation: Generation) -> Result<Generation> {
    if let Some(known) = stored(tx, &generation.generation_id)? {
        return Ok(known);
    }
    let (payload, sha256) = sealed(&generation, "sha256")?;
    generation.sha256 = sha256;
    tx.run(
        "INSERT INTO source_generation VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            &generation.generation_id,
            PROJECTION,
            &generation.sha256,
            &generation.artifact_sha256,
            generation.artifact_bytes as i64,
            generation.staged_at,
            payload,
        ),
    )?;
    Ok(generation)
}

/// Drops the oldest files, never the ones in use or the one to go back to.
fn make_room(tx: &Tx, lake: &Lake) -> Result<()> {
    let head = adoption::head(tx)?;
    let mut protected = Vec::new();
    for id in [head.current_generation_id, head.previous_generation_id].into_iter().flatten() {
        protected.extend(stored(tx, &id)?.map(|item| item.artifact_sha256));
    }
    let (mut count, mut bytes) = (0, 0);
    for version in lake.versions(DATASET)? {
        count += 1;
        bytes += version.bytes;
        let excess = count > KEPT || bytes > KEPT_BYTES;
        if excess && count > 1 && !protected.contains(&version.sha256) {
            lake.drop_version(DATASET, &version.sha256)?;
        }
    }
    Ok(())
}

/// Opens the file of a version, as long as it is whole and still follows the rules of today.
pub(crate) fn table(lake: &Lake, generation: &Generation) -> Result<LocalTable> {
    if generation.contract != Rules::current()? {
        return Err(rules_changed());
    }
    lake.version(DATASET, &generation.artifact_sha256).map_err(|error| {
        tracing::warn!(%error, generation = generation.generation_id, "version cannot be opened");
        Error::integrity(
            "SOURCE_GENERATION_FILE_INVALID",
            "El archivo de esta versión ya no está guardado o está dañado.",
        )
    })
}

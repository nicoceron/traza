//! Which version of the directory everybody reads, who decided it and why.
//!
//! Each decision follows the one before it, so the whole story of the version in use can be
//! checked again.

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{At, Digest, Error, Page, Result, Str, choice, digest, unchecked};
use traza_net::{Lake, lake::Version};
use traza_web::App;

use crate::{
    capability::{self, DIRECTORY, State},
    check,
    incident::{self, Failure},
    meaning,
    reader::COMPANIES,
    record::{self, Sealed},
    version::{self, DATASET, Generation, PROJECTION, Rules},
};

/// Which version is in use. Version 0 means that nobody has accepted one.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Head {
    pub projection: String,
    pub version: i64,
    pub current_generation_id: Option<String>,
    pub previous_generation_id: Option<String>,
    pub receipt_sha256: Option<String>,
}

choice! {
    pub enum Action {
        Promote = "promote" => "Usar esta versión",
        Rollback = "rollback" => "Volver a la versión anterior",
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Promote {
    pub generation_id: Str<75, 75>,
    pub generation_sha256: Digest,
    pub expected_version: i64,
    pub expected_current_generation_id: Option<Str<75, 75>>,
    pub action: Action,
    /// What the person was looking at when they decided.
    pub preview_sha256: Digest,
    pub reason: Str<10, 2000>,
}
unchecked!(Promote);

#[derive(Debug, Clone, Serialize)]
pub struct Preview {
    pub schema_version: &'static str,
    pub generation: Generation,
    pub head: Head,
    pub action: Action,
    pub authority_sha256: String,
    pub sha256: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Receipt {
    pub schema_version: String,
    pub projection: String,
    pub generation_id: String,
    pub generation_sha256: String,
    pub action: Action,
    pub version: i64,
    pub previous_generation_id: Option<String>,
    pub prior_previous_generation_id: Option<String>,
    pub prior_receipt_sha256: Option<String>,
    pub actor_id: String,
    pub tenant_id: String,
    pub operation_key_sha256: String,
    pub request_sha256: String,
    pub authority_sha256: String,
    pub promoted_at: At,
    pub reason: String,
    pub sha256: String,
}

fn broken() -> Error {
    Error::integrity(
        "SOURCE_PROMOTION_INVALID",
        "El registro de una versión aceptada cambió después de guardarse.",
    )
}

fn moved() -> Error {
    Error::conflict(
        "SOURCE_GENERATION_VERSION_CONFLICT",
        "Alguien cambió la versión en uso. Ábrela de nuevo antes de decidir.",
    )
}

const RECEIPT: &str = "SELECT p.payload_json, p.sha256, json_object(
        'projection', p.projection, 'version', p.version, 'tenant_id', p.tenant_id,
        'actor_id', p.actor_id, 'operation_key_sha256', p.operation_key_sha256,
        'request_sha256', p.request_sha256, 'generation_id', p.generation_id,
        'prior_receipt_sha256', b.sha256, 'previous_generation_id', b.generation_id,
        'prior_previous_generation_id', json_extract(b.payload_json, '$.previous_generation_id'))
    FROM source_generation_promotion p LEFT JOIN source_generation_promotion b
        ON b.projection = p.projection AND b.version = p.version - 1";

/// The version in use, as long as every record about it still agrees.
pub(crate) fn head(tx: &Tx) -> Result<Head> {
    let row = tx.one(
        "SELECT version, current_generation_id, previous_generation_id, receipt_sha256
         FROM source_generation_head WHERE projection = ?",
        [PROJECTION],
        |row| {
            Ok(Head {
                projection: PROJECTION.into(),
                version: row.get(0)?,
                current_generation_id: row.get(1)?,
                previous_generation_id: row.get(2)?,
                receipt_sha256: row.get(3)?,
            })
        },
    )?;
    let Some(head) = row else {
        return Ok(Head {
            projection: PROJECTION.into(),
            version: 0,
            current_generation_id: None,
            previous_generation_id: None,
            receipt_sha256: None,
        });
    };
    let receipt: Receipt = tx
        .one(
            &format!("{RECEIPT} WHERE p.projection = ? AND p.version = ?"),
            (PROJECTION, head.version),
            Sealed::from_row,
        )?
        .and_then(|row| row.open())
        .ok_or_else(broken)?;
    let agrees = head.current_generation_id.as_ref() == Some(&receipt.generation_id)
        && head.previous_generation_id == receipt.previous_generation_id
        && head.receipt_sha256.as_ref() == Some(&receipt.sha256);
    if agrees {
        return Ok(head);
    }
    Err(Error::integrity(
        "SOURCE_GENERATION_HEAD_INVALID",
        "El registro de la versión en uso no coincide con la última que se aceptó.",
    ))
}

/// The last version that somebody accepted.
fn current(tx: &Tx) -> Result<Option<Generation>> {
    match head(tx)?.current_generation_id {
        Some(id) => version::stored(tx, &id)?.map(Some).ok_or_else(version::damaged),
        None => Ok(None),
    }
}

/// The accepted version that readers are on. There is none in an installation that does not have
/// its file, because it left with the other samples or because the workspace came from a backup.
pub(crate) fn in_use(tx: &Tx, lake: &Lake) -> Result<Option<Generation>> {
    if lake.accepted(DATASET)?.is_some() { current(tx) } else { Ok(None) }
}

/// Whether the file of the accepted version is damaged. The directory stays closed until
/// somebody accepts another one.
pub(crate) fn stuck(tx: &Tx, lake: &Lake) -> Result<bool> {
    let damaged = incident::damaged_versions(tx, DIRECTORY)?;
    Ok(in_use(tx, lake)?.is_some_and(|using| damaged.contains(&using.generation_id)))
}

/// The newest download, while readers are on an older one and nobody has decided about it.
pub fn waiting(tx: &Tx, lake: &Lake) -> Result<Option<Version>> {
    let Some(current) = in_use(tx, lake)? else { return Ok(None) };
    let newest = version::newest(lake)?.filter(|newest| {
        newest.sha256 != current.artifact_sha256 && newest.downloaded_at() > current.observed_at
    });
    let Some(newest) = newest else { return Ok(None) };
    // Whoever went back from a version already said that it should not be used.
    let known = tx.exists(
        "SELECT 1 FROM source_generation_promotion p
         JOIN source_generation g ON g.generation_id = p.generation_id
         WHERE g.projection = ? AND g.artifact_sha256 = ?",
        (PROJECTION, &newest.sha256),
    )?;
    Ok((!known).then_some(newest))
}

/// Decisions about which version to use, newest first.
pub fn decisions(tx: &Tx, before: Option<i64>, limit: usize) -> Result<Page<Receipt>> {
    tx.require("source:operate")?;
    let rows = tx.all(
        &format!(
            "{RECEIPT} WHERE p.projection = ?1 AND (?2 IS NULL OR p.version < ?2)
             ORDER BY p.version DESC LIMIT ?3"
        ),
        (PROJECTION, before, limit as i64 + 1),
        Sealed::from_row,
    )?;
    let items: Vec<Receipt> =
        rows.iter().map(|row| row.open().ok_or_else(broken)).collect::<Result<_>>()?;
    Ok(record::page(items, limit, |last| last.version.to_string()))
}

/// What makes a decision valid: the source is open and somebody approved its exact meaning.
fn authority(tx: &Tx) -> Result<String> {
    let serving = capability::serving(tx, DIRECTORY)?;
    // Another version is the way out when the file in use is damaged.
    let damage = |open: &[incident::Active]| {
        !open.is_empty() && open.iter().all(|item| item.latest_observation.evidence.is_some())
    };
    let repairing =
        serving.state == State::Quarantined && damage(&incident::active(tx, DIRECTORY)?);
    if serving.state != State::Active && !repairing {
        return Err(Error::conflict(
            "SOURCE_GENERATION_BLOCKED",
            "El directorio de empresas está cerrado. Ábrelo antes de cambiar de versión.",
        ));
    }
    let meaning = Rules::current()?.meaning_contract_sha256;
    let review = meaning::latest(tx, PROJECTION, None)?.filter(|review| {
        review.decision == meaning::Verdict::Approve && review.contract_sha256 == meaning
    });
    let Some(review) = review else {
        return Err(Error::conflict(
            "SOURCE_GENERATION_MEANING_REQUIRED",
            "Primero alguien tiene que aprobar qué significan los datos de este directorio.",
        ));
    };
    Ok(digest(&json!({
        "tenant_id": tx.tenant()?,
        "principal_id": tx.principal_id()?,
        "serving": serving,
        "meaning_decision_sha256": review.sha256,
    })))
}

fn face(tx: &Tx, generation: Generation, head: Head, action: Action) -> Result<Preview> {
    let mut preview = Preview {
        schema_version: "source-promotion-preview/1",
        generation,
        head,
        action,
        authority_sha256: authority(tx)?,
        sha256: String::new(),
    };
    preview.sha256 = sealed(&preview, "sha256")?.1;
    Ok(preview)
}

/// What a person must look at before changing the version in use.
pub fn preview(tx: &Tx, lake: &Lake, id: &str, action: Action) -> Result<Preview> {
    let generation = version::find(tx, id)?;
    version::table(lake, &generation)?;
    let head = head(tx)?;
    let current = head.current_generation_id.as_deref() == Some(id);
    let previous = head.previous_generation_id.as_deref() == Some(id);
    if current || (action == Action::Rollback && !previous) {
        return Err(moved());
    }
    face(tx, generation, head, action)
}

impl Promote {
    pub fn request(&self) -> String {
        digest(&json!({"projection": PROJECTION, "command": self}))
    }
}

/// Makes a version the one that everybody reads, from the next read on.
pub fn promote(tx: &Tx, lake: &Lake, body: &Promote, key: &Key) -> Result<Receipt> {
    tx.require("source:operate")?;
    let request = body.request();
    if let Some(done) = replay(tx, key.as_str(), &request)? {
        return Ok(done);
    }
    let generation = version::find(tx, &body.generation_id)?;
    if generation.sha256 != *body.generation_sha256 {
        return Err(Error::conflict(
            "SOURCE_GENERATION_CONFLICT",
            "Esa versión ya no es la misma.",
        ));
    }
    let head = head(tx)?;
    let expected = body.expected_current_generation_id.as_deref();
    if (head.version, head.current_generation_id.as_deref()) != (body.expected_version, expected) {
        return Err(moved());
    }
    if head.current_generation_id.as_ref() == Some(&generation.generation_id) {
        return Err(Error::conflict(
            "SOURCE_GENERATION_ALREADY_CURRENT",
            "Esa versión ya es la que está en uso.",
        ));
    }
    if body.action == Action::Rollback
        && head.previous_generation_id.as_ref() != Some(&generation.generation_id)
    {
        return Err(Error::conflict(
            "SOURCE_GENERATION_ROLLBACK_CONFLICT",
            "Solo se puede volver a la versión que se usaba justo antes.",
        ));
    }
    version::table(lake, &generation)?;
    let preview = face(tx, generation, head, body.action)?;
    if preview.sha256 != *body.preview_sha256 {
        return Err(Error::conflict(
            "SOURCE_GENERATION_PREVIEW_CHANGED",
            "Algo cambió desde que abriste la comparación. Revísala de nuevo antes de decidir.",
        ));
    }
    let receipt = accept(tx, body, &preview, request, key)?;
    project(tx, &receipt)?;
    // Last, because nothing after it can fail and undo the decision but not the file.
    lake.serve(DATASET, &preview.generation.artifact_sha256)?;
    Ok(receipt)
}

fn accept(
    tx: &Tx,
    body: &Promote,
    preview: &Preview,
    request_sha256: String,
    key: &Key,
) -> Result<Receipt> {
    let (generation, head) = (&preview.generation, &preview.head);
    let mut receipt = Receipt {
        schema_version: "source-promotion/1".into(),
        projection: PROJECTION.into(),
        generation_id: generation.generation_id.clone(),
        generation_sha256: generation.sha256.clone(),
        action: body.action,
        version: head.version + 1,
        previous_generation_id: head.current_generation_id.clone(),
        prior_previous_generation_id: head.previous_generation_id.clone(),
        prior_receipt_sha256: head.receipt_sha256.clone(),
        actor_id: tx.principal_id()?.into(),
        tenant_id: tx.tenant()?.into(),
        operation_key_sha256: digest(&key.as_str()),
        request_sha256,
        authority_sha256: preview.authority_sha256.clone(),
        promoted_at: tx.now(),
        reason: body.reason.to_string(),
        sha256: String::new(),
    };
    let (payload, sha256) = sealed(&receipt, "sha256")?;
    receipt.sha256 = sha256;
    tx.run(
        "INSERT INTO source_generation_promotion VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            PROJECTION,
            receipt.version,
            &receipt.tenant_id,
            &receipt.actor_id,
            &receipt.operation_key_sha256,
            &receipt.request_sha256,
            &receipt.generation_id,
            &receipt.sha256,
            payload,
        ),
    )?;
    tx.run(
        "INSERT INTO source_generation_head VALUES (?1, ?2, ?3, ?4, ?5)
         ON CONFLICT (projection) DO UPDATE SET version = ?2, current_generation_id = ?3,
             previous_generation_id = ?4, receipt_sha256 = ?5",
        (
            PROJECTION,
            receipt.version,
            &receipt.generation_id,
            &receipt.previous_generation_id,
            &receipt.sha256,
        ),
    )?;
    Ok(receipt)
}

fn replay(tx: &Tx, key: &str, request: &str) -> Result<Option<Receipt>> {
    let row = tx.one(
        &format!("{RECEIPT} WHERE p.tenant_id = ? AND p.operation_key_sha256 = ?"),
        (tx.tenant()?, digest(&key)),
        Sealed::from_row,
    )?;
    let Some(receipt) = row.map(|row| row.open::<Receipt>().ok_or_else(broken)).transpose()? else {
        return Ok(None);
    };
    if receipt.actor_id == tx.principal_id()? && receipt.request_sha256 == request {
        return Ok(Some(receipt));
    }
    Err(Error::conflict(
        "SOURCE_PROMOTION_OPERATION_MISMATCH",
        "Esa clave ya se usó para otra decisión.",
    ))
}

/// The decision a command with this key already produced.
pub fn operation(tx: &Tx, key: &str, request: &str) -> Result<Receipt> {
    tx.require("source:operate")?;
    replay(tx, key, request)?.ok_or_else(|| {
        Error::missing("SOURCE_PROMOTION_NOT_FOUND", "Esa decisión no se llegó a guardar.")
    })
}

/// Makes sure that the history of the workspace tells about a decision.
pub fn reconcile(tx: &Tx, key: &str, request: &str) -> Result<Receipt> {
    let receipt = operation(tx, key, request)?;
    project(tx, &receipt)?;
    Ok(receipt)
}

fn project(tx: &Tx, receipt: &Receipt) -> Result<()> {
    let told = tx.exists(
        "SELECT 1 FROM source_generation_audit WHERE catalog_receipt_sha256 = ?",
        [&receipt.sha256],
    )?;
    if told {
        return Ok(());
    }
    let event = tx.audit(
        Event::new("source_generation_promoted", "source:operate", "source_capability", DIRECTORY)
            .reason("catalog_authoritative_promotion")
            .meta("catalog_receipt_sha256", &receipt.sha256)
            .meta("generation_id", &receipt.generation_id)
            .meta("version", receipt.version)
            .meta("action", receipt.action)
            .meta("authority_sha256", &receipt.authority_sha256),
    )?;
    tx.run(
        "INSERT INTO source_generation_audit VALUES (?, ?, ?, ?, ?)",
        (
            &receipt.sha256,
            &receipt.tenant_id,
            &receipt.actor_id,
            event,
            traza_kit::canonical(receipt),
        ),
    )?;
    Ok(())
}

/// Keeps readers on the accepted version. When its file is damaged, the directory closes instead
/// of answering with something nobody accepted.
pub(crate) fn settle(app: &App, lake: &Lake) -> Result<()> {
    let monitor = check::monitor();
    let Some(current) = app.db.read(&monitor, current)? else {
        // The records say that nobody chose a version, as after going back to an old backup.
        return if lake.accepted(DATASET)?.is_some() { lake.release(DATASET) } else { Ok(()) };
    };
    let expected = &current.artifact_sha256;
    let served = lake.served(DATASET)?;
    let right = |served: &(String, u64)| served.0 == *expected;
    if served.as_ref().is_some_and(right) && lake.accepted(DATASET)?.as_ref() == Some(expected) {
        return Ok(());
    }
    let Err(error) = lake.serve(DATASET, expected) else {
        tracing::warn!(version = current.generation_id, "readers are back on the accepted version");
        return Ok(());
    };
    // Without its mark there is nothing to protect. This installation never had the file, or it
    // left with the other samples, and then its mark went first.
    if lake.accepted(DATASET)?.is_none() {
        return Ok(());
    }
    tracing::error!(%error, version = current.generation_id, "the accepted version is damaged");
    let found = served.map(|(sha256, _)| sha256);
    let failure = Failure {
        capability_id: DIRECTORY.into(),
        source_id: COMPANIES.identity(),
        producer_version: PROJECTION.into(),
        expected_schema_sha256: COMPANIES.schema_sha256(),
        revision_id: Some(current.generation_id.clone()),
        manifest_sha256: Some(current.manifest_sha256.clone()),
        category: "retained_artifact_integrity".into(),
        code: "SOURCE_GENERATION_FILE_INVALID".into(),
        observation_id: format!("version:{}:{}", current.generation_id, At::now().stamp()),
        observed_schema_sha256: None,
        response_sha256: None,
        observed_at: At::now(),
        evidence: Some(json!({
            "artifact": format!("{DATASET}.sqlite"),
            "expected_sha256": expected,
            "observed_sha256": found,
            "bytes": current.artifact_bytes,
        })),
    };
    app.db.write(&monitor, |tx| incident::record(tx, &failure)).map(drop)
}

//! What happens to a file after it arrives: checking it, reading its words and, when someone
//! removes it, erasing its bytes.
//!
//! Each step is taken with a lease and finished in a second transaction, so a restart half way
//! through only means that the step runs again. Nothing here depends on the page that started it.

use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result, choice};
use traza_web::Shared;

use crate::{
    Records, chain,
    document::{self, Document, Quarantine, Reading, Scan, ScanOutcome, TextSummary},
    files::Stored,
    inspect::Media,
    intake::{event, unscanned},
    scan::STRUCTURE_ONLY,
    steps::{self, Done},
};

choice! {
    pub(crate) enum Step {
        Scan = "scan" => "Revisión",
        Extract = "extract" => "Lectura",
        Purge = "purge" => "Eliminación",
    }
}

impl Step {
    /// Attempts before a person has to look at it.
    pub(crate) const fn attempts(self) -> i64 {
        match self {
            Self::Scan => 3,
            Self::Extract => 2,
            Self::Purge => 10,
        }
    }
}

const LEASE_MINUTES: i64 = 5;
/// Minutes before trying again, after the first, second and later failures.
const WAITS: [i64; 3] = [1, 5, 15];
/// Minutes after which a file that never finished arriving is forgotten.
const ABANDONED_MINUTES: i64 = 15;

pub(crate) fn wait(attempt: i64) -> Option<i64> {
    let index = usize::try_from(attempt - 1).unwrap_or(0).min(WAITS.len() - 1);
    Some(WAITS[index])
}

/// Sets the next step of a file, or none. `minutes` delays it and `restart` forgets earlier
/// attempts.
pub(crate) fn schedule(
    tx: &Tx,
    id: &str,
    step: Option<Step>,
    minutes: Option<i64>,
    restart: bool,
) -> Result<()> {
    let at = minutes.map(|minutes| tx.now() + chrono::TimeDelta::minutes(minutes));
    tx.run(
        "UPDATE document_state SET work_step = ?, next_attempt_at = ?, lease_token = NULL,
            lease_until = NULL, attempts = CASE WHEN ? THEN 0 ELSE attempts END
         WHERE tenant_id = ? AND document_id = ?",
        (step, at, restart, tx.tenant()?, id),
    )?;
    Ok(())
}

/// A step someone is working on.
pub(crate) struct Turn {
    pub id: String,
    pub step: Step,
    pub attempt: i64,
    lease: String,
    pub media: Media,
    pub object: Stored,
}

struct Pending {
    step: Step,
    attempts: i64,
    next: Option<At>,
    lease: Option<At>,
}

impl Pending {
    fn due(&self, now: At) -> bool {
        self.next.is_none_or(|at| at <= now) && self.lease.is_none_or(|at| at <= now)
    }
}

/// Takes the pending step of a file, unless it is not time yet or someone else has it.
fn take(tx: &Tx, id: &str) -> Result<Option<Turn>> {
    let pending = tx.one(
        "SELECT work_step, attempts, next_attempt_at, lease_until FROM document_state
         WHERE tenant_id = ? AND document_id = ? AND work_step IS NOT NULL",
        (tx.tenant()?, id),
        |row| {
            Ok(Pending {
                step: row.get(0)?,
                attempts: row.get(1)?,
                next: row.get(2)?,
                lease: row.get(3)?,
            })
        },
    )?;
    let Some(pending) = pending.filter(|pending| pending.due(tx.now())) else { return Ok(None) };
    let prior: Document = chain::load(tx, id, None)?;
    if pending.attempts >= pending.step.attempts() {
        give_up(tx, &prior, &pending)?;
        return Ok(None);
    }
    let ready = match pending.step {
        Step::Scan => {
            let waiting = [Quarantine::Received, Quarantine::Scanning, Quarantine::ScanUnavailable];
            waiting.contains(&prior.quarantine) || unscanned(&prior)
        }
        Step::Extract => {
            prior.quarantine == Quarantine::Clean
                && matches!(prior.extraction.status, Reading::Queued | Reading::Running)
        }
        Step::Purge => prior.quarantine == Quarantine::DeletionPending,
    };
    if !ready {
        schedule(tx, id, None, None, true)?;
        return Ok(None);
    }
    begin(tx, &prior, pending.step)?;
    let (attempt, lease) = (pending.attempts + 1, tx.id("lease"));
    tx.run(
        "UPDATE document_state SET attempts = ?, lease_token = ?, lease_until = ?
         WHERE tenant_id = ? AND document_id = ?",
        (attempt, &lease, tx.now() + chrono::TimeDelta::minutes(LEASE_MINUTES), tx.tenant()?, id),
    )?;
    Ok(Some(Turn {
        id: id.into(),
        step: pending.step,
        attempt,
        lease,
        media: prior.media_type,
        object: prior.object,
    }))
}

/// Records that a step started, once.
fn begin(tx: &Tx, prior: &Document, step: Step) -> Result<()> {
    let mut next = chain::next(tx, prior)?;
    match step {
        Step::Scan if !matches!(prior.quarantine, Quarantine::Scanning | Quarantine::Clean) => {
            next.quarantine = Quarantine::Scanning;
            next.scan = None;
        }
        Step::Extract if prior.extraction.status != Reading::Running => {
            next.extraction = TextSummary::new(Reading::Running, "");
        }
        _ => return Ok(()),
    }
    document::save(tx, &next)?;
    Ok(())
}

/// Leaves a step that failed too many times where a person can see it.
fn give_up(tx: &Tx, prior: &Document, pending: &Pending) -> Result<()> {
    let id = prior.document_id.as_str();
    let mut next = chain::next(tx, prior)?;
    match pending.step {
        Step::Scan if prior.quarantine != Quarantine::Clean => {
            next.quarantine = Quarantine::ScanUnavailable;
            next.scan = Some(Scan {
                outcome: ScanOutcome::Unavailable,
                engine: String::new(),
                signature: String::new(),
                reason_code: "SCANNER_RETRY_EXHAUSTED".into(),
                attempt: pending.attempts,
                scanned_at: tx.now(),
            });
            document::save(tx, &next)?;
            schedule(tx, id, None, None, true)?;
        }
        Step::Extract => {
            next.extraction = TextSummary::new(Reading::Failed, "EXTRACTION_RETRY_EXHAUSTED");
            document::save(tx, &next)?;
            schedule(tx, id, None, None, true)?;
        }
        // Bytes that should not exist, and files no antivirus has seen, are never forgotten.
        step => schedule(tx, id, Some(step), wait(WAITS.len() as i64), true)?,
    }
    tx.audit(
        event("document.work_exhausted", "case:write", prior)
            .meta("step", pending.step)
            .meta("attempts", pending.attempts),
    )?;
    Ok(())
}

/// Saves what a step found, unless its lease passed to someone else.
fn finish(tx: &Tx, turn: &Turn, done: Done) -> Result<()> {
    let held = tx.exists(
        "SELECT 1 FROM document_state
         WHERE tenant_id = ? AND document_id = ? AND lease_token = ? AND work_step = ?",
        (tx.tenant()?, &turn.id, &turn.lease, turn.step),
    )?;
    if !held {
        return Ok(());
    }
    let prior: Document = chain::load(tx, &turn.id, None)?;
    match done {
        Done::Checked(verdict) => steps::checked(tx, turn, &prior, verdict),
        Done::Read(Err(failure)) if failure.retry && turn.attempt < turn.step.attempts() => {
            schedule(tx, &turn.id, Some(Step::Extract), wait(turn.attempt), false)
        }
        Done::Read(result) => steps::read(tx, turn, &prior, result),
        Done::Erased(Ok(present)) => steps::erased(tx, turn, &prior, present),
        Done::Erased(Err(error)) => {
            tracing::warn!(%error, document = turn.id, "a removed file could not be erased yet");
            schedule(tx, &turn.id, Some(Step::Purge), wait(turn.attempt), false)
        }
    }
}

/// Does the pending steps of one file, one after another.
pub(crate) async fn advance(app: &Shared, tenant: &str, id: &str) -> Result<()> {
    let system = Actor::system("documents").within(tenant);
    // A file has three steps at most. The limit keeps a damaged one from going round for ever.
    for _ in 0..4 {
        let Some(turn) = app.db.write(&system, |tx| take(tx, id))? else { return Ok(()) };
        let done = steps::perform(app.get::<Records>(), &turn).await;
        app.db.write(&system, |tx| finish(tx, &turn, done))?;
    }
    Ok(())
}

/// Starts on a file right away instead of waiting for the next round.
pub(crate) fn soon(app: &Shared, tenant: &str, id: &str) {
    if !app.cfg.jobs {
        return;
    }
    let (app, tenant, id) = (app.clone(), tenant.to_owned(), id.to_owned());
    tokio::spawn(async move {
        if let Err(error) = advance(&app, &tenant, &id).await {
            tracing::warn!(%error, document = id, "a file could not be processed yet");
        }
    });
}

/// Does whatever is pending right away, such as erasing the files of a cancelled request.
pub(crate) fn sweep(app: &Shared) {
    if app.cfg.jobs {
        let app = app.clone();
        tokio::spawn(async move {
            if let Err(error) = run(app).await {
                tracing::warn!(%error, "pending files could not be processed yet");
            }
        });
    }
}

/// One round over every file with something pending.
pub(crate) async fn run(app: Shared) -> Result<()> {
    let system = Actor::system("documents");
    let due = app.db.read(&system, |tx| {
        let rows = tx.all(
            "SELECT tenant_id, document_id, work_step, attempts, next_attempt_at, lease_until
             FROM document_state WHERE work_step IS NOT NULL ORDER BY next_attempt_at LIMIT 500",
            [],
            |row| {
                let (tenant, id): (String, String) = (row.get(0)?, row.get(1)?);
                let pending = Pending {
                    step: row.get(2)?,
                    attempts: row.get(3)?,
                    next: row.get(4)?,
                    lease: row.get(5)?,
                };
                Ok((tenant, id, pending))
            },
        )?;
        Ok(rows.into_iter().filter(|(_, _, pending)| pending.due(tx.now())).collect::<Vec<_>>())
    })?;
    for (tenant, id, _) in due.into_iter().take(50) {
        if let Err(error) = advance(&app, &tenant, &id).await {
            tracing::warn!(%error, document = id, "a file could not be processed yet");
        }
    }
    abandoned(&app).await
}

/// Forgets files that never finished arriving.
async fn abandoned(app: &Shared) -> Result<()> {
    let system = Actor::system("documents");
    let rows = app.db.read(&system, |tx| {
        let rows = tx.all(
            "SELECT upload_id, object_json, created_at, lease_until FROM document_upload
             ORDER BY created_at LIMIT 100",
            [],
            |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, At>(2)?,
                    row.get::<_, Option<At>>(3)?,
                ))
            },
        )?;
        let limit = tx.now() - chrono::TimeDelta::minutes(ABANDONED_MINUTES);
        let left = |created: At, lease: Option<At>| {
            created <= limit && lease.is_none_or(|until| until <= tx.now())
        };
        Ok(rows.into_iter().filter(|row| left(row.2, row.3)).collect::<Vec<_>>())
    })?;
    for (upload, object, _, _) in rows {
        let object: Stored = serde_json::from_str(&object)?;
        forget(app, &upload, &object).await;
    }
    Ok(())
}

/// Erases bytes that no record points to. If the disk refuses, the next round tries again.
pub(crate) async fn forget(app: &Shared, upload: &str, object: &Stored) {
    let system = Actor::system("documents");
    let forgotten = async {
        // From here on, a late command can no longer turn these bytes into a document.
        app.db.write(&system, |tx| {
            tx.run(
                "UPDATE document_upload SET attempts = attempts + 1, lease_token = ?,
                    lease_until = ? WHERE upload_id = ?",
                (tx.id("lease"), tx.now() + chrono::TimeDelta::minutes(LEASE_MINUTES), upload),
            )
        })?;
        let object = object.clone();
        app.get::<Records>().disk(move |files| files.delete(&object)).await?;
        app.db.write(&system, |tx| {
            tx.run("DELETE FROM document_upload WHERE upload_id = ?", [upload])
        })
    };
    if let Err(error) = forgotten.await {
        tracing::warn!(%error, upload, "bytes without a record could not be erased yet");
    }
}

/// Queues the files that were never checked: those received while a check was impossible and,
/// once there is an antivirus, those released without one.
pub(crate) async fn recheck(app: Shared) -> Result<()> {
    let antivirus = app.get::<Records>().antivirus.is_some();
    let system = Actor::system("documents");
    let found = app.db.read(&system, |tx| {
        tx.all(
            "SELECT s.tenant_id, s.document_id FROM document_state s
             JOIN document_revision d ON d.tenant_id = s.tenant_id
                AND d.document_id = s.document_id AND d.revision = s.revision
             WHERE s.work_step IS NULL AND (
                s.quarantine = 'scan_unavailable'
                    AND d.payload_json ->> '$.scan.reason_code' = 'SCANNER_NOT_CONFIGURED'
                OR ?1 AND s.quarantine = 'clean' AND d.payload_json ->> '$.scan.engine' = ?2)",
            (antivirus, STRUCTURE_ONLY),
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
        )
    })?;
    for (tenant, id) in found {
        app.db.write(&system.clone().within(&tenant), |tx| {
            schedule(tx, &id, Some(Step::Scan), None, true)
        })?;
    }
    Ok(())
}

/// Fails with a stable code when a stored file is not what its record says.
pub(crate) fn damaged(error: &Error) -> Error {
    tracing::error!(%error, "a stored file could not be opened");
    Error::unavailable(
        "DOCUMENT_INTEGRITY_FAILED",
        "El archivo guardado no se pudo abrir. Avísale a quien administra Traza.",
    )
}

//! Erasing the files of a removal, one by one, with a receipt for each.

use std::collections::BTreeMap;

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::{digest_of, seal};
use traza_db::{Actor, Pepper, Tx};
use traza_kit::{At, Digest, Error, Identifier, Kind, Result, canon, canonical, choice};
use traza_web::{App, Shared};

use super::{
    Removal, event,
    order::{broken, load},
};
use crate::{
    files::Files,
    issued::{FileKind, ReportFile},
};

/// Minutes that one turn keeps a removal for itself.
const LEASE: i64 = 2;
/// Receipts that one removal may leave.
const MOST: i64 = 8_400;
/// Removals looked at in each turn.
const TURN: i64 = 20;

choice! {
    /// What happened with a file.
    pub enum Outcome {
        Deleted = "deleted" => "Borrado",
        Absent = "already_absent" => "Ya no estaba",
        Failed = "failed" => "Falta borrarlo",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FileReceipt {
    pub admission_sha256: Digest,
    pub report_id: Identifier,
    pub artifact_kind: FileKind,
    pub object_sha256: Digest,
    pub outcome: Outcome,
    /// Why it could not be erased.
    pub safe_code: Option<String>,
    pub recorded_at: At,
    pub lease_sha256: Digest,
    pub sha256: Digest,
}

/// How a removal is going, with the last thing that happened with each file.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Progress {
    pub admission: Removal,
    pub completed: bool,
    pub outcomes: Vec<FileReceipt>,
    pub sha256: Digest,
}

impl Progress {
    /// What happened with one file of a report.
    pub fn of(&self, report: &str, kind: FileKind) -> Option<&FileReceipt> {
        self.outcomes.iter().find(|one| *one.report_id == *report && one.artifact_kind == kind)
    }

    /// Files that nobody has confirmed as gone.
    pub fn left(&self) -> impl Iterator<Item = (&Identifier, &ReportFile)> {
        let files = self.admission.plan.family.iter();
        let files = files.flat_map(|one| one.artifacts.iter().map(|file| (&one.report_id, file)));
        files.filter(|(report, file)| {
            self.of(report, file.kind).is_none_or(|one| one.outcome == Outcome::Failed)
        })
    }
}

/// How a removal is going.
pub fn status(tx: &Tx, removal: &str) -> Result<Progress> {
    tx.require("case:lifecycle")?;
    progress(tx, removal)
}

fn progress(tx: &Tx, removal: &str) -> Result<Progress> {
    let removal = load(tx, "sha256", removal)?.ok_or_else(|| {
        Error::missing("REPORT_REMOVAL_NOT_FOUND", "Ese borrado no existe en tu espacio.")
    })?;
    let family = &removal.plan.family;
    let members = tx.values::<String>(
        "SELECT report_id FROM report_removal_member WHERE admission_sha256 = ? ORDER BY report_id",
        [removal.sha256.as_str()],
    )?;
    if !members.iter().map(String::as_str).eq(family.iter().map(|one| &*one.report_id)) {
        return Err(broken());
    }
    let mut last = BTreeMap::new();
    for receipt in receipts(tx, &removal)? {
        let place = (receipt.report_id.to_string(), receipt.artifact_kind.as_str());
        let files = family.iter().filter(|one| one.report_id == receipt.report_id);
        let file = files.flat_map(|one| &one.artifacts).find(|f| f.kind == receipt.artifact_kind);
        let same = file.is_some_and(|f| f.artifact_hash.hex_digest == *receipt.object_sha256);
        let before: Option<FileReceipt> = last.insert(place, receipt);
        // Nothing can happen with a file after it is gone.
        if !same || before.is_some_and(|one| one.outcome != Outcome::Failed) {
            return Err(broken());
        }
    }
    let outcomes: Vec<_> = last.into_values().collect();
    let gone = outcomes.iter().filter(|one| one.outcome != Outcome::Failed).count();
    seal(&json!({
        "completed": gone == removal.plan.artifact_count,
        "admission": removal,
        "outcomes": outcomes,
    }))
}

/// Every receipt of a removal, oldest first.
fn receipts(tx: &Tx, removal: &Removal) -> Result<Vec<FileReceipt>> {
    let rows = tx.all(
        "SELECT payload_json, sha256 FROM report_removal_outcome WHERE admission_sha256 = ?
         ORDER BY sequence LIMIT ?",
        (removal.sha256.as_str(), MOST + 1),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    )?;
    let read = |(payload, sha): (String, String)| {
        canon::verify_sealed(&payload, "sha256", &sha).map_err(|_| broken())?;
        let receipt: FileReceipt = serde_json::from_str(&payload).map_err(|_| broken())?;
        if receipt.admission_sha256 == removal.sha256 { Ok(receipt) } else { Err(broken()) }
    };
    rows.into_iter().map(read).collect()
}

/// Erases what is left of a removal, for someone who may do it.
pub async fn resume(app: &Shared, actor: &Actor, removal: &str) -> Result<Progress> {
    let before = app.db.read(actor, |tx| status(tx, removal))?;
    if before.completed {
        return Ok(before);
    }
    let (app, actor, removal) = (app.clone(), actor.clone(), removal.to_owned());
    let work = tokio::task::spawn_blocking(move || erase(&app, &actor, &removal));
    work.await.map_err(Error::internal)?
}

/// Whoever calls this already checked that the removal may go on. When another turn is at it,
/// answers how it stands.
fn erase(app: &App, actor: &Actor, removal: &str) -> Result<Progress> {
    let token = Pepper::token();
    let mine = app.db.write(actor, |tx| take(tx, removal, &token))?;
    if let Some(before) = mine {
        let ended = turn(app, actor, &before, &token);
        app.db.write(actor, |tx| {
            tx.run(
                "DELETE FROM report_removal_lease WHERE admission_sha256 = ? AND token = ?",
                (removal, &token),
            )
        })?;
        ended?;
    }
    app.db.read(actor, |tx| progress(tx, removal))
}

/// Keeps the removal for this turn, unless it is over or someone else has it.
fn take(tx: &Tx, removal: &str, token: &str) -> Result<Option<Progress>> {
    let before = progress(tx, removal)?;
    if before.completed {
        return Ok(None);
    }
    let taken = tx.run(
        "INSERT INTO report_removal_lease VALUES (?1, ?2, ?3)
         ON CONFLICT(admission_sha256) DO UPDATE SET token = ?2, expires_at = ?3
         WHERE cpdi_utc_deadline(expires_at) <= cpdi_utc_deadline(?4)",
        (removal, token, tx.now() + TimeDelta::minutes(LEASE), tx.now()),
    )?;
    Ok((taken > 0).then_some(before))
}

/// Goes through every file that is left. One that fails does not keep the others.
fn turn(app: &App, actor: &Actor, before: &Progress, token: &str) -> Result<()> {
    let store = Files::new(&app.cfg.data);
    let mut whole = true;
    for (report, file) in before.left() {
        let outcome = match store.delete(&file.object) {
            Ok(true) => (Outcome::Deleted, None),
            Ok(false) => (Outcome::Absent, None),
            Err(error) => {
                whole = false;
                (Outcome::Failed, Some(reason(&error)))
            }
        };
        app.db.write(actor, |tx| record(tx, &before.admission, token, (report, file), outcome))?;
    }
    if whole {
        // An interrupted attempt to prepare the report may have left something next to them.
        for one in &before.admission.plan.family {
            store.sweep(&one.report_id, &[])?;
        }
    }
    Ok(())
}

fn reason(error: &Error) -> String {
    tracing::error!(%error, "a file of a removed report could not be erased");
    let known = error.kind() != Kind::Internal;
    if known { error.code().into() } else { "REPORT_OBJECT_PURGE_FAILED".into() }
}

/// Keeps the receipt of one file.
fn record(
    tx: &Tx,
    removal: &Removal,
    token: &str,
    (report, file): (&Identifier, &ReportFile),
    (outcome, code): (Outcome, Option<String>),
) -> Result<()> {
    let id = removal.sha256.as_str();
    let held = tx.exists(
        "SELECT 1 FROM report_removal_lease WHERE admission_sha256 = ? AND token = ?
           AND cpdi_utc_deadline(expires_at) > cpdi_utc_deadline(?)",
        (id, token, tx.now()),
    )?;
    if !held {
        return Err(Error::conflict(
            "REPORT_REMOVAL_LEASE_STALE",
            "Otra persona siguió con este borrado. Mira cómo quedó.",
        ));
    }
    let count = "SELECT count(*) FROM report_removal_outcome WHERE admission_sha256 = ?";
    if tx.count(count, [id])? >= MOST {
        return Err(Error::invalid(
            "REPORT_REMOVAL_CAPACITY",
            "Este borrado se intentó demasiadas veces. Pide a quien administra la instalación que revise el disco.",
        ));
    }
    let receipt: FileReceipt = seal(&json!({
        "admission_sha256": id,
        "report_id": report,
        "artifact_kind": file.kind,
        "object_sha256": file.artifact_hash.hex_digest,
        "outcome": outcome,
        "safe_code": code,
        "recorded_at": tx.now(),
        "lease_sha256": digest_of(&token)?,
    }))?;
    let sha = receipt.sha256.as_str();
    tx.run(
        "INSERT INTO report_removal_outcome
            (admission_sha256, report_id, artifact_kind, outcome, sha256, payload_json)
         VALUES (?, ?, ?, ?, ?, ?)",
        (id, &**report, file.kind.as_str(), outcome.as_str(), sha, canonical(&receipt)),
    )?;
    tx.audit(
        event("report_artifact_removal_observed", &removal.plan.case_id)
            .meta("admission_sha256", id)
            .meta("outcome_sha256", sha)
            .meta("outcome", outcome),
    )?;
    Ok(())
}

/// Ends the removals that a restart left halfway. What failed is tried again once a day.
pub async fn finish(app: Shared) -> Result<()> {
    let system = Actor::system("report-removals");
    let left = app.db.read(&system, |tx| {
        tx.all(
            "WITH files AS (SELECT admission_sha256, 4 * count(*) AS n FROM report_removal_member
                GROUP BY admission_sha256),
             gone AS (SELECT admission_sha256, count(*) AS n FROM report_removal_outcome
                WHERE outcome <> 'failed' GROUP BY admission_sha256)
             SELECT a.sha256, a.tenant_id FROM report_removal_admission a
             JOIN files ON files.admission_sha256 = a.sha256
             LEFT JOIN gone ON gone.admission_sha256 = a.sha256
             LEFT JOIN report_removal_lease l ON l.admission_sha256 = a.sha256
             WHERE coalesce(gone.n, 0) < files.n
               AND (l.expires_at IS NULL
                 OR cpdi_utc_deadline(l.expires_at) <= cpdi_utc_deadline(?1))
               AND NOT EXISTS (SELECT 1 FROM report_removal_outcome o
                WHERE o.admission_sha256 = a.sha256 AND o.outcome = 'failed'
                  AND cpdi_utc_deadline(o.payload_json ->> '$.recorded_at') > cpdi_utc_deadline(?2))
             LIMIT ?3",
            (tx.now(), tx.now() - TimeDelta::days(1), TURN),
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
        )
    })?;
    for (removal, tenant) in left {
        let (app, actor) = (app.clone(), system.within(&tenant));
        let work = tokio::task::spawn_blocking(move || erase(&app, &actor, &removal));
        work.await.map_err(Error::internal)??;
    }
    Ok(())
}

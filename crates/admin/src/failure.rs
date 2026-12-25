//! What people saw fail, kept so that they can ask for help without explaining it again.

use chrono::TimeDelta;
use http::Method;
use serde::Serialize;
use traza_db::{Actor, Row, Tx, rusqlite};
use traza_kit::{At, Page, Result, cursor_decode};
use traza_source::{
    summary,
    usage::{Attempt, Outcome},
};

use crate::acting::Acting;

/// Failures that a workspace keeps in any day. Beyond them nothing new is learned.
const PER_DAY: i64 = 200;

const REQUEST: &str = "request";
const RUN: &str = "run_attempt";

/// Something that did not work: a page or an action, or a run that asked sources.
#[derive(Debug, Clone, Serialize)]
pub struct Failed {
    pub source: &'static str,
    pub trace_id: String,
    pub occurred_at: At,
    /// The method and the template of the address, or the kind of work. Never what was typed.
    pub operation: String,
    pub status_code: Option<i64>,
    pub outcome: Option<Outcome>,
    pub error_code: Option<String>,
    pub case_id: Option<String>,
    pub principal_id: String,
}

impl Failed {
    /// Whether it is a run that asked sources.
    pub const fn ran(&self) -> bool {
        self.outcome.is_some()
    }

    /// Where it goes in the list: its instant, what it was and which one.
    fn place(&self, id: &str) -> [String; 3] {
        [self.occurred_at.stamp(), self.source.into(), id.into()]
    }
}

impl From<Attempt> for Failed {
    fn from(attempt: Attempt) -> Self {
        Self {
            source: RUN,
            trace_id: attempt.trace_id,
            occurred_at: attempt.occurred_at,
            operation: attempt.workflow.as_str().into(),
            status_code: None,
            outcome: Some(attempt.outcome),
            error_code: attempt.error_code,
            case_id: Some(attempt.case_id),
            principal_id: attempt.principal_id,
        }
    }
}

/// Keeps a receipt of an answer that failed. Losing one never changes what the person receives.
pub fn hear(seen: &traza_web::Failure<'_>) {
    // Whoever turned the live queries off already knows why they do not answer.
    let kept = matches!(*seen.method, Method::GET | Method::POST)
        && seen.route.len() <= 160
        && seen.code != "LIVE_DATA_OFF";
    let Some(tenant) = seen.viewer.tenant.as_deref().filter(|_| kept) else { return };
    let actor = Actor::person(&seen.viewer.principal, Some(tenant), seen.trace);
    if let Err(error) = seen.app.db.write(&actor, |tx| keep(tx, seen)) {
        tracing::warn!(%error, trace = seen.trace, "failure receipt not saved");
    }
}

fn keep(tx: &Tx, seen: &traza_web::Failure<'_>) -> Result<()> {
    let recent = tx.count(
        "SELECT COUNT(*) FROM support_request_failure WHERE tenant_id = ? AND occurred_key > ?",
        (tx.tenant()?, tx.now() - TimeDelta::days(1)),
    )?;
    if recent < PER_DAY {
        tx.run(
            "INSERT OR IGNORE INTO support_request_failure VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tx.tenant()?,
                seen.trace,
                tx.principal_id()?,
                seen.method.as_str(),
                seen.route,
                seen.status,
                seen.code,
                tx.now(),
            ),
        )?;
    }
    Ok(())
}

const RECEIPT: &str = "SELECT trace_id, occurred_key, method || ' ' || route, status_code,
        error_code, principal_id
    FROM support_request_failure
    WHERE tenant_id = ?1 AND (?2 IS NULL OR principal_id = ?2)";

fn receipt(row: &Row) -> rusqlite::Result<Failed> {
    Ok(Failed {
        source: REQUEST,
        trace_id: row.get(0)?,
        occurred_at: row.get(1)?,
        operation: row.get(2)?,
        status_code: row.get(3)?,
        outcome: None,
        error_code: row.get(4)?,
        case_id: None,
        principal_id: row.get(5)?,
    })
}

/// Failures of the workspace, newest first. People see their own, and whoever answers requests
/// sees everybody's.
pub fn list(by: &Acting, cursor: Option<&str>, limit: usize) -> Result<Page<Failed>> {
    let tx = by.tx;
    let scope = format!("support-failures:{}:{}", tx.tenant()?, by.only().unwrap_or("*"));
    let before = cursor_decode(cursor, &scope)?;
    let before = before.and_then(|values| <[String; 3]>::try_from(values).ok());
    let [instant, source, id] =
        before.as_ref().map_or([None; 3], |before| before.each_ref().map(Some));
    let requests = tx.all(
        &format!(
            "{RECEIPT} AND (?3 IS NULL OR (occurred_key, 'request', trace_id) < (?3, ?4, ?5))
             ORDER BY occurred_key DESC, trace_id DESC LIMIT ?6"
        ),
        (tx.tenant()?, by.only(), instant, source, id, limit as i64 + 1),
        receipt,
    )?;
    let runs = summary::unsuccessful(tx, before.as_ref(), limit + 1)?;
    let mut found: Vec<([String; 3], Failed)> = Vec::new();
    found.extend(requests.into_iter().map(|failed| (failed.place(&failed.trace_id), failed)));
    found.extend(runs.into_iter().map(|attempt| {
        let id = attempt.attempt_id.clone();
        let failed = Failed::from(attempt);
        (failed.place(&id), failed)
    }));
    found.sort_by(|(one, _), (other, _)| other.cmp(one));
    let page = Page::from_rows(found, limit, &scope, |(place, _)| place.to_vec());
    Ok(page.map(|(_, failed)| failed))
}

/// The failure that a reference names, when the workspace still keeps it. An action that started
/// a run leaves two receipts, and the one of the run says more.
pub fn find(by: &Acting, trace: &str) -> Result<Option<Failed>> {
    let run = summary::traced(by.tx, trace)?.map(Failed::from);
    let run = run.filter(|failed| by.only().is_none_or(|person| failed.principal_id == person));
    if run.is_some() {
        return Ok(run);
    }
    by.tx.one(&format!("{RECEIPT} AND trace_id = ?3"), (by.tx.tenant()?, by.only(), trace), receipt)
}

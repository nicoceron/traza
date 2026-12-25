//! Everything that is still running in a workspace: questions, batches, watches and reports.
//!
//! The list goes from the newest to the oldest and holds still while somebody turns its pages:
//! what starts meanwhile does not enter. What each run says is always what is true now.

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::folder::VISIBLE;
use traza_db::{Tx, named_params};
use traza_kit::{At, Error, Result, choice, cursor_decode, cursor_encode, digest};

use crate::{batch, store::READ, watch::schedule};

/// Minutes that the pages of one list stay valid.
const HOUR: i64 = 60;

/// Tables whose last row marks where the list ends for new runs.
const TABLES: [&str; 5] = [
    "investigation_run",
    "repeat_batch",
    "repeat_scheduled_dispatch",
    "reports_report_request",
    "work_report",
];

choice! {
    pub enum Kind {
        Investigation = "investigation" => "Preguntas",
        Batch = "batch" => "Lotes",
        Watch = "watch" => "Seguimientos",
        Report = "case_report" => "Informes",
    }
}

impl Kind {
    fn needs(self) -> &'static [&'static str] {
        match self {
            Self::Investigation => &["investigation:read"],
            Self::Batch | Self::Watch => &[READ],
            Self::Report => &[READ, "report:read"],
        }
    }

    fn readable(tx: &Tx) -> Vec<Self> {
        let allowed = |kind: &Self| kind.needs().iter().all(|needed| tx.can(needed));
        Self::ALL.iter().copied().filter(allowed).collect()
    }

    /// Its unfinished runs as kind, identifier and hour.
    fn query(self) -> String {
        match self {
            Self::Investigation => "SELECT 'investigation' AS kind, r.run_id AS id,
                    cpdi_utc_deadline(r.created_at) AS at FROM investigation_run r
                 WHERE r.tenant_id = :tenant AND r.rowid <= :last0
                   AND r.state IN ('queued', 'running')"
                .into(),
            Self::Batch => format!(
                "SELECT 'batch' AS kind, b.batch_id AS id,
                    cpdi_utc_deadline(b.payload_json ->> '$.created_at') AS at FROM repeat_batch b
                 WHERE b.tenant_id = :tenant AND b.rowid <= :last1
                   AND b.payload_json ->> '$.state' IN ('queued', 'running') AND {}",
                crate::store::whole("b", "items")
            ),
            Self::Watch => format!(
                "SELECT 'watch' AS kind, d.dispatch_id AS id,
                    cpdi_utc_deadline(d.created_at) AS at FROM repeat_scheduled_dispatch d
                 JOIN repeat_watch w ON w.tenant_id = d.tenant_id AND w.watch_id = d.watch_id
                 JOIN cases_case c ON c.tenant_id = w.tenant_id
                   AND c.case_id = w.payload_json ->> '$.case_id'
                 WHERE d.tenant_id = :tenant AND d.rowid <= :last2
                   AND d.state IN ('pending', 'running') AND {VISIBLE}"
            ),
            Self::Report => format!(
                "SELECT 'case_report' AS kind, r.report_id AS id,
                    cpdi_utc_deadline(r.payload_json ->> '$.created_at') AS at
                 FROM reports_report_request r
                 JOIN work_report w ON w.tenant_id = r.tenant_id AND w.report_id = r.report_id
                 JOIN cases_case c ON c.tenant_id = w.tenant_id AND c.case_id = w.case_id
                 WHERE r.tenant_id = :tenant AND r.rowid <= :last3 AND w.rowid <= :last4
                   AND r.status IN ('pending', 'running') AND {VISIBLE}"
            ),
        }
    }
}

/// What each kind of run adds to the rest.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum About {
    Investigation {
        investigation_id: String,
        version: i64,
        plan_version: i64,
        plan_sha256: String,
    },
    Batch {
        version: i64,
    },
    Watch {
        watch_id: String,
        case_id: String,
        due_at: At,
        attempt: i64,
        configuration_current: bool,
    },
    CaseReport {
        case_id: String,
        revision: i64,
        work_sha256: String,
        version: i64,
    },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Run {
    pub resource_id: String,
    pub tenant_id: String,
    pub title: String,
    pub state: String,
    pub created_at: At,
    pub updated_at: Option<At>,
    pub owner_id: Option<String>,
    /// What that person has to do with the run.
    pub owner_basis: &'static str,
    #[serde(flatten)]
    pub about: About,
}

#[derive(Debug, Clone, Serialize)]
pub struct Unfinished {
    pub items: Vec<Run>,
    pub next_cursor: Option<String>,
    pub as_of: At,
    pub readable_kinds: Vec<Kind>,
}

/// Where a list was opened and the last run that was seen of it.
struct Place {
    as_of: At,
    ends: [i64; 5],
    last: (String, String, String),
}

fn ends(tx: &Tx, tenant: &str) -> Result<[i64; 5]> {
    let mut ends = [0; 5];
    for (end, table) in ends.iter_mut().zip(TABLES) {
        let sql = format!("SELECT COALESCE(MAX(rowid), 0) FROM {table} WHERE tenant_id = ?");
        *end = tx.count(&sql, [tenant])?;
    }
    Ok(ends)
}

impl Place {
    /// After every run that could be there, so that the first page starts at the newest.
    fn first(now: At, ends: [i64; 5]) -> Self {
        Self { as_of: now, ends, last: ("9".into(), String::new(), String::new()) }
    }

    fn read(values: &[String], now: At, highest: [i64; 5]) -> Option<Self> {
        let [as_of, a, b, c, d, e, at, kind, id] = values else { return None };
        let as_of = At::parse(as_of)?;
        let mut ends = [0; 5];
        for (end, text) in ends.iter_mut().zip([a, b, c, d, e]) {
            *end = text.parse().ok()?;
        }
        let recent = as_of <= now && now <= as_of + TimeDelta::minutes(HOUR);
        let known = ends.iter().zip(highest).all(|(end, last)| (0..=last).contains(end));
        let sound = recent && known && At::parse(at).is_some() && Kind::parse(kind).is_some();
        sound.then(|| Self { as_of, ends, last: (at.clone(), kind.clone(), id.clone()) })
    }

    fn values(&self, last: &(String, String, String)) -> Vec<String> {
        let ends = self.ends.iter().map(i64::to_string);
        let last = [&last.0, &last.1, &last.2].map(String::clone);
        std::iter::once(self.as_of.stamp()).chain(ends).chain(last).collect()
    }
}

/// Unfinished runs of the kinds that the person may read, or only of one.
pub fn list(tx: &Tx, kind: Option<Kind>, cursor: Option<&str>, limit: usize) -> Result<Unfinished> {
    let tenant = tx.tenant()?;
    let readable = Kind::readable(tx);
    if readable.is_empty() || kind.is_some_and(|kind| !readable.contains(&kind)) {
        return Err(Error::forbidden("PERMISSION_DENIED", "Tu rol no puede ver ese trabajo."));
    }
    let asked = json!({
        "tenant": tenant, "actor": tx.principal_id()?, "filters": {"kind": kind},
        "readable": readable,
    });
    let scope = format!("unfinished-work:{}", digest(&asked));
    let highest = ends(tx, tenant)?;
    let place = match cursor_decode(cursor, &scope)? {
        None => Place::first(tx.now(), highest),
        Some(values) => Place::read(&values, tx.now(), highest).ok_or_else(|| {
            Error::invalid(
                "WORKSPACE_RUN_CURSOR_INVALID",
                "Esa lista ya cambió. Ábrela de nuevo desde el principio.",
            )
        })?,
    };
    let kinds = kind.map_or_else(|| readable.clone(), |kind| vec![kind]);
    let mut rows = found(tx, &kinds, &place, limit + 1)?;
    let more = rows.len() > limit;
    rows.truncate(limit);
    let next = rows.last().filter(|_| more).map(|last| cursor_encode(&scope, &place.values(last)));
    let items = rows.iter().map(|(_, kind, id)| run(tx, kind, id)).collect::<Result<_>>()?;
    Ok(Unfinished { items, next_cursor: next, as_of: place.as_of, readable_kinds: readable })
}

/// Hour, kind and identifier of each run after a place.
fn found(
    tx: &Tx,
    kinds: &[Kind],
    place: &Place,
    limit: usize,
) -> Result<Vec<(String, String, String)>> {
    let union: Vec<String> = kinds.iter().map(|kind| kind.query()).collect();
    let [last0, last1, last2, last3, last4] = place.ends;
    let (at, kind, id) = &place.last;
    // Every parameter has to appear, also when a kind that uses it was not asked for.
    let sql = format!(
        "SELECT at, kind, id FROM ({}) WHERE at <= :as_of AND (at, kind, id) < (:at, :kind, :id)
           AND :last0 + :last1 + :last2 + :last3 + :last4 >= 0
         ORDER BY at DESC, kind DESC, id DESC LIMIT :limit",
        union.join(" UNION ALL ")
    );
    tx.all(
        &sql,
        named_params! {
            ":tenant": tx.tenant()?, ":as_of": place.as_of.stamp(), ":at": at, ":kind": kind,
            ":id": id, ":last0": last0, ":last1": last1, ":last2": last2, ":last3": last3,
            ":last4": last4, ":limit": i64::try_from(limit).unwrap_or(i64::MAX),
        },
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )
}

fn run(tx: &Tx, kind: &str, id: &str) -> Result<Run> {
    match Kind::parse(kind) {
        Some(Kind::Investigation) => question(tx, id),
        Some(Kind::Watch) => reading(tx, id),
        Some(Kind::Report) => report(tx, id),
        Some(Kind::Batch) | None => batch(tx, id),
    }
}

fn batch(tx: &Tx, id: &str) -> Result<Run> {
    let batch = batch::get(tx, id)?;
    Ok(Run {
        resource_id: batch.batch_id,
        tenant_id: batch.tenant_id,
        title: batch.title,
        state: batch.state.to_string(),
        created_at: batch.created_at,
        updated_at: Some(batch.updated_at),
        owner_id: None,
        owner_basis: "not_recorded",
        about: About::Batch { version: batch.version },
    })
}

fn reading(tx: &Tx, id: &str) -> Result<Run> {
    let hour = schedule::occurrence(tx, None, id)?;
    Ok(Run {
        resource_id: hour.dispatch_id,
        tenant_id: hour.tenant_id,
        title: hour.title,
        state: hour.state.to_string(),
        created_at: hour.created_at,
        updated_at: None,
        owner_id: Some(hour.owner_id),
        owner_basis: "occurrence_owner",
        about: About::Watch {
            watch_id: hour.watch_id,
            case_id: hour.case_id,
            due_at: hour.due_at,
            attempt: hour.attempt,
            configuration_current: hour.configuration_current,
        },
    })
}

fn gone() -> Error {
    Error::integrity("WORKSPACE_RUN_INTEGRITY", "Un trabajo pendiente no coincide con su registro.")
}

fn question(tx: &Tx, id: &str) -> Result<Run> {
    let tenant = tx.tenant()?;
    tx.one(
        "SELECT i.title, r.state, r.created_at, r.updated_at, r.created_by, r.investigation_id,
            r.version, r.plan_version, r.plan_sha256
         FROM investigation_run r
         JOIN investigation i ON i.tenant_id = r.tenant_id
           AND i.investigation_id = r.investigation_id
         JOIN investigation_plan_revision p ON p.tenant_id = r.tenant_id
           AND p.investigation_id = r.investigation_id AND p.version = r.plan_version
           AND p.sha256 = r.plan_sha256
         WHERE r.tenant_id = ? AND r.run_id = ?",
        (tenant, id),
        |row| {
            Ok(Run {
                resource_id: id.to_owned(),
                tenant_id: tenant.to_owned(),
                title: row.get(0)?,
                state: row.get(1)?,
                created_at: row.get(2)?,
                updated_at: row.get(3)?,
                owner_id: row.get(4)?,
                owner_basis: "creator",
                about: About::Investigation {
                    investigation_id: row.get(5)?,
                    version: row.get(6)?,
                    plan_version: row.get(7)?,
                    plan_sha256: row.get(8)?,
                },
            })
        },
    )?
    .ok_or_else(gone)
}

fn report(tx: &Tx, id: &str) -> Result<Run> {
    let tenant = tx.tenant()?;
    tx.one(
        "SELECT v.payload_json ->> '$.title', r.status, r.payload_json ->> '$.created_at',
            r.updated_at, r.requested_by, w.case_id, w.revision, v.sha256, r.version
         FROM reports_report_request r
         JOIN work_report w ON w.tenant_id = r.tenant_id AND w.report_id = r.report_id
         JOIN work_revision v ON v.tenant_id = w.tenant_id AND v.case_id = w.case_id
           AND v.revision = w.revision
         WHERE r.tenant_id = ? AND r.report_id = ?",
        (tenant, id),
        |row| {
            Ok(Run {
                resource_id: id.to_owned(),
                tenant_id: tenant.to_owned(),
                title: row.get(0)?,
                state: row.get(1)?,
                created_at: row.get(2)?,
                updated_at: row.get(3)?,
                owner_id: row.get(4)?,
                owner_basis: "requester",
                about: About::CaseReport {
                    case_id: row.get(5)?,
                    revision: row.get(6)?,
                    work_sha256: row.get(7)?,
                    version: row.get(8)?,
                },
            })
        },
    )?
    .ok_or_else(gone)
}

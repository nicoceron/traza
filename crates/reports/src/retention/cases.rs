//! The reports that each case keeps, for whoever decides when they go.
//!
//! This person may not be able to open the case, so only its title is told.

use traza_cases::lifecycle::{self, Lifecycle};
use traza_db::{Tx, named_params};
use traza_kit::{At, Error, Page, Result, choice, cursor_decode, digest};

use super::{Blocker, Plan, Progress, plan, removal::status};

/// Reports of one case that are shown at once.
pub const MOST: usize = 200;

choice! {
    /// What someone looks for among the cases with reports.
    pub enum Standing {
        Due = "listos" => "Se pueden borrar",
        Kept = "conservados" => "Se conservan",
        Gone = "borrados" => "Ya se borraron",
    }
}

/// Reports of a case, and the copies with covered parts that came out of them.
#[derive(Clone, Copy)]
pub struct Amount {
    pub reports: i64,
    pub copies: i64,
}

impl Amount {
    pub fn total(self) -> i64 {
        self.reports + self.copies
    }
}

/// What was already removed from a case. Whoever can open the case may know it.
pub fn removed(tx: &Tx, case: &str) -> Result<Amount> {
    let found = tx.one(
        "SELECT count(*) - count(d.report_id), count(d.report_id)
         FROM work_report w JOIN report_removal_member m ON m.report_id = w.report_id
         LEFT JOIN report_derivative d ON d.report_id = w.report_id
         WHERE w.tenant_id = ? AND w.case_id = ?",
        (tx.tenant()?, case),
        |row| Ok(Amount { reports: row.get(0)?, copies: row.get(1)? }),
    )?;
    Ok(found.unwrap_or(Amount { reports: 0, copies: 0 }))
}

/// A case that keeps files of reports, or kept them until someone removed them.
pub struct Shelf {
    pub case_id: String,
    pub title: String,
    pub kept: Amount,
    pub gone: Amount,
    pub until: Option<At>,
    pub blockers: Vec<Blocker>,
}

/// Cases of the workspace with reports that have, or had, files. One hidden by whoever runs the
/// installation does not exist for anyone else.
const SHELVES: &str = "WITH one AS (
        SELECT w.case_id, count(*) - count(m.report_id) AS kept, count(m.report_id) AS gone,
            count(d.report_id) FILTER (WHERE m.report_id IS NULL) AS kept_copies,
            count(d.report_id) FILTER (WHERE m.report_id IS NOT NULL) AS gone_copies
        FROM work_report w
        JOIN reports_report_request r ON r.report_id = w.report_id
        LEFT JOIN report_removal_member m ON m.report_id = w.report_id
        LEFT JOIN report_derivative d ON d.report_id = w.report_id
        WHERE w.tenant_id = :tenant AND r.status IN ('ready_for_review', 'released')
        GROUP BY w.case_id),
     shelf AS (
        SELECT c.case_id, c.title, fold(c.title) AS name,
            one.kept, one.gone, one.kept_copies, one.gone_copies,
            coalesce(l.access, 'active') AS access, l.retain_until,
            coalesce(cpdi_utc_deadline(l.retain_until), '9999') AS deadline,
            EXISTS (SELECT 1 FROM lifecycle_hold h WHERE h.tenant_id = c.tenant_id
                AND h.case_id = c.case_id AND h.released_at IS NULL) AS held
        FROM one
        JOIN cases_case c ON c.tenant_id = :tenant AND c.case_id = one.case_id
        LEFT JOIN lifecycle_case l ON l.tenant_id = c.tenant_id AND l.case_id = c.case_id
        WHERE instr(fold(c.title), fold(:query)) > 0
          AND NOT EXISTS (SELECT 1 FROM cases_active_quarantine q
            WHERE q.tenant_id = c.tenant_id AND q.case_id = c.case_id)),
     placed AS (
        SELECT *, access = 'restricted' AND NOT held
            AND deadline <= cpdi_utc_deadline(:now) AS due FROM shelf)";

/// How many cases there are in each situation.
pub fn counts(tx: &Tx, query: &str) -> Result<[i64; 3]> {
    tx.require("case:lifecycle")?;
    let found = tx.one(
        &format!(
            "{SHELVES} SELECT count(*) FILTER (WHERE kept > 0 AND due),
                count(*) FILTER (WHERE kept > 0 AND NOT due),
                count(*) FILTER (WHERE gone > 0) FROM placed"
        ),
        named_params! {":tenant": tx.tenant()?, ":query": query, ":now": tx.now()},
        |row| Ok([row.get(0)?, row.get(1)?, row.get(2)?]),
    )?;
    Ok(found.unwrap_or_default())
}

/// Cases in one situation, starting with the date that comes first.
pub fn shelves(
    tx: &Tx,
    query: &str,
    standing: Standing,
    cursor: Option<&str>,
    limit: usize,
) -> Result<Page<Shelf>> {
    tx.require("case:lifecycle")?;
    let (tenant, now) = (tx.tenant()?, tx.now());
    let scope = format!("reports-kept:{tenant}:{}", &digest(&(query, standing))[..16]);
    let anchor = cursor_decode(cursor, &scope)?.unwrap_or_default();
    let rows = tx.all(
        &format!(
            "{SHELVES} SELECT case_id, title, kept, gone, retain_until, access, held, deadline, name,
                kept_copies, gone_copies
             FROM placed
             WHERE CASE :standing WHEN 'listos' THEN kept > 0 AND due
                    WHEN 'conservados' THEN kept > 0 AND NOT due ELSE gone > 0 END
               AND (:deadline IS NULL OR (deadline, name, case_id) > (:deadline, :name, :case))
             ORDER BY deadline, name, case_id LIMIT :limit"
        ),
        named_params! {
            ":tenant": tenant, ":query": query, ":now": now, ":standing": standing,
            ":deadline": anchor.first(), ":name": anchor.get(1), ":case": anchor.get(2),
            ":limit": limit as i64 + 1,
        },
        |row| {
            let until = row.get(4)?;
            let (kept, gone): (i64, i64) = (row.get(2)?, row.get(3)?);
            let (kept_copies, gone_copies) = (row.get(9)?, row.get(10)?);
            let shelf = Shelf {
                case_id: row.get(0)?,
                title: row.get(1)?,
                kept: Amount { reports: kept - kept_copies, copies: kept_copies },
                gone: Amount { reports: gone - gone_copies, copies: gone_copies },
                until,
                blockers: Blocker::of(row.get(5)?, until, row.get(6)?, now),
            };
            Ok((shelf, row.get::<_, String>(7)?, row.get::<_, String>(8)?))
        },
    )?;
    Ok(Page::from_rows(rows, limit, &scope, |(shelf, deadline, name)| {
        vec![deadline.clone(), name.clone(), shelf.case_id.clone()]
    })
    .map(|(shelf, ..)| shelf))
}

/// A report with files, and what removing it would take.
pub struct Kept {
    pub report_id: String,
    pub revision: i64,
    pub by: String,
    pub at: At,
    pub plan: Result<Plan>,
    parent: Option<String>,
}

/// An original and the copies that would go with it.
pub struct Family {
    pub report: Kept,
    pub copies: Vec<Kept>,
}

impl Family {
    /// A copy that stands on its own, because its original is not here.
    pub fn is_copy(&self) -> bool {
        self.report.parent.is_some()
    }
}

/// Everything about the files of the reports of one case.
pub struct CaseReports {
    pub title: String,
    pub lifecycle: Lifecycle,
    pub blockers: Vec<Blocker>,
    /// Newest first.
    pub families: Vec<Family>,
    /// Removals already ordered, newest first.
    pub removals: Vec<Progress>,
    /// Whether the case keeps more reports than the ones here.
    pub more: bool,
}

pub fn of_case(tx: &Tx, case: &str) -> Result<CaseReports> {
    let lifecycle = lifecycle::get(tx, case)?;
    let title: Option<String> = tx.value(
        "SELECT title FROM cases_case c WHERE tenant_id = ?1 AND case_id = ?2
           AND NOT EXISTS (SELECT 1 FROM cases_active_quarantine q
            WHERE q.tenant_id = c.tenant_id AND q.case_id = c.case_id)",
        (tx.tenant()?, case),
    )?;
    let mut kept = kept(tx, case)?;
    let more = kept.len() > MOST;
    kept.truncate(MOST);
    let (copies, originals): (Vec<_>, Vec<_>) =
        kept.into_iter().partition(|one| one.parent.is_some());
    let mut families: Vec<_> =
        originals.into_iter().map(|report| Family { report, copies: Vec::new() }).collect();
    for copy in copies {
        let parent =
            families.iter_mut().find(|one| Some(&one.report.report_id) == copy.parent.as_ref());
        match parent {
            Some(family) => family.copies.push(copy),
            None => families.push(Family { report: copy, copies: Vec::new() }),
        }
    }
    Ok(CaseReports {
        title: title
            .ok_or_else(|| Error::missing("CASE_NOT_FOUND", "Ese caso no existe en tu espacio."))?,
        blockers: Blocker::all(&lifecycle, tx.now()),
        lifecycle,
        families,
        removals: removals(tx, case)?,
        more,
    })
}

/// Reports of a case that still have files, newest first.
fn kept(tx: &Tx, case: &str) -> Result<Vec<Kept>> {
    let rows = tx.all(
        "SELECT w.report_id, w.revision, r.requested_by, w.requested_at, d.parent_report_id
         FROM work_report w JOIN reports_report_request r ON r.report_id = w.report_id
         LEFT JOIN report_derivative d ON d.report_id = w.report_id
         WHERE w.tenant_id = ? AND w.case_id = ? AND r.status IN ('ready_for_review', 'released')
           AND NOT EXISTS (SELECT 1 FROM report_removal_member m WHERE m.report_id = w.report_id)
         ORDER BY w.requested_at DESC, w.report_id LIMIT ?",
        (tx.tenant()?, case, MOST as i64 + 1),
        |row| Ok((row.get::<_, String>(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?)),
    )?;
    let kept = rows.into_iter().map(|(report_id, revision, by, at, parent)| {
        let plan = plan(tx, &report_id);
        Kept { report_id, revision, by, at, plan, parent }
    });
    Ok(kept.collect())
}

fn removals(tx: &Tx, case: &str) -> Result<Vec<Progress>> {
    let ordered = tx.values::<String>(
        "SELECT sha256 FROM report_removal_admission WHERE tenant_id = ? AND case_id = ?
         ORDER BY payload_json ->> '$.created_at' DESC,
            payload_json ->> '$.plan.family[0].case_revision' DESC,
            payload_json ->> '$.plan.parent_preserved', sha256",
        (tx.tenant()?, case),
    )?;
    ordered.iter().map(|removal| status(tx, removal)).collect()
}

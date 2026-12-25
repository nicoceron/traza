//! Whether a link opens today, and what the workspace knows about it.

use traza_cases::folder;
use traza_db::Tx;
use traza_kit::{At, Result};

use super::{NEWEST, ROW, Share, SharedFile, changed, described, extract, guest_id, read, row};
use crate::issued::{self, State};

/// Whether a link opens today.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Standing {
    Open,
    Withdrawn(At),
    Ended,
    /// It has time left, but something it depends on changed.
    Blocked(&'static str),
}

/// A link as the people of the workspace see it.
pub struct Link {
    pub share: Share,
    pub standing: Standing,
    /// How many times someone opened it, and the last one.
    pub opened: i64,
    pub last: Option<At>,
}

/// The links of one report, newest first.
pub fn links(tx: &Tx, report: &str) -> Result<Vec<Link>> {
    tx.require("report:share")?;
    let rows = tx.all(
        &format!("{ROW} WHERE tenant_id = ? AND report_id = ? {NEWEST} LIMIT 100"),
        (tx.tenant()?, report),
        row,
    )?;
    let mut links = Vec::new();
    for share in rows.into_iter().map(read) {
        let share = share?;
        let (opened, last) = openings(tx, &share)?;
        links.push(Link { standing: standing(tx, &share)?, share, opened, last });
    }
    Ok(links)
}

/// The links of a case that someone outside could still open.
pub fn open_in(tx: &Tx, case: &str) -> Result<Vec<Share>> {
    tx.require("report:share")?;
    let rows = tx.all(
        &format!(
            "{ROW} WHERE tenant_id = ? AND case_id = ? AND revoked_at IS NULL
               AND cpdi_utc_deadline(expires_at) > cpdi_utc_deadline(?)
             ORDER BY expires_at LIMIT 100"
        ),
        (tx.tenant()?, case, tx.now()),
        row,
    )?;
    let mut open = Vec::new();
    for share in rows.into_iter().map(read) {
        let share = share?;
        if standing(tx, &share)? == Standing::Open {
            open.push(share);
        }
    }
    Ok(open)
}

fn standing(tx: &Tx, share: &Share) -> Result<Standing> {
    if let Some(at) = share.revoked_at {
        return Ok(Standing::Withdrawn(at));
    }
    if share.expires_at <= tx.now() {
        return Ok(Standing::Ended);
    }
    match alive(tx, share) {
        Ok(_) => Ok(Standing::Open),
        Err(error) if error.status() >= 500 => Err(error),
        Err(_) if allowed(tx, share).is_err() => {
            Ok(Standing::Blocked("Quien lo creó ya no puede compartir informes."))
        }
        Err(_) => Ok(Standing::Blocked("El informe ya no está como cuando se compartió.")),
    }
}

fn openings(tx: &Tx, share: &Share) -> Result<(i64, Option<At>)> {
    let found = tx.one(
        "SELECT count(*), max(created_at) FROM audit_audit_event
         WHERE tenant_scope = ? AND resource_type = 'case_lifecycle' AND resource_id = ?
           AND principal_id = ?
           AND json_extract(payload_json, '$.event.event_type') = 'report_share_exchanged'",
        (tx.tenant()?, &*share.case_id, guest_id(share)),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    Ok(found.unwrap_or_default())
}

/// Whoever made the link must still be able to share it.
fn allowed(tx: &Tx, share: &Share) -> Result<()> {
    let (person, _) = tx.member(&share.created_by)?;
    let can = ["report:share", "report:read", "case:read"].iter().all(|needed| person.can(needed));
    if can { Ok(()) } else { Err(changed("SHARE_GRANTOR_REVOKED")) }
}

/// The report behind a link, exactly as it was shared. Fails when anything it depends on is not
/// the same.
pub(super) fn alive(tx: &Tx, share: &Share) -> Result<State> {
    issued::available(tx, &share.report_id)?;
    folder::visible(tx, &share.case_id)?;
    allowed(tx, share)?;
    let bound = issued::bound(tx, &share.report_id)?;
    let (state, _) = issued::state::load(tx, &share.report_id)?;
    let same = |file: &SharedFile| {
        let now = state.file(file.kind.into()).map(|now| described(file.kind, now));
        now.is_some_and(|now| now.is_ok_and(|now| now == *file))
    };
    let whole = bound.is_some_and(|bound| {
        bound.case_id == *share.case_id && bound.revision == share.case_revision
    }) && state.version == share.report_version
        && extract(tx, &state)? == share.derivative
        && share.artifacts.iter().all(same);
    if whole { Ok(state) } else { Err(changed("SHARE_REPORT_CHANGED")) }
}

//! The decision that a case had before something reopened it.

use traza_db::Tx;
use traza_kit::Result;

use crate::{Cases, work::Revision};

/// A version of a case that somebody had decided, and why the next one waits again.
pub struct Undone {
    pub work: Revision,
    /// Nothing when a person left it pending on purpose.
    pub reason: Option<String>,
}

impl Cases {
    /// The last decision of a case that waits for one.
    pub fn undone(&self, tx: &Tx, case: &str) -> Result<Option<Undone>> {
        tx.require("case:read")?;
        let row = tx.one(
            "SELECT d.revision, n.payload_json ->> '$.reopened_reason'
             FROM work_revision d JOIN work_revision n
               ON n.tenant_id = d.tenant_id AND n.case_id = d.case_id AND n.revision = d.revision + 1
             WHERE d.tenant_id = ? AND d.case_id = ?
               AND d.payload_json ->> '$.content.decision.disposition' <> 'pending'
             ORDER BY d.revision DESC LIMIT 1",
            (tx.tenant()?, case),
            |row| Ok((row.get::<_, i64>(0)?, row.get::<_, Option<String>>(1)?)),
        )?;
        let Some((revision, reason)) = row else { return Ok(None) };
        Ok(Some(Undone { work: self.load(tx, case, Some(revision))?, reason }))
    }
}

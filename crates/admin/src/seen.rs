//! Which answers the person who asked has already read.

use traza_db::Tx;
use traza_kit::Result;

/// Answers that the help page shows at once.
const SHOWN: i64 = 20;

/// The last word about each request and each suggestion of a person, when it is somebody else's.
const LAST: &str = "FROM (
        SELECT 0 AS idea, r.request_id AS subject_id, r.revision, r.actor_id,
                r.status = 'waiting_on_customer' AS owed,
                json_extract(r.payload_json, '$.updated_at') AS answered_at,
                json_extract(r.payload_json, '$.submission.summary') AS title
            FROM support_request_revision r
            WHERE r.tenant_id = ?1 AND r.submitted_by = ?2 AND r.revision = (
                SELECT MAX(x.revision) FROM support_request_revision x
                WHERE x.tenant_id = r.tenant_id AND x.request_id = r.request_id)
        UNION ALL
        SELECT 1, s.suggestion_id, s.revision, s.actor_id, 0, s.updated_key,
                json_extract(s.payload_json, '$.text')
            FROM suggestion_revision s
            WHERE s.tenant_id = ?1 AND s.submitted_by = ?2 AND s.revision = (
                SELECT MAX(x.revision) FROM suggestion_revision x
                WHERE x.suggestion_id = s.suggestion_id)
     ) last
     LEFT JOIN support_seen seen ON seen.tenant_id = ?1 AND seen.subject_id = last.subject_id
     WHERE last.actor_id <> ?2";
const UNREAD: &str = "last.revision > COALESCE(seen.revision, 0)";

/// An answer that this person still has to read, or to reply to.
pub struct Answer {
    /// It is about a suggestion and not about a request for help.
    pub idea: bool,
    pub subject: String,
    /// What the person wrote.
    pub about: String,
    /// It asks for something, so it stays here after it was read.
    pub owed: bool,
}

/// How many answers this person has not opened.
pub fn unread(tx: &Tx) -> Result<i64> {
    let sql = format!("SELECT COUNT(*) {LAST} AND {UNREAD}");
    tx.count(&sql, (tx.tenant()?, tx.principal_id()?))
}

/// The answers that this person should open, the newest first.
pub fn answers(tx: &Tx) -> Result<Vec<Answer>> {
    tx.all(
        &format!(
            "SELECT last.idea, last.subject_id, last.title, last.owed {LAST}
               AND (last.owed OR {UNREAD})
             ORDER BY cpdi_utc_deadline(last.answered_at) DESC LIMIT ?3"
        ),
        (tx.tenant()?, tx.principal_id()?, SHOWN),
        |row| {
            Ok(Answer {
                idea: row.get(0)?,
                subject: row.get(1)?,
                about: row.get(2)?,
                owed: row.get(3)?,
            })
        },
    )
}

/// Remembers that whoever asked has read everything up to one version.
pub fn read(tx: &Tx, subject: &str, revision: i64) -> Result<()> {
    tx.run(
        "INSERT INTO support_seen VALUES (?1, ?2, ?3)
         ON CONFLICT(tenant_id, subject_id) DO UPDATE SET revision = MAX(revision, ?3)",
        (tx.tenant()?, subject, revision),
    )?;
    Ok(())
}

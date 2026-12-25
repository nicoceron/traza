//! Every version of every change, sealed when it was written. The inbox reads from it, so that
//! its pages do not move while somebody goes through them.

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::folder::VISIBLE;
use traza_db::Tx;
use traza_kit::{
    At, Error, Page, Result, canonical, choice, cursor_decode, cursor_encode, digest,
    rusqlite::{self, Row},
    sha256,
};

use super::{Change, State, get, not_kept};
use crate::{
    store::{self, READ},
    webhook,
};

/// Name of the cursors of the inbox and of the history of one change.
const CURSOR: &str = "change-inbox-v1";

choice! {
    /// What happened to a change in each version.
    pub enum Happened {
        Baseline = "legacy_baseline" => "Guardado antes de llevar historial",
        Detected = "detected" => "Encontrado",
        Reviewed = "reviewed" => "Revisado",
        Recurred = "recurred" => "Encontrado de nuevo",
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Entry {
    pub tenant_id: String,
    pub change_id: String,
    pub case_id: String,
    pub version: i64,
    pub event: Happened,
    pub principal_id: Option<String>,
    pub recorded_at: Option<At>,
    pub state: State,
    pub owner: String,
    pub receipt: Option<String>,
    pub acknowledged_by: Option<String>,
    pub acknowledged_at: Option<At>,
    pub before_revision: i64,
    pub after_revision: i64,
    pub change_sha256: String,
    pub sha256: String,
}

/// One kept version with the entry that seals it.
#[derive(Debug, Clone, Serialize)]
pub struct Kept {
    pub entry: Entry,
    pub value: Change,
}

impl Entry {
    /// Seals a version. `text` is the change exactly as it is stored.
    fn new(
        tenant: &str,
        change: &Change,
        text: &str,
        event: Happened,
        who: Option<&str>,
        when: Option<At>,
    ) -> Result<Self> {
        let body = json!({
            "tenant_id": tenant,
            "change_id": change.change_id,
            "case_id": change.case_id,
            "version": change.version,
            "event": event,
            "principal_id": who,
            "recorded_at": when,
            "state": change.state,
            "owner": change.owner,
            "receipt": change.receipt,
            "acknowledged_by": change.acknowledged_by,
            "acknowledged_at": change.acknowledged_at,
            "before_revision": change.before.case_revision,
            "after_revision": change.after.case_revision,
            "change_sha256": sha256(text),
        });
        let (sealed, _) = traza_kit::canon::seal(body, "sha256");
        Ok(serde_json::from_value(sealed)?)
    }
}

/// Keeps a version. What a watch found also goes out as a message, in the same transaction.
pub fn record(tx: &Tx, change: &Change, event: Happened) -> Result<()> {
    let (tenant, who) = (tx.tenant()?, tx.principal_id()?);
    let text = canonical(change);
    let entry = Entry::new(tenant, change, &text, event, Some(who), Some(tx.now()))?;
    tx.run(
        "INSERT INTO repeat_change_revision
            (tenant_id, change_id, version, case_id, state, owner, event, principal_id,
             recorded_at, payload_json, sha256)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tenant,
            &change.change_id,
            change.version,
            &change.case_id,
            change.state,
            &change.owner,
            event,
            who,
            tx.now(),
            &text,
            &entry.sha256,
        ),
    )?;
    if matches!(event, Happened::Detected | Happened::Recurred) {
        webhook::queue::change(tx, &Kept { entry, value: change.clone() })?;
    }
    Ok(())
}

/// A version as its row has it.
struct Stored {
    event_id: i64,
    change_id: String,
    version: i64,
    case_id: String,
    state: State,
    owner: String,
    event: Happened,
    who: Option<String>,
    when: Option<At>,
    text: String,
    sha256: Option<String>,
}

const COLUMNS: &str = "h.event_id, h.change_id, h.version, h.case_id, h.state, h.owner, h.event,
    h.principal_id, h.recorded_at, h.payload_json, h.sha256";

fn stored(row: &Row) -> rusqlite::Result<Stored> {
    Ok(Stored {
        event_id: row.get(0)?,
        change_id: row.get(1)?,
        version: row.get(2)?,
        case_id: row.get(3)?,
        state: row.get(4)?,
        owner: row.get(5)?,
        event: row.get(6)?,
        who: row.get(7)?,
        when: row.get(8)?,
        text: row.get(9)?,
        sha256: row.get(10)?,
    })
}

impl Stored {
    /// Checks that nobody touched the version since it was sealed.
    fn verified(&self, tenant: &str) -> Result<Kept> {
        let value: Change = serde_json::from_str(&self.text)?;
        let same = value.change_id == self.change_id
            && value.version == self.version
            && value.case_id == self.case_id
            && value.state == self.state
            && value.owner == self.owner;
        let entry =
            Entry::new(tenant, &value, &self.text, self.event, self.who.as_deref(), self.when)?;
        let sealed =
            self.event == Happened::Baseline || self.sha256.as_ref() == Some(&entry.sha256);
        if same && sealed {
            return Ok(Kept { entry, value });
        }
        Err(Error::integrity(
            "CHANGE_HISTORY_INVALID",
            "Una versión guardada de este cambio no coincide con su sello.",
        ))
    }
}

/// Where a reader is: the last thing that had happened when they opened the list, and the last
/// one they saw.
struct Window {
    scope: String,
    snapshot: i64,
    last: i64,
}

impl Window {
    fn open(tx: &Tx, cursor: &str, mut asked: serde_json::Value) -> Result<Self> {
        let tenant = tx.tenant()?;
        asked["tenant"] = json!(tenant);
        asked["actor"] = json!(tx.principal_id()?);
        let scope = digest(&asked);
        let highest = tx.count(
            "SELECT COALESCE(MAX(event_id), 0) FROM repeat_change_revision WHERE tenant_id = ?",
            [tenant],
        )?;
        let Some(values) = cursor_decode(Some(cursor), CURSOR)? else {
            return Ok(Self { scope, snapshot: highest, last: highest + 1 });
        };
        let place = match &values[..] {
            [of, snapshot, last] if *of == scope => snapshot.parse().ok().zip(last.parse().ok()),
            _ => None,
        };
        let (snapshot, last) = place.ok_or_else(|| {
            Error::invalid(
                "CURSOR_SCOPE_MISMATCH",
                "La página solicitada pertenece a otra búsqueda.",
            )
        })?;
        if !(0 < last && last <= snapshot && snapshot <= highest) {
            return Err(Error::invalid("CURSOR_INVALID", "La página solicitada no es válida."));
        }
        Ok(Self { scope, snapshot, last })
    }

    fn page<T>(
        &self,
        tenant: &str,
        mut rows: Vec<Stored>,
        limit: usize,
        part: impl Fn(Kept) -> T,
    ) -> Result<Page<T>> {
        let more = rows.len() > limit;
        rows.truncate(limit);
        let next = rows.last().filter(|_| more).map(|row| {
            let place = [self.scope.clone(), self.snapshot.to_string(), row.event_id.to_string()];
            cursor_encode(CURSOR, &place)
        });
        let items = rows.iter().map(|row| row.verified(tenant).map(&part));
        Ok(Page { items: items.collect::<Result<_>>()?, next_cursor: next })
    }
}

/// Which changes to list.
#[derive(Debug, Clone, Default)]
pub struct Filter<'a> {
    pub state: Option<State>,
    pub owner: &'a str,
    pub case: &'a str,
}

/// Changes of the workspace, what happened last first.
pub fn inbox(tx: &Tx, filter: &Filter, cursor: &str, limit: usize) -> Result<Page<Change>> {
    let tenant = store::scope(tx, READ)?;
    let state = filter.state.map(State::as_str);
    let asked = json!({
        "state": state.unwrap_or("all"), "owner": filter.owner, "case_id": filter.case
    });
    let window = Window::open(tx, cursor, asked)?;
    let rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM repeat_change_revision h
             JOIN cases_case c ON c.tenant_id = h.tenant_id AND c.case_id = h.case_id
             WHERE h.tenant_id = ?1 AND h.event_id < ?2 AND h.event_id <= ?3
               AND NOT EXISTS (SELECT 1 FROM repeat_change_revision newer
                   WHERE newer.tenant_id = h.tenant_id AND newer.change_id = h.change_id
                     AND newer.event_id > h.event_id AND newer.event_id <= ?3)
               AND (?4 IS NULL OR h.state = ?4) AND (?5 = '' OR h.owner = ?5)
               AND (?6 = '' OR h.case_id = ?6) AND {VISIBLE}
             ORDER BY h.event_id DESC LIMIT ?7"
        ),
        (tenant, window.last, window.snapshot, state, filter.owner, filter.case, limit as i64 + 1),
        stored,
    )?;
    window.page(tenant, rows, limit, |kept| kept.value)
}

/// How many changes wait for somebody.
pub fn waiting(tx: &Tx) -> Result<i64> {
    let tenant = store::scope(tx, READ)?;
    tx.count(
        &format!(
            "SELECT COUNT(*) FROM repeat_change h
             JOIN cases_case c ON c.tenant_id = h.tenant_id
               AND c.case_id = h.payload_json ->> '$.case_id'
             WHERE h.tenant_id = ? AND h.payload_json ->> '$.state' = 'open' AND {VISIBLE}"
        ),
        [tenant],
    )
}

/// What happened to one change, the last thing first.
pub fn of_change(tx: &Tx, id: &str, cursor: &str, limit: usize) -> Result<Page<Entry>> {
    get(tx, id)?;
    let tenant = tx.tenant()?;
    let window = Window::open(tx, cursor, json!({"history": id}))?;
    let rows = tx.all(
        &format!(
            "SELECT {COLUMNS} FROM repeat_change_revision h
             WHERE h.tenant_id = ? AND h.change_id = ? AND h.event_id < ? AND h.event_id <= ?
             ORDER BY h.event_id DESC LIMIT ?"
        ),
        (tenant, id, window.last, window.snapshot, limit as i64 + 1),
        stored,
    )?;
    window.page(tenant, rows, limit, |kept| kept.entry)
}

/// One version of a change, checked against its seal.
pub fn version(tx: &Tx, id: &str, version: i64) -> Result<Kept> {
    get(tx, id)?;
    sealed(tx, id, version)?.ok_or_else(not_kept)
}

/// The same without asking who reads it, for the messages about it.
pub fn sealed(tx: &Tx, id: &str, version: i64) -> Result<Option<Kept>> {
    let tenant = tx.tenant()?;
    let row = tx.one(
        &format!(
            "SELECT {COLUMNS} FROM repeat_change_revision h
             WHERE h.tenant_id = ? AND h.change_id = ? AND h.version = ?"
        ),
        (tenant, id, version),
        stored,
    )?;
    row.map(|row| row.verified(tenant)).transpose()
}

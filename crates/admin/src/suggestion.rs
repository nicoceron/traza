//! What people want Traza to do better, and what was decided about each idea.

use serde::{Deserialize, Serialize};
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{At, Error, Page, Result, Str, choice, text::excerpt, unchecked};
use traza_source::record::Sealed;

use crate::acting::{Acting, Place};

/// Decisions about one idea that a page shows.
const HISTORY: usize = 50;

choice! {
    pub enum State {
        Received = "open" => "Recibida",
        Studying = "in_review" => "En estudio",
        Done = "resolved" => "Hecha",
        Declined = "declined" => "No la haremos",
    }
}

choice! {
    /// How whoever decides sorts the ideas of everybody.
    pub enum Stage {
        Pending = "pendientes" => "Por decidir",
        Ended = "decididas" => "Decididas",
    }
}

impl Stage {
    const fn states(self) -> &'static [State] {
        match self {
            Self::Pending => &[State::Received, State::Studying],
            Self::Ended => &[State::Done, State::Declined],
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Submit {
    pub text: Str<10, 2000>,
    /// Address of the page that the person was looking at.
    #[serde(default)]
    pub page: Option<Str<1, 300>>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decide {
    pub expected_revision: i64,
    pub status: State,
    pub answer: Str<3, 2000>,
}
unchecked!(Submit, Decide);

/// An idea as it stood after one decision.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Suggestion {
    pub schema_version: String,
    pub suggestion_id: String,
    pub tenant_id: String,
    pub revision: i64,
    pub text: String,
    pub page: Option<String>,
    pub status: State,
    pub answer: Option<String>,
    pub submitted_by: String,
    pub submitted_at: At,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<String>,
    pub sha256: String,
}

/// The first line of an idea, short enough to name it.
pub fn title(text: &str) -> String {
    excerpt(text.lines().find(|line| !line.trim().is_empty()).unwrap_or_default(), 90)
}

/// Stored ideas. The object repeats what the columns say, so an edited row does not open.
const READ: &str = "SELECT s.payload_json, s.sha256, json_object(
        'tenant_id', s.tenant_id, 'suggestion_id', s.suggestion_id, 'revision', s.revision,
        'status', s.status, 'submitted_by', s.submitted_by, 'updated_by', s.actor_id,
        'previous_sha256', (SELECT p.sha256 FROM suggestion_revision p
            WHERE p.suggestion_id = s.suggestion_id AND p.revision = s.revision - 1))
    FROM suggestion_revision s";
/// Keeps only the last decision about each idea.
const NEWEST: &str = "s.revision = (SELECT MAX(x.revision) FROM suggestion_revision x
    WHERE x.suggestion_id = s.suggestion_id)";

fn open(rows: &[Sealed]) -> Result<Vec<Suggestion>> {
    let damaged = || {
        Error::integrity(
            "SUGGESTION_INTEGRITY_INVALID",
            "Una sugerencia cambió después de guardarse.",
        )
    };
    rows.iter().map(|row| row.open().ok_or_else(damaged)).collect()
}

fn place(suggestion: &Suggestion) -> Vec<String> {
    vec![suggestion.updated_at.stamp(), suggestion.suggestion_id.clone()]
}

/// Every step of one idea, the newest first. People see their own.
pub fn steps(by: &Acting, id: &str) -> Result<Vec<Suggestion>> {
    let found = open(&by.tx.all(
        &format!(
            "{READ} WHERE s.tenant_id = ?1 AND s.suggestion_id = ?2
               AND (?3 IS NULL OR s.submitted_by = ?3)
             ORDER BY s.revision DESC LIMIT ?4"
        ),
        (by.tx.tenant()?, id, by.only(), HISTORY as i64),
        Sealed::from_row,
    )?)?;
    if found.is_empty() {
        return Err(Error::missing("SUGGESTION_NOT_FOUND", "Esa sugerencia no existe."));
    }
    Ok(found)
}

/// What this person suggested, the latest movement first.
pub fn mine(by: &Acting, cursor: Option<&str>, limit: usize) -> Result<Page<Suggestion>> {
    let scope = format!("suggestions:{}:{}", by.tx.tenant()?, by.person);
    let from = Place::after(cursor, &scope)?;
    let items = open(&by.tx.all(
        &format!(
            "{READ} WHERE s.tenant_id = ?1 AND s.submitted_by = ?2 AND {NEWEST}
               AND (?3 IS NULL OR (s.updated_key, s.suggestion_id) < (?3, ?4))
             ORDER BY s.updated_key DESC, s.suggestion_id DESC LIMIT ?5"
        ),
        (by.tx.tenant()?, &by.person, from.instant, from.id, limit as i64 + 1),
        Sealed::from_row,
    )?)?;
    Ok(Page::from_rows(items, limit, &scope, place))
}

/// Ideas of every workspace. The ones without a decision come oldest first.
pub fn queue(
    tx: &Tx,
    stage: Stage,
    cursor: Option<&str>,
    limit: usize,
) -> Result<Page<Suggestion>> {
    tx.require("support:triage")?;
    let scope = format!("suggestion-queue:{stage}");
    let from = Place::after(cursor, &scope)?;
    let (next, order) = if stage == Stage::Pending { (">", "ASC") } else { ("<", "DESC") };
    let items = open(&tx.all(
        &format!(
            "{READ} WHERE s.status IN (SELECT value FROM json_each(?1)) AND {NEWEST}
               AND (?2 IS NULL OR (s.updated_key, s.suggestion_id) {next} (?2, ?3))
             ORDER BY s.updated_key {order}, s.suggestion_id {order} LIMIT ?4"
        ),
        (serde_json::to_string(stage.states())?, from.instant, from.id, limit as i64 + 1),
        Sealed::from_row,
    )?)?;
    Ok(Page::from_rows(items, limit, &scope, place))
}

/// How many ideas of every workspace are at one stage.
pub fn queued(tx: &Tx, stage: Stage) -> Result<i64> {
    tx.require("support:triage")?;
    tx.count(
        &format!(
            "SELECT COUNT(*) FROM suggestion_revision s
             WHERE s.status IN (SELECT value FROM json_each(?)) AND {NEWEST}"
        ),
        [serde_json::to_string(stage.states())?],
    )
}

/// The workspace where an idea was born. Only whoever decides reaches other ones.
pub fn home(tx: &Tx, id: &str) -> Result<String> {
    if tx.can("support:triage") {
        let sql = "SELECT tenant_id FROM suggestion_revision WHERE suggestion_id = ? LIMIT 1";
        if let Some(tenant) = tx.value(sql, [id])? {
            return Ok(tenant);
        }
    }
    tx.tenant().map(Into::into)
}

/// Saves an idea and returns its identifier.
pub fn submit(by: &Acting, body: &Submit, key: &Key) -> Result<String> {
    let tx = by.tx;
    tx.once_id(key, "suggestion.submit", body, || {
        append(
            by,
            Suggestion {
                schema_version: "suggestion/1".into(),
                suggestion_id: tx.id("suggestion"),
                tenant_id: tx.tenant()?.into(),
                revision: 0,
                text: body.text.to_string(),
                page: body.page.as_ref().map(ToString::to_string),
                status: State::Received,
                answer: None,
                submitted_by: by.person.clone(),
                submitted_at: tx.now(),
                updated_by: String::new(),
                updated_at: tx.now(),
                previous_sha256: None,
                sha256: String::new(),
            },
        )
    })
}

/// Tells the person what will happen with their idea.
pub fn decide(by: &Acting, id: &str, body: &Decide, key: &Key) -> Result<String> {
    if !by.answers {
        by.tx.require("support:triage")?;
    }
    by.tx.once_id(key, &format!("suggestion.decide:{id}"), body, || {
        let prior = steps(by, id)?.swap_remove(0);
        if prior.revision != body.expected_revision {
            return Err(Error::conflict(
                "SUGGESTION_VERSION_CONFLICT",
                "Alguien ya decidió sobre esta sugerencia. Ábrela de nuevo.",
            ));
        }
        append(
            by,
            Suggestion { status: body.status, answer: Some(body.answer.to_string()), ..prior },
        )
    })
}

/// Saves the next step. Its number, its author, its instant and its seal come from here.
fn append(by: &Acting, mut next: Suggestion) -> Result<String> {
    let tx = by.tx;
    next.previous_sha256 = (next.revision > 0).then(|| next.sha256.clone());
    next.revision += 1;
    next.updated_by.clone_from(&by.person);
    next.updated_at = tx.now();
    let (payload, sha256) = sealed(&next, "sha256")?;
    tx.run(
        "INSERT INTO suggestion_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &next.suggestion_id,
            next.revision,
            &next.tenant_id,
            next.status,
            &next.submitted_by,
            &next.updated_by,
            next.updated_at,
            &sha256,
            payload,
        ),
    )?;
    let (kind, verb) = match next.revision {
        1 => ("suggestion.submit", "support:write"),
        _ => ("suggestion.decide", "support:triage"),
    };
    by.audit(
        Event::new(kind, verb, "suggestion", &next.suggestion_id)
            .meta("revision", next.revision)
            .meta("status", next.status)
            .meta("sha256", sha256),
    )?;
    Ok(next.suggestion_id)
}

//! What is kept of a question: how it stands, what it read, what it cost and its answer.

use rust_decimal::Decimal;
use traza_access::plan::{self, Measure};
use traza_cases::folder::{self, VISIBLE};
use traza_db::{Event, Key, Tx};
use traza_kit::{At, Error, Month, Page, Result, canonical, cursor_decode, digest, sha256};

use super::{
    Answer, Ending, PROMPT, Question, READ, RUN, State, Status, Wants,
    desk::Record,
    say::{self, Part},
    tools::Receipt,
};
use crate::query::Hash;

fn missing() -> Error {
    Error::missing("AGENT_RUN_NOT_FOUND", "Esa pregunta no existe o no tienes acceso.")
}

/// What this key already asked, if it asked something. A key is good for one question.
pub fn same(tx: &Tx, key: &Key, question: &Question) -> Result<Option<State>> {
    tx.require(RUN)?;
    let row = tx.one(
        "SELECT request_hash, payload_json FROM agent_agent_run
         WHERE tenant_scope = ? AND principal_id = ? AND idempotency_key_hash = ?",
        (tx.tenant()?, tx.principal_id()?, digest(&key.as_str())),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    )?;
    let Some((asked, payload)) = row else { return Ok(None) };
    if asked != digest(question) {
        return Err(Error::conflict(
            "IDEMPOTENCY_CONFLICT",
            "Esa clave ya se usó para una solicitud distinta.",
        ));
    }
    Ok(Some(serde_json::from_str(&payload)?))
}

/// Keeps a question that somebody will answer.
pub fn begin(tx: &Tx, key: &Key, question: &Question) -> Result<State> {
    tx.require(RUN)?;
    let (tenant, person) = (tx.tenant()?, tx.principal_id()?);
    if let Some(case) = &question.case_id {
        tx.require("case:read")?;
        folder::visible(tx, case)?;
    }
    plan::spend(tx, Measure::Questions, 1)?;
    let state = State {
        agent_run_id: tx.id("agent_run"),
        created_at: tx.now(),
        model: None,
        principal_id: person.into(),
        prompt_version: Some(PROMPT.into()),
        request_hash: Hash::of(question),
        result: None,
        safe_error_code: None,
        status: Status::Pending,
        tenant_id: Some(tenant.into()),
        updated_at: tx.now(),
    };
    let run = &state.agent_run_id;
    tx.run(
        "INSERT INTO agent_agent_run VALUES (?1, ?2, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        (
            run,
            tenant,
            person,
            digest(&key.as_str()),
            &state.request_hash.hex_digest,
            state.status,
            state.updated_at,
            canonical(&state),
        ),
    )?;
    tx.run(
        "INSERT INTO assistant_question
            (agent_run_id, tenant_id, principal_id, question, case_id, wants, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            run,
            tenant,
            person,
            &question.question,
            &question.case_id,
            question.requested_output,
            tx.now(),
        ),
    )?;
    count(tx, 1, Decimal::ZERO)?;
    let event = Event::new("agent.run.created", RUN, "agent_run", run)
        .meta("request_sha256", &state.request_hash.hex_digest)
        .reason(&*question.purpose_code);
    tx.audit(event)?;
    Ok(state)
}

/// Adds to what the workspace has spent this month. Deleting a question does not give it back.
fn count(tx: &Tx, questions: i64, cost: Decimal) -> Result<()> {
    let (month, tenant) = (Month::of(tx.now()).to_string(), tx.tenant()?);
    let before: Option<String> = tx.value(
        "SELECT cost_usd FROM assistant_month WHERE month = ? AND tenant_id = ?",
        (&month, tenant),
    )?;
    let total = amount(before.as_deref())? + cost;
    tx.run(
        "INSERT INTO assistant_month VALUES (?1, ?2, ?3, ?4) ON CONFLICT(month, tenant_id)
         DO UPDATE SET questions = questions + ?3, cost_usd = ?4",
        (month, tenant, questions, total.to_string()),
    )?;
    Ok(())
}

fn amount(kept: Option<&str>) -> Result<Decimal> {
    kept.map_or(Ok(Decimal::ZERO), |text| text.parse().map_err(Error::internal))
}

/// A question that is still being answered. Its person may delete it meanwhile.
fn open(tx: &Tx, run: &str) -> Result<Option<State>> {
    let state: Option<State> = tx.doc(
        "SELECT payload_json FROM agent_agent_run WHERE tenant_id = ? AND agent_run_id = ?",
        (tx.tenant()?, run),
    )?;
    Ok(state.filter(|state| state.status.going()))
}

fn save(tx: &Tx, state: &State) -> Result<()> {
    tx.run_one(
        "UPDATE agent_agent_run SET status = ?, updated_at = ?, payload_json = ?
         WHERE agent_run_id = ?",
        (state.status, state.updated_at, canonical(state), &state.agent_run_id),
        missing,
    )
}

/// Says that somebody began to answer. `false` when there is nothing left to answer.
pub fn take(tx: &Tx, run: &str) -> Result<bool> {
    let Some(state) = open(tx, run)? else { return Ok(false) };
    save(tx, &State { status: Status::Running, updated_at: tx.now(), ..state })?;
    Ok(true)
}

/// Adds the cost of a turn, and says how much the question has cost. `None` when it is gone.
pub fn spend(tx: &Tx, run: &str, cost: Decimal) -> Result<Option<Decimal>> {
    count(tx, 0, cost)?;
    let before: Option<String> =
        tx.value("SELECT cost_usd FROM assistant_question WHERE agent_run_id = ?", [run])?;
    let (Some(before), Some(state)) = (before, open(tx, run)?) else { return Ok(None) };
    let total = amount(Some(&before))? + cost;
    tx.run(
        "UPDATE assistant_question SET cost_usd = ? WHERE agent_run_id = ?",
        (total.to_string(), run),
    )?;
    save(tx, &State { updated_at: tx.now(), ..state })?;
    Ok(Some(total))
}

/// Keeps what a reader was asked and the files that it opened, cited later or not.
pub fn note(tx: &Tx, run: &str, receipt: &Receipt, files: &[String]) -> Result<()> {
    let Some(state) = open(tx, run)? else { return Err(missing()) };
    tx.run(
        "INSERT INTO agent_tool_call VALUES (?1, ?2,
            (SELECT count(*) + 1 FROM agent_tool_call WHERE agent_run_id = ?2), ?3)",
        (tx.id("tool_call"), run, canonical(receipt)),
    )?;
    for file in files {
        tx.run("INSERT OR IGNORE INTO assistant_read VALUES (?, ?, ?)", (run, tx.tenant()?, file))?;
    }
    save(tx, &State { updated_at: tx.now(), ..state })
}

pub fn finish(tx: &Tx, run: &str, ending: &Ending) -> Result<()> {
    let Some(mut state) = open(tx, run)? else { return Ok(()) };
    let spent = tx.one(
        "SELECT q.cost_usd, (SELECT count(*) FROM agent_tool_call t
            WHERE t.agent_run_id = q.agent_run_id)
         FROM assistant_question q WHERE q.agent_run_id = ?",
        [run],
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?)),
    )?;
    let (cost, calls) = spent.ok_or_else(missing)?;
    let took = (*tx.now() - *state.created_at).num_milliseconds();
    state.updated_at = tx.now();
    state.status = ending.status;
    state.safe_error_code.clone_from(&ending.reason);
    state.model.clone_from(&ending.model);
    state.result = Some(Answer {
        agent_run_id: run.into(),
        answer_markdown: say::markdown(&ending.parts, &ending.records),
        caveats: ending.caveats.clone(),
        claims: say::claims(&ending.parts, run),
        duration_ms: took.unsigned_abs(),
        estimated_cost_usd: amount(Some(&cost))?.round_dp(6).normalize(),
        evidence: ending.records.iter().map(|one| one.evidence(run)).collect::<Result<_>>()?,
        model: ending.model.clone().unwrap_or_default(),
        prompt_version: PROMPT.into(),
        status: ending.status,
        tool_call_count: calls.unsigned_abs(),
        unresolved_questions: ending.unresolved.clone(),
    });
    save(tx, &state)?;
    tx.run(
        "UPDATE assistant_question SET parts_json = ?, sample = ? WHERE agent_run_id = ?",
        (canonical(&ending.parts), ending.sample, run),
    )?;
    for (at, record) in ending.records.iter().enumerate() {
        let payload = canonical(record);
        tx.run(
            "INSERT INTO assistant_record VALUES (?, ?, ?, ?, ?)",
            (run, &record.record_id, at as i64 + 1, &payload, sha256(&payload)),
        )?;
    }
    let event = Event::new("agent.run.ended", RUN, "agent_run", run)
        .meta("status", state.status)
        .meta("calls", calls)
        .meta("cost_usd", cost)
        .meta("code", &state.safe_error_code);
    tx.audit(event)?;
    Ok(())
}

/// A question as other programs follow it. One about a case is only for whoever may open it.
pub fn get(tx: &Tx, run: &str) -> Result<State> {
    tx.require(READ)?;
    let row = tx.one(
        "SELECT r.payload_json, q.case_id FROM agent_agent_run r
         LEFT JOIN assistant_question q ON q.agent_run_id = r.agent_run_id
         WHERE r.tenant_id = ? AND r.agent_run_id = ?",
        (tx.tenant()?, run),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, Option<String>>(1)?)),
    )?;
    let (payload, case) = row.ok_or_else(missing)?;
    if let Some(case) = case {
        tx.require("case:read")?;
        folder::visible(tx, &case).map_err(|_| missing())?;
    }
    Ok(serde_json::from_str(&payload)?)
}

/// A question with everything that a page shows of it.
pub struct Sheet {
    pub state: State,
    pub question: String,
    pub case_id: Option<String>,
    pub wants: Wants,
    pub sample: bool,
    pub parts: Vec<Part>,
    pub receipts: Vec<Receipt>,
    /// The ones that the answer cites, in the order of their numbers.
    pub records: Vec<Record>,
}

pub fn sheet(tx: &Tx, run: &str) -> Result<Sheet> {
    let state = get(tx, run)?;
    let row = tx.one(
        "SELECT question, case_id, wants, sample, parts_json FROM assistant_question
         WHERE agent_run_id = ?",
        [run],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get::<_, String>(4)?)),
    )?;
    let (question, case_id, wants, sample, parts) = row.ok_or_else(missing)?;
    let receipts = tx.docs(
        "SELECT payload_json FROM agent_tool_call WHERE agent_run_id = ? ORDER BY ordinal",
        [run],
    )?;
    let kept = tx.all(
        "SELECT payload_json, sha256 FROM assistant_record WHERE agent_run_id = ?
         ORDER BY ordinal",
        [run],
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    )?;
    let read = |(payload, sha): (String, String)| {
        if sha256(&payload) != sha {
            return Err(Error::integrity(
                "AGENT_RECORD_INTEGRITY_INVALID",
                "Un registro guardado no coincide con su sello. No se muestra.",
            ));
        }
        Ok(serde_json::from_str(&payload)?)
    };
    Ok(Sheet {
        state,
        question,
        case_id,
        wants,
        sample,
        parts: serde_json::from_str(&parts)?,
        receipts,
        records: kept.into_iter().map(read).collect::<Result<_>>()?,
    })
}

#[derive(Debug, Clone)]
pub struct Listed {
    pub agent_run_id: String,
    pub principal_id: String,
    pub question: String,
    pub status: Status,
    pub created_at: At,
}

/// The questions of whoever looks, newest first. Nobody sees the list of somebody else.
pub fn own(tx: &Tx, cursor: Option<&str>, limit: usize) -> Result<Page<Listed>> {
    list(tx, Some(tx.principal_id()?), cursor, limit)
}

/// The questions of everybody, for whoever takes a copy of the whole workspace.
pub fn every(tx: &Tx, cursor: Option<&str>, limit: usize) -> Result<Page<Listed>> {
    list(tx, None, cursor, limit)
}

fn list(tx: &Tx, person: Option<&str>, cursor: Option<&str>, limit: usize) -> Result<Page<Listed>> {
    tx.require(READ)?;
    let tenant = tx.tenant()?;
    let scope = format!("assistant:{tenant}:{}", person.unwrap_or_default());
    let anchor = cursor_decode(cursor, &scope)?.unwrap_or_default();
    let rows = tx.all(
        &format!(
            "SELECT q.agent_run_id, q.principal_id, q.question, r.status, q.created_at
             FROM assistant_question q
             JOIN agent_agent_run r ON r.agent_run_id = q.agent_run_id
             LEFT JOIN cases_case c ON c.tenant_id = q.tenant_id AND c.case_id = q.case_id
             WHERE q.tenant_id = ?1 AND (?2 IS NULL OR q.principal_id = ?2)
               AND (q.case_id IS NULL OR (c.case_id IS NOT NULL AND {VISIBLE}))
               AND (?3 IS NULL OR (q.created_at, q.agent_run_id) < (?3, ?4))
             ORDER BY q.created_at DESC, q.agent_run_id DESC LIMIT ?5"
        ),
        (tenant, person, anchor.first(), anchor.get(1), limit as i64 + 1),
        |row| {
            Ok(Listed {
                agent_run_id: row.get(0)?,
                principal_id: row.get(1)?,
                question: row.get(2)?,
                status: row.get(3)?,
                created_at: row.get(4)?,
            })
        },
    )?;
    let place = |row: &Listed| vec![row.created_at.stamp(), row.agent_run_id.clone()];
    Ok(Page::from_rows(rows, limit, &scope, place))
}

/// Deletes one's own question, with what was read to answer it. If somebody is answering it, they
/// stop.
pub fn delete(tx: &Tx, run: &str) -> Result<()> {
    tx.require(RUN)?;
    tx.run_one(
        "DELETE FROM assistant_question
         WHERE tenant_id = ? AND principal_id = ? AND agent_run_id = ?",
        (tx.tenant()?, tx.principal_id()?, run),
        missing,
    )?;
    tx.audit(Event::new("agent.run.deleted", RUN, "agent_run", run))?;
    Ok(())
}

/// Questions that nobody finished, each with its workspace, that have not moved since `then`.
pub fn unfinished(tx: &Tx, then: At) -> Result<Vec<(String, String)>> {
    tx.all(
        "SELECT q.tenant_id, q.agent_run_id FROM assistant_question q
         JOIN agent_agent_run r ON r.agent_run_id = q.agent_run_id
         WHERE r.status IN ('pending', 'running') AND r.updated_at < ?",
        [then],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
}

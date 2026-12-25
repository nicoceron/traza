//! Investigations, the versions of their plans, and the receipts of what somebody ordered.

use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::json;
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{At, Digest, Error, Page, Result, canon, canonical, choice, digest};
use traza_kit::{
    cursor_decode,
    text::{excerpt, mentions},
};

use crate::{
    attach,
    capability::Context,
    plan::{self, Input, Preview},
    run::{self, Run, State},
};

pub const READ: &str = "investigation:read";
pub const RUN: &str = "investigation:run";
const CURSOR: &str = "investigations:v1";
/// Runs shown with an investigation.
const RUNS: i64 = 20;
/// Investigations that the search box looks through.
const SEARCHED: i64 = 500;

/// One approved version of a plan. It never changes.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PlanVersion {
    pub schema_version: String,
    pub investigation_id: String,
    pub tenant_id: String,
    pub version: i64,
    pub plan: Preview,
    pub approved_by: String,
    pub approved_at: At,
    pub previous_sha256: Option<String>,
    pub sha256: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RunSummary {
    pub run_id: String,
    pub plan_version: i64,
    pub state: State,
    pub created_by: String,
    pub created_at: At,
    pub updated_at: At,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Investigation {
    pub investigation_id: String,
    pub tenant_id: String,
    pub title: String,
    pub created_by: String,
    pub created_at: At,
    pub latest_plan_version: i64,
    pub plan: PlanVersion,
    pub runs: Vec<RunSummary>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Listed {
    pub investigation_id: String,
    pub title: String,
    pub created_by: String,
    pub created_at: At,
    pub latest_plan_version: i64,
    pub latest_run: Option<RunSummary>,
}

choice! {
    pub enum Action {
        Create = "create" => "Se guardó la investigación",
        Revise = "revise" => "Se cambió el plan",
        Start = "start" => "Se empezó",
        Cancel = "cancel" => "Se canceló",
        Resume = "resume" => "Se retomó",
        Attach = "attach" => "Se llevaron resultados a un caso",
    }
}

/// What an order left done, as it answered the first time.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Operation {
    pub action: Action,
    pub investigation: Option<Investigation>,
    pub run: Option<Run>,
    pub attachment: Option<attach::Receipt>,
}

/// What an order can answer with.
pub trait Answer: Clone + Serialize + DeserializeOwned {
    fn wrap(self, action: Action) -> Operation;
    fn unwrap(operation: Operation) -> Option<Self>;
}

macro_rules! answer {
    ($type:ty, $field:ident) => {
        impl Answer for $type {
            fn wrap(self, action: Action) -> Operation {
                let empty = Operation { action, investigation: None, run: None, attachment: None };
                Operation { $field: Some(self), ..empty }
            }

            fn unwrap(operation: Operation) -> Option<Self> {
                operation.$field
            }
        }
    };
}
answer!(Investigation, investigation);
answer!(Run, run);
answer!(attach::Receipt, attachment);

/// The workspace, for someone who may do this in it.
pub fn scope<'a>(tx: &'a Tx, permission: &str) -> Result<&'a str> {
    tx.require(permission)?;
    tx.tenant()
}

pub fn missing() -> Error {
    Error::missing("INVESTIGATION_NOT_FOUND", "Esa investigación no existe o no tienes acceso.")
}

fn damaged<E>(_: E) -> Error {
    Error::integrity(
        "INVESTIGATION_PLAN_INTEGRITY_INVALID",
        "Un plan guardado no coincide con su sello. No se muestra.",
    )
}

/// Runs an order once. The same key gives the same answer to the same person, and nobody else
/// can use it.
pub fn once<T: Answer>(
    tx: &Tx,
    key: &Key,
    action: Action,
    about: &str,
    body: &impl Serialize,
    work: impl FnOnce() -> Result<T>,
) -> Result<T> {
    let tenant = tx.tenant()?;
    let name = if about.is_empty() { action.to_string() } else { format!("{action}:{about}") };
    let request = digest(&json!({"action": name, "body": body}));
    let known = tx.one(
        "SELECT principal_id, request_sha256, result_json FROM investigation_operation
         WHERE tenant_id = ? AND key_hash = ?",
        (tenant, digest(&key.as_str())),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?)),
    )?;
    if let Some((person, stored, result)) = known {
        if person != tx.principal_id()? || stored != request {
            return Err(Error::conflict(
                "INVESTIGATION_OPERATION_CONFLICT",
                "Esa clave ya se usó para otra orden.",
            ));
        }
        let answer = T::unwrap(serde_json::from_str(&result)?);
        return answer.ok_or_else(|| Error::internal("a receipt of another kind"));
    }
    let answer = work()?;
    let receipt = canonical(&answer.clone().wrap(action));
    if receipt.len() > 1_048_576 {
        return Err(Error::internal("receipt over its bound"));
    }
    tx.run(
        "INSERT INTO investigation_operation VALUES (?, ?, ?, ?, ?, ?)",
        (tenant, digest(&key.as_str()), tx.principal_id()?, &request, action, receipt),
    )?;
    Ok(answer)
}

/// The answer an order gave, for somebody who lost it.
pub fn operation(tx: &Tx, key: &str, request: &str) -> Result<Operation> {
    let tenant = scope(tx, READ)?;
    let found = tx.one(
        "SELECT principal_id, request_sha256, result_json FROM investigation_operation
         WHERE tenant_id = ? AND key_hash = ?",
        (tenant, digest(&key)),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?)),
    )?;
    let (person, stored, result) = found.ok_or_else(|| {
        Error::missing("INVESTIGATION_OPERATION_NOT_FOUND", "Esa orden todavía no se guardó.")
    })?;
    if person != tx.principal_id()? || stored != request {
        return Err(Error::conflict(
            "INVESTIGATION_OPERATION_MISMATCH",
            "Esa clave pertenece a otra orden.",
        ));
    }
    Ok(serde_json::from_str(&result)?)
}

pub fn event(name: &str, investigation: &str) -> Event {
    Event::new(&format!("investigation.{name}"), RUN, "investigation", investigation)
        .reason("durable_investigation")
}

/// One version of a plan, the last one when none is named.
pub fn plan(tx: &Tx, id: &str, version: Option<i64>) -> Result<PlanVersion> {
    let tenant = scope(tx, READ)?;
    let latest: Option<i64> = tx.value(
        "SELECT latest_plan_version FROM investigation WHERE tenant_id = ? AND investigation_id = ?",
        (tenant, id),
    )?;
    let version = version.unwrap_or(latest.ok_or_else(missing)?);
    let row = tx.one(
        "SELECT p.payload_json, p.sha256, p.previous_sha256, before.sha256
         FROM investigation_plan_revision p
         LEFT JOIN investigation_plan_revision before ON before.tenant_id = p.tenant_id
           AND before.investigation_id = p.investigation_id AND before.version = p.version - 1
         WHERE p.tenant_id = ? AND p.investigation_id = ? AND p.version = ?",
        (tenant, id, version),
        |row| {
            let links = (row.get::<_, Option<String>>(2)?, row.get::<_, Option<String>>(3)?);
            Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, links))
        },
    )?;
    let (stored, sha, (named, before)) = row.ok_or_else(|| {
        Error::missing("INVESTIGATION_PLAN_NOT_FOUND", "Esa versión del plan no existe.")
    })?;
    canon::verify_sealed(&stored, "sha256", &sha).map_err(damaged)?;
    let plan: PlanVersion = serde_json::from_str(&stored).map_err(damaged)?;
    let place = (plan.tenant_id.as_str(), plan.investigation_id.as_str(), plan.version);
    if place != (tenant, id, version) || named != before || plan.previous_sha256 != before {
        return Err(damaged(()));
    }
    Ok(plan)
}

/// The plan somebody saw, compiled again. If it is not the same any more, they look at it again.
fn approved(input: &Input, seen: &str, context: &Context) -> Result<Preview> {
    let preview = plan::compile(input, context)?;
    if preview.preview_sha256 != seen {
        return Err(Error::conflict(
            "INVESTIGATION_PREVIEW_CHANGED",
            "El plan cambió desde que lo viste. Revísalo de nuevo antes de aprobarlo.",
        ));
    }
    if !preview.executable {
        return Err(Error::invalid(
            "INVESTIGATION_PLAN_EMPTY",
            "Este plan no tiene ningún paso que se pueda hacer.",
        ));
    }
    Ok(preview)
}

fn append(tx: &Tx, id: &str, plan: Preview, prior: Option<&PlanVersion>) -> Result<PlanVersion> {
    let mut value = PlanVersion {
        schema_version: "investigation-plan/1".into(),
        investigation_id: id.into(),
        tenant_id: tx.tenant()?.into(),
        version: prior.map_or(1, |prior| prior.version + 1),
        plan,
        approved_by: tx.principal_id()?.into(),
        approved_at: tx.now(),
        previous_sha256: prior.map(|prior| prior.sha256.clone()),
        sha256: String::new(),
    };
    let (stored, sha) = sealed(&value, "sha256")?;
    tx.run(
        "INSERT INTO investigation_plan_revision VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            &value.tenant_id,
            id,
            value.version,
            &value.approved_by,
            &sha,
            &value.previous_sha256,
            stored,
        ),
    )?;
    value.sha256 = sha;
    Ok(value)
}

/// What somebody sends to approve a plan.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Approve {
    pub input: Input,
    pub preview_sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Revise {
    pub input: Input,
    pub preview_sha256: Digest,
    pub expected_version: i64,
}

pub fn create(tx: &Tx, key: &Key, body: &Approve, context: &Context) -> Result<Investigation> {
    let tenant = scope(tx, RUN)?;
    once(tx, key, Action::Create, "", body, || {
        let preview = approved(&body.input, &body.preview_sha256, context)?;
        let steps = preview.steps.len();
        let id = tx.id("investigation");
        let words = body.input.question.split_whitespace().collect::<Vec<_>>().join(" ");
        tx.run(
            "INSERT INTO investigation VALUES (?, ?, ?, ?, ?, 1)",
            (tenant, &id, excerpt(&words, 500), tx.principal_id()?, tx.now().stamp()),
        )?;
        let plan = append(tx, &id, preview, None)?;
        let event = event("plan_approved", &id);
        tx.audit(event.meta("version", 1).meta("sha256", &plan.sha256).meta("steps", steps))?;
        get(tx, &id, None)
    })
}

pub fn revise(
    tx: &Tx,
    key: &Key,
    id: &str,
    body: &Revise,
    context: &Context,
) -> Result<Investigation> {
    let tenant = scope(tx, RUN)?;
    once(tx, key, Action::Revise, id, body, || {
        let prior = plan(tx, id, None)?;
        if prior.version != body.expected_version {
            return Err(Error::conflict(
                "INVESTIGATION_PLAN_CONFLICT",
                "Alguien cambió el plan mientras lo tenías abierto. Ábrelo de nuevo.",
            ));
        }
        run::idle(tx, id)?;
        let preview = approved(&body.input, &body.preview_sha256, context)?;
        let plan = append(tx, id, preview, Some(&prior))?;
        tx.run(
            "UPDATE investigation SET latest_plan_version = ?
             WHERE tenant_id = ? AND investigation_id = ?",
            (plan.version, tenant, id),
        )?;
        let event = event("plan_revised", id).meta("version", plan.version);
        tx.audit(event.meta("sha256", &plan.sha256).meta("previous", &prior.sha256))?;
        get(tx, id, None)
    })
}

fn runs(tx: &Tx, id: &str, limit: i64) -> Result<Vec<RunSummary>> {
    tx.all(
        "SELECT run_id, plan_version, state, created_by, created_at, updated_at
         FROM investigation_run WHERE tenant_id = ? AND investigation_id = ?
         ORDER BY created_at DESC, run_id DESC LIMIT ?",
        (tx.tenant()?, id, limit),
        |row| {
            Ok(RunSummary {
                run_id: row.get(0)?,
                plan_version: row.get(1)?,
                state: row.get(2)?,
                created_by: row.get(3)?,
                created_at: row.get(4)?,
                updated_at: row.get(5)?,
            })
        },
    )
}

pub fn get(tx: &Tx, id: &str, version: Option<i64>) -> Result<Investigation> {
    let tenant = scope(tx, READ)?;
    let row = tx.one(
        "SELECT title, created_by, created_at, latest_plan_version FROM investigation
         WHERE tenant_id = ? AND investigation_id = ?",
        (tenant, id),
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
    )?;
    let (title, created_by, created_at, latest_plan_version) = row.ok_or_else(missing)?;
    Ok(Investigation {
        investigation_id: id.into(),
        tenant_id: tenant.into(),
        title,
        created_by,
        created_at,
        latest_plan_version,
        plan: plan(tx, id, version)?,
        runs: runs(tx, id, RUNS)?,
    })
}

pub fn list(tx: &Tx, cursor: Option<&str>, limit: usize) -> Result<Page<Listed>> {
    let tenant = scope(tx, READ)?;
    let after = cursor_decode(cursor, CURSOR)?.unwrap_or_default();
    let (at, last) = (after.first(), after.get(1));
    let mut rows = tx.all(
        "SELECT investigation_id, title, created_by, created_at, latest_plan_version
         FROM investigation WHERE tenant_id = ?1 AND (?2 IS NULL OR created_at < ?2
           OR (created_at = ?2 AND investigation_id < ?3))
         ORDER BY created_at DESC, investigation_id DESC LIMIT ?4",
        (tenant, at, last, limit as i64 + 1),
        |row| {
            Ok(Listed {
                investigation_id: row.get(0)?,
                title: row.get(1)?,
                created_by: row.get(2)?,
                created_at: row.get(3)?,
                latest_plan_version: row.get(4)?,
                latest_run: None,
            })
        },
    )?;
    for row in &mut rows {
        row.latest_run = runs(tx, &row.investigation_id, 1)?.pop();
    }
    Ok(Page::from_rows(rows, limit, CURSOR, |row| {
        vec![row.created_at.stamp(), row.investigation_id.clone()]
    }))
}

/// The latest investigations whose question has all these words, with how their last run went.
pub fn about(tx: &Tx, query: &str, limit: usize) -> Result<Vec<(String, String, Option<State>)>> {
    let tenant = scope(tx, READ)?;
    let rows: Vec<(String, String)> = tx.all(
        "SELECT investigation_id, title FROM investigation WHERE tenant_id = ?
         ORDER BY created_at DESC, investigation_id DESC LIMIT ?",
        (tenant, SEARCHED),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    let named = rows.into_iter().filter(|(_, title)| mentions(title, query)).take(limit);
    let state = |id: &str| -> Result<_> { Ok(runs(tx, id, 1)?.pop().map(|run| run.state)) };
    named.map(|(id, title)| Ok((id.clone(), title, state(&id)?))).collect()
}

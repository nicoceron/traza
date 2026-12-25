//! Limits a workspace sets on what it spends each month.

use serde::{Deserialize, Serialize};
use traza_access::plan::{self, Compared, Measure, Use};
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{At, Check, Error, Identifier, Month, Page, Result, Rule, Str, choice, rule};

use crate::{
    record::{self, Sealed},
    usage::{Payer, Refusal, Workflow},
};

const RECEIPTS: &str = "usage_operation";
/// Largest limit that makes sense.
pub(crate) const MOST: i64 = 1_000_000;

/// What a refused run says about itself.
pub(crate) const EXHAUSTED: &str = "USAGE_BUDGET_EXHAUSTED";
/// The limit that comes with the plan of the workspace, beside the ones that it sets itself.
pub(crate) const PLAN: &str = "budget:plan:billable_units";

choice! {
    pub enum Scope {
        Workspace = "workspace" => "Todo el espacio de trabajo",
        Account = "service_account" => "Una clave de acceso",
    }
}

choice! {
    pub enum Metric {
        Units = "billable_units" => "Verificaciones completas",
        Attempts = "run_attempts" => "Intentos",
    }
}

choice! {
    pub enum Standing {
        Within = "within_budget" => "Con cupo",
        Exhausted = "exhausted" => "Sin cupo",
        Open = "no_limit" => "Sin límite",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Budget {
    pub schema_version: String,
    pub budget_id: String,
    pub tenant_id: String,
    pub revision: i64,
    pub scope: Scope,
    pub credential_id: Option<String>,
    pub metric: Metric,
    pub period: String,
    /// `None` means that there is no limit any more.
    pub limit: Option<i64>,
    pub reason: String,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<String>,
    pub sha256: String,
}

/// A budget with what the month has already used of it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Status {
    pub budget: Budget,
    pub period: String,
    pub consumed: i64,
    /// Units of runs that have not finished.
    pub reserved: i64,
    pub remaining: Option<i64>,
    pub state: Standing,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SetBudget {
    #[serde(default)]
    pub expected_revision: Option<i64>,
    pub scope: Scope,
    #[serde(default)]
    pub credential_id: Option<Identifier>,
    pub metric: Metric,
    /// `None` removes the limit. Zero stops every new run.
    pub limit: Option<i64>,
    pub reason: Str<10, 1000>,
}

impl Check for SetBudget {
    fn check(&self) -> Result<(), Rule> {
        rule!(
            (self.scope == Scope::Account) == self.credential_id.is_some(),
            "USAGE_BUDGET_CREDENTIAL_SCOPE",
            "credential_id"
        );
        rule!(
            self.limit.is_none_or(|limit| (0..=MOST).contains(&limit)),
            "USAGE_LIMIT_INVALID",
            "limit"
        );
        Ok(())
    }
}

/// A run asks whether it fits before it starts.
#[derive(Debug, Clone, Serialize)]
pub struct Admission {
    pub period: String,
    pub units: i64,
    pub admitted: bool,
    pub refusal: Option<Refusal>,
    pub budgets: Vec<Status>,
}

pub fn budget_id(scope: Scope, metric: Metric, credential: Option<&str>) -> String {
    format!("budget:{scope}:{}:{metric}", credential.unwrap_or("workspace"))
}

fn damaged() -> Error {
    Error::integrity(
        "USAGE_BUDGET_INTEGRITY_INVALID",
        "Un límite guardado cambió después de guardarse.",
    )
}

fn differs() -> Error {
    Error::conflict("USAGE_OPERATION_MISMATCH", "Esa clave ya se usó para otro límite.")
}

const ROW: &str = "SELECT b.payload_json, b.sha256, json_object(
        'tenant_id', b.tenant_id, 'budget_id', b.budget_id, 'revision', b.revision,
        'scope', b.scope, 'credential_id', b.credential_id, 'metric', b.metric,
        'limit', b.limit_value, 'updated_by', b.actor_id,
        'previous_sha256', (SELECT p.sha256 FROM usage_budget_revision p
            WHERE p.tenant_id = b.tenant_id AND p.budget_id = b.budget_id
              AND p.revision = b.revision - 1))
    FROM usage_budget_revision b WHERE b.tenant_id = ?1";

fn open(rows: &[Sealed]) -> Result<Vec<Budget>> {
    rows.iter().map(|row| row.open().ok_or_else(damaged)).collect()
}

/// Every budget as it stands, in a fixed order.
fn current(tx: &Tx) -> Result<Vec<Budget>> {
    open(&tx.all(
        &format!(
            "{ROW} AND b.revision = (SELECT MAX(x.revision) FROM usage_budget_revision x
                WHERE x.tenant_id = b.tenant_id AND x.budget_id = b.budget_id)
             ORDER BY b.budget_id"
        ),
        [tx.tenant()?],
        Sealed::from_row,
    )?)
}

/// Budgets that a run of this person or account must fit in. The unit named `except` is about
/// to start again, so what it had reserved does not count twice.
pub(crate) fn applicable(tx: &Tx, credential: Option<&str>, except: &str) -> Result<Vec<Status>> {
    current(tx)?
        .into_iter()
        .filter(|budget| {
            budget.scope == Scope::Workspace || budget.credential_id.as_deref() == credential
        })
        .map(|budget| status(tx, budget, Month::of(tx.now()), except))
        .collect()
}

/// Every budget with what a month has used of it.
pub(crate) fn statuses(tx: &Tx, month: Month) -> Result<Vec<Status>> {
    current(tx)?.into_iter().map(|budget| status(tx, budget, month, "")).collect()
}

fn status(tx: &Tx, budget: Budget, month: Month, except: &str) -> Result<Status> {
    let credential = budget.credential_id.as_deref();
    let (consumed, reserved) = spent(tx, credential, budget.metric, month, except)?;
    let remaining = budget.limit.map(|limit| (limit - consumed - reserved).max(0));
    let state = match remaining {
        None => Standing::Open,
        Some(0) => Standing::Exhausted,
        Some(_) => Standing::Within,
    };
    Ok(Status { budget, period: month.to_string(), consumed, reserved, remaining, state })
}

/// What a month has used, and what the runs that have not finished may still use.
fn spent(
    tx: &Tx,
    credential: Option<&str>,
    metric: Metric,
    month: Month,
    except: &str,
) -> Result<(i64, i64)> {
    let tenant = tx.tenant()?;
    let used = tx.one(
        "SELECT COALESCE(SUM(units), 0), COALESCE(SUM(outcome <> 'refused'), 0)
         FROM usage_attempt
         WHERE tenant_id = ?1 AND period = ?2 AND (?3 IS NULL OR credential_id = ?3)",
        (tenant, month.to_string(), credential),
        |row| Ok((row.get::<_, i64>(0)?, row.get::<_, i64>(1)?)),
    )?;
    let (units, attempts) = used.unwrap_or_default();
    let consumed = if metric == Metric::Units { units } else { attempts };
    // A run that never reported still was an attempt, but it will not cost a unit.
    let reserved = tx.count(
        "SELECT COUNT(*) FROM usage_reservation
         WHERE tenant_id = ?1 AND (expires_key > ?2 OR ?5) AND logical_key <> ?3
           AND (?4 IS NULL OR credential_id = ?4)",
        (tenant, tx.now(), except, credential, metric == Metric::Attempts),
    )?;
    Ok((consumed, reserved))
}

/// Why `required` companies more do not fit in the plan of the workspace.
pub(crate) fn beyond_plan(tx: &Tx, checks: &Use, required: i64) -> Refusal {
    Refusal {
        code: EXHAUSTED.into(),
        budget_id: PLAN.into(),
        scope: Scope::Workspace.as_str().into(),
        credential_id: None,
        metric: Metric::Units.as_str().into(),
        period: Month::of(tx.now()).to_string(),
        limit: checks.most.unwrap_or_default(),
        consumed: checks.used,
        reserved: 0,
        required,
    }
}

/// The first budget that does not have room for `required` more.
pub(crate) fn refusal(budgets: &[Status], required: i64) -> Option<Refusal> {
    budgets.iter().find_map(|status| {
        let limit = status.budget.limit?;
        (status.consumed + status.reserved + required > limit).then(|| Refusal {
            code: EXHAUSTED.into(),
            budget_id: status.budget.budget_id.clone(),
            scope: status.budget.scope.as_str().into(),
            credential_id: status.budget.credential_id.clone(),
            metric: status.budget.metric.as_str().into(),
            period: status.period.clone(),
            limit,
            consumed: status.consumed,
            reserved: status.reserved,
            required,
        })
    })
}

/// Whether `units` runs of this person would fit now. Each run is checked again when it starts.
pub fn admission(tx: &Tx, units: i64) -> Result<Admission> {
    admitted(tx, units, units)
}

/// The same for these companies, of which the plan only counts the new ones of the month.
pub fn admission_of(tx: &Tx, companies: &[Compared]) -> Result<Admission> {
    admitted(tx, companies.len() as i64, plan::uncounted(tx, companies)?)
}

fn admitted(tx: &Tx, units: i64, new: i64) -> Result<Admission> {
    tx.require("case:write")?;
    let by = Payer::of(tx, Workflow::Interactive)?;
    let mut budgets = applicable(tx, by.credential.as_deref(), "")?;
    let checks = plan::room(tx, Measure::Checks)?;
    let plan = checks.filter(|checks| checks.left().is_some_and(|left| new > left));
    let refusal =
        refusal(&budgets, units).or_else(|| plan.map(|checks| beyond_plan(tx, &checks, new)));
    budgets.truncate(10);
    Ok(Admission {
        period: Month::of(tx.now()).to_string(),
        units,
        admitted: refusal.is_none(),
        refusal,
        budgets,
    })
}

/// The newest version of a budget, or one exact earlier one.
pub fn get(tx: &Tx, id: &str, revision: Option<i64>) -> Result<Budget> {
    tx.require("usage:read")?;
    find(tx, id, revision)?
        .ok_or_else(|| Error::missing("USAGE_BUDGET_NOT_FOUND", "Ese límite no existe."))
}

/// A budget with what the current month has used of it.
pub fn now(tx: &Tx, id: &str) -> Result<Status> {
    status(tx, get(tx, id, None)?, Month::of(tx.now()), "")
}

/// Keys of other programs that a budget can apply to, with their names.
pub fn accounts(tx: &Tx) -> Result<Vec<(String, String)>> {
    tx.require("usage:manage")?;
    tx.all(
        "SELECT c.api_client_id, c.display_name FROM identity_service_account s
         JOIN identity_api_client c ON c.api_client_id = s.api_client_id
         WHERE s.tenant_id = ? AND c.active = 1 ORDER BY fold(c.display_name), c.api_client_id",
        [tx.tenant()?],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
}

fn find(tx: &Tx, id: &str, revision: Option<i64>) -> Result<Option<Budget>> {
    let row = tx.one(
        &format!(
            "{ROW} AND b.budget_id = ?2 AND (?3 IS NULL OR b.revision = ?3)
             ORDER BY b.revision DESC LIMIT 1"
        ),
        (tx.tenant()?, id, revision),
        Sealed::from_row,
    )?;
    row.map(|row| row.open().ok_or_else(damaged)).transpose()
}

pub fn list(tx: &Tx, after: Option<&str>, limit: usize) -> Result<Page<Budget>> {
    tx.require("usage:read")?;
    let after = after.unwrap_or_default();
    let items: Vec<Budget> =
        current(tx)?.into_iter().filter(|budget| budget.budget_id.as_str() > after).collect();
    Ok(record::page(items, limit, |last| last.budget_id.clone()))
}

/// Versions of a budget, newest first.
pub fn history(tx: &Tx, id: &str, before: Option<i64>, limit: usize) -> Result<Page<Budget>> {
    get(tx, id, None)?;
    let items = open(&tx.all(
        &format!(
            "{ROW} AND b.budget_id = ?2 AND (?3 IS NULL OR b.revision < ?3)
             ORDER BY b.revision DESC LIMIT ?4"
        ),
        (tx.tenant()?, id, before, limit as i64 + 1),
        Sealed::from_row,
    )?)?;
    Ok(record::page(items, limit, |last| last.revision.to_string()))
}

/// The version a command with this key already produced.
pub fn operation(tx: &Tx, key: &str, request: &str) -> Result<Option<Budget>> {
    tx.require("usage:read")?;
    let Some((_, id, revision)) = record::receipt(tx, RECEIPTS, key, request, differs)? else {
        return Ok(None);
    };
    tx.require("usage:manage")?;
    get(tx, &id, Some(revision)).map(Some)
}

/// Sets or removes a monthly limit. It applies to the next run, never to one already admitted.
pub fn set(tx: &Tx, body: &SetBudget, key: &Key) -> Result<Budget> {
    tx.require("usage:manage")?;
    let request = record::request("set_budget", body);
    if let Some(done) = operation(tx, key.as_str(), &request)? {
        return Ok(done);
    }
    let credential = body.credential_id.as_deref();
    let id = budget_id(body.scope, body.metric, credential);
    let prior = find(tx, &id, None)?;
    if body.expected_revision != prior.as_ref().map(|budget| budget.revision) {
        return Err(Error::conflict(
            "USAGE_BUDGET_VERSION_CONFLICT",
            "Alguien cambió este límite. Ábrelo de nuevo antes de guardar.",
        ));
    }
    if prior.as_ref().and_then(|budget| budget.limit) == body.limit {
        return Err(Error::invalid(
            "USAGE_BUDGET_UNCHANGED",
            "Ese ya es el límite vigente. Escribe uno distinto.",
        )
        .on("limit"));
    }
    let known = credential.is_none()
        || tx.exists(
            "SELECT 1 FROM identity_service_account WHERE api_client_id = ? AND tenant_id = ?",
            (credential, tx.tenant()?),
        )?;
    if !known {
        return Err(Error::invalid(
            "USAGE_CREDENTIAL_UNKNOWN",
            "Esa clave de acceso no es de este espacio de trabajo.",
        )
        .on("credential_id"));
    }
    let budget = save(tx, body, id, prior.as_ref())?;
    record::remember(
        tx,
        RECEIPTS,
        key,
        &request,
        ("set_budget", &budget.budget_id, budget.revision),
    )?;
    tx.audit(
        Event::new("usage_budget.set", "usage:manage", "usage_budget", &budget.budget_id)
            .reason("workspace_usage_budget")
            .meta("revision", budget.revision)
            .meta("limit", budget.limit)
            .meta("sha256", &budget.sha256),
    )?;
    Ok(budget)
}

fn save(tx: &Tx, body: &SetBudget, id: String, prior: Option<&Budget>) -> Result<Budget> {
    let mut budget = Budget {
        schema_version: "usage-budget/1".into(),
        budget_id: id,
        tenant_id: tx.tenant()?.into(),
        revision: prior.map_or(1, |budget| budget.revision + 1),
        scope: body.scope,
        credential_id: body.credential_id.as_ref().map(ToString::to_string),
        metric: body.metric,
        period: "calendar_month".into(),
        limit: body.limit,
        reason: body.reason.to_string(),
        updated_by: tx.principal_id()?.into(),
        updated_at: tx.now(),
        previous_sha256: prior.map(|budget| budget.sha256.clone()),
        sha256: String::new(),
    };
    let (payload, sha256) = sealed(&budget, "sha256")?;
    budget.sha256 = sha256;
    tx.run(
        "INSERT INTO usage_budget_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &budget.tenant_id,
            &budget.budget_id,
            budget.revision,
            budget.scope,
            &budget.credential_id,
            budget.metric,
            budget.limit,
            &budget.updated_by,
            &budget.sha256,
            payload,
        ),
    )?;
    Ok(budget)
}

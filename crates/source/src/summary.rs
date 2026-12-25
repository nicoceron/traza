//! What a workspace used in a month, by kind of work, by source and by who started it.

use std::collections::BTreeMap;

use serde::Serialize;
use serde_json::json;
use traza_cases::folder::VISIBLE;
use traza_db::{Row, Tx, rusqlite};
use traza_kit::{At, Error, Page, Result, choice, cursor_decode};

use crate::{
    budget::{self, Status},
    month::Month,
    record::Sealed,
    usage::Attempt,
};

/// Groups of people and of sources that one answer names.
const GROUPS: usize = 200;
const POLICY: &str = "Una unidad es una verificación completa y aceptada de un caso. Los \
                      reintentos de una misma unidad lógica no se cuentan dos veces; la \
                      reutilización compartida y el trabajo parcial, fallido, interrumpido, \
                      cancelado o rechazado cuentan cero unidades. Cada intento iniciado consume \
                      el límite de intentos. Las fuentes pagas están deshabilitadas. \
                      source_calls cuenta verificaciones seleccionadas con cache_status=fetched \
                      (0 a 2, y 2 también cuando fueron más), no intentos HTTP ni costos \
                      monetarios.";

/// Counts of one group.
#[derive(Debug, Clone, Serialize)]
pub struct Breakdown {
    pub key: String,
    pub attempts: i64,
    pub units: i64,
    /// Runs beyond the first of each unit. Refused runs never started, so they do not count.
    pub retries: i64,
    pub completed: i64,
    pub partial: i64,
    pub failed: i64,
    pub cancelled: i64,
    pub interrupted: i64,
    pub reused: i64,
    pub refused: i64,
    /// `None` by source, because an attempt does not say which of its sources it asked.
    pub known_source_calls: Option<i64>,
    pub unknown_source_call_attempts: Option<i64>,
}

const COUNTS: &str = "COUNT(*), COALESCE(SUM(a.units), 0),
    COALESCE(SUM(a.outcome <> 'refused'), 0)
        - COUNT(DISTINCT CASE WHEN a.outcome <> 'refused' THEN a.logical_key END),
    COALESCE(SUM(a.outcome = 'completed'), 0), COALESCE(SUM(a.outcome = 'partial'), 0),
    COALESCE(SUM(a.outcome = 'failed'), 0), COALESCE(SUM(a.outcome = 'cancelled'), 0),
    COALESCE(SUM(a.outcome = 'interrupted'), 0), COALESCE(SUM(a.outcome = 'reused'), 0),
    COALESCE(SUM(a.outcome = 'refused'), 0),
    COALESCE(SUM(json_extract(a.payload_json, '$.source_calls')), 0),
    COALESCE(SUM(json_extract(a.payload_json, '$.source_calls') IS NULL), 0)";

impl Breakdown {
    fn from_row(row: &Row) -> rusqlite::Result<Self> {
        Ok(Self {
            key: row.get(0)?,
            attempts: row.get(1)?,
            units: row.get(2)?,
            retries: row.get(3)?,
            completed: row.get(4)?,
            partial: row.get(5)?,
            failed: row.get(6)?,
            cancelled: row.get(7)?,
            interrupted: row.get(8)?,
            reused: row.get(9)?,
            refused: row.get(10)?,
            known_source_calls: row.get(11)?,
            unknown_source_call_attempts: row.get(12)?,
        })
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Pricing {
    pub configured: bool,
    pub statement: &'static str,
}

#[derive(Debug, Clone, Serialize)]
pub struct Summary {
    pub schema_version: &'static str,
    pub tenant_id: String,
    pub period: Month,
    pub timezone: &'static str,
    pub starts_at: At,
    pub ends_at: At,
    pub generated_at: At,
    pub totals: Breakdown,
    pub by_workflow: Vec<Breakdown>,
    pub by_source: Vec<Breakdown>,
    pub by_initiator: Vec<Breakdown>,
    pub by_initiator_truncated: bool,
    pub budgets: Vec<Status>,
    /// Runs that were admitted, never reported and are past their time.
    pub expired_reservations: i64,
    pub pricing: Pricing,
    pub policy: &'static str,
}

/// What the workspace used in a month, or in the current one.
pub fn summary(tx: &Tx, month: Option<Month>) -> Result<Summary> {
    tx.require("usage:read")?;
    let tenant = tx.tenant()?;
    let month = month.unwrap_or_else(|| Month::of(tx.now()));
    let groups = |key: &str, from: &str, rest: &str| {
        tx.all(
            &format!(
                "SELECT {key}, {COUNTS} FROM {from} WHERE a.tenant_id = ? AND a.period = ? {rest}"
            ),
            (tenant, month.to_string()),
            Breakdown::from_row,
        )
    };
    let mut by_source = groups(
        "s.value",
        "usage_attempt a, json_each(a.payload_json, '$.sources') s",
        "GROUP BY s.value ORDER BY s.value LIMIT 200",
    )?;
    for source in &mut by_source {
        (source.known_source_calls, source.unknown_source_call_attempts) = (None, None);
    }
    let mut by_initiator = groups(
        "a.initiator || ':' || COALESCE(a.credential_id, a.principal_id)",
        "usage_attempt a",
        "GROUP BY 1 ORDER BY SUM(a.units) DESC, COUNT(*) DESC, 1 LIMIT 201",
    )?;
    let by_initiator_truncated = by_initiator.len() > GROUPS;
    by_initiator.truncate(GROUPS);
    Ok(Summary {
        schema_version: "usage-summary/1",
        tenant_id: tenant.into(),
        period: month,
        timezone: "America/Bogota",
        starts_at: month.starts(),
        ends_at: month.ends(),
        generated_at: tx.now(),
        totals: groups("'total'", "usage_attempt a", "")?
            .pop()
            .ok_or_else(|| Error::internal("a total always has one row"))?,
        by_workflow: groups(
            "a.workflow",
            "usage_attempt a",
            "GROUP BY a.workflow ORDER BY a.workflow",
        )?,
        by_source,
        by_initiator,
        by_initiator_truncated,
        budgets: budget::statuses(tx, month)?,
        expired_reservations: tx.count(
            "SELECT COUNT(*) FROM usage_reservation WHERE tenant_id = ? AND expires_key <= ?",
            (tenant, tx.now()),
        )?,
        pricing: Pricing {
            configured: false,
            statement: "No hay precio configurado por un operador; el consumo se informa solo \
                        en unidades.",
        },
        policy: POLICY,
    })
}

/// Units of each month that has something, oldest first. At most a year of them.
pub fn months(tx: &Tx) -> Result<Vec<(Month, i64)>> {
    tx.require("usage:read")?;
    let rows = tx.all(
        "SELECT period, SUM(units) FROM usage_attempt WHERE tenant_id = ?
         GROUP BY period ORDER BY period DESC LIMIT 12",
        [tx.tenant()?],
        |row| Ok((row.get::<_, String>(0)?, row.get(1)?)),
    )?;
    Ok(rows
        .into_iter()
        .rev()
        .filter_map(|(period, units)| Some((Month::try_from(period).ok()?, units)))
        .collect())
}

/// Units that asked each list, the most used first. Saved runs also say which company they were
/// about, so [`Summary::by_source`] repeats a list once for each company and this does not. The
/// lists of the workspace come together, under what their identifiers begin with.
pub fn by_list(tx: &Tx, month: Month) -> Result<Vec<(String, i64)>> {
    tx.require("usage:read")?;
    tx.all(
        "SELECT CASE WHEN instr(s.value, 'plist_') THEN 'plist_'
                     ELSE substr(s.value, instr(s.value, ':') + 1) END,
                COUNT(DISTINCT a.attempt_id)
         FROM usage_attempt a, json_each(a.payload_json, '$.sources') s
         WHERE a.tenant_id = ? AND a.period = ? AND a.units > 0
         GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 30",
        (tx.tenant()?, month.to_string()),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
}

/// Titles of the cases behind some attempts, for the ones that the person can open.
pub fn titles(tx: &Tx, attempts: &[Attempt]) -> Result<BTreeMap<String, String>> {
    if !tx.can("case:read") {
        return Ok(BTreeMap::new());
    }
    let cases: Vec<&str> = attempts.iter().map(|attempt| attempt.case_id.as_str()).collect();
    let rows = tx.all(
        &format!(
            "SELECT c.case_id, c.title FROM cases_case c
             WHERE c.tenant_id = ? AND c.case_id IN (SELECT value FROM json_each(?)) AND {VISIBLE}"
        ),
        (tx.tenant()?, json!(cases).to_string()),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    Ok(rows.into_iter().collect())
}

choice! {
    /// Which attempts to list.
    pub enum Shown {
        All = "all" => "Todos",
        Unsuccessful = "unsuccessful" => "Sin resultado completo",
        Completed = "completed" => "Completos",
        Partial = "partial" => "Incompletos",
        Failed = "failed" => "Fallidos",
        Cancelled = "cancelled" => "Cancelados",
        Interrupted = "interrupted" => "Interrumpidos",
        Reused = "reused" => "Con respuesta reutilizada",
        Refused = "refused" => "Sin cupo",
    }
}

const UNSUCCESSFUL: &str = "('failed', 'partial', 'cancelled', 'interrupted', 'refused')";
const ROW: &str = "SELECT a.payload_json, a.sha256, json_object(
        'tenant_id', a.tenant_id, 'attempt_id', a.attempt_id, 'logical_key', a.logical_key,
        'attempt_number', a.attempt_number, 'outcome', a.outcome, 'units', a.units,
        'credential_id', a.credential_id, 'trace_id', a.trace_id), a.occurred_key
    FROM usage_attempt a WHERE a.tenant_id = ?1";

fn open((sealed, _): &(Sealed, At)) -> Result<Attempt> {
    sealed.open().ok_or_else(|| {
        Error::integrity(
            "USAGE_ATTEMPT_INTEGRITY_INVALID",
            "El registro de una consulta cambió después de guardarse.",
        )
    })
}

fn stored(row: &Row) -> rusqlite::Result<(Sealed, At)> {
    Ok((Sealed::from_row(row)?, row.get(3)?))
}

/// Attempts of a month, newest first.
pub fn attempts(
    tx: &Tx,
    month: Option<Month>,
    shown: Shown,
    cursor: Option<&str>,
    limit: usize,
) -> Result<Page<Attempt>> {
    tx.require("usage:read")?;
    let tenant = tx.tenant()?;
    let month = month.unwrap_or_else(|| Month::of(tx.now()));
    let scope = format!("usage-attempts:{tenant}:{month}:{shown}");
    let after = cursor_decode(cursor, &scope)?.filter(|values| values.len() == 2);
    let after = after.as_deref().unwrap_or_default();
    let rows = tx.all(
        &format!(
            "{ROW} AND a.period = ?2
               AND (?3 = 'all' OR (?3 = 'unsuccessful' AND a.outcome IN {UNSUCCESSFUL})
                 OR a.outcome = ?3)
               AND (?4 IS NULL OR (a.occurred_key, a.attempt_id) < (?4, ?5))
             ORDER BY a.occurred_key DESC, a.attempt_id DESC LIMIT ?6"
        ),
        (tenant, month.to_string(), shown, after.first(), after.get(1), limit as i64 + 1),
        stored,
    )?;
    let items = rows.iter().map(open).collect::<Result<Vec<_>>>()?;
    Ok(Page::from_rows(items, limit, &scope, |attempt| {
        vec![attempt.occurred_at.stamp(), attempt.attempt_id.clone()]
    }))
}

/// Attempts that did not finish well, newest first, for the pages of help.
///
/// People see their own and operators see everybody's. `before` is the position after which to
/// start: the instant, the word `run_attempt` and the attempt.
pub fn unsuccessful(tx: &Tx, before: Option<&[String; 3]>, limit: usize) -> Result<Vec<Attempt>> {
    tx.require("support:write")?;
    let own = (!tx.can("support:triage")).then(|| tx.principal_id()).transpose()?;
    let [instant, source, id] = before.map_or([None; 3], |before| before.each_ref().map(Some));
    let rows = tx.all(
        &format!(
            "{ROW} AND a.outcome IN {UNSUCCESSFUL} AND (?2 IS NULL OR a.principal_id = ?2)
               AND (?3 IS NULL OR (a.occurred_key, 'run_attempt', a.attempt_id) < (?3, ?4, ?5))
             ORDER BY a.occurred_key DESC, a.attempt_id DESC LIMIT ?6"
        ),
        (tx.tenant()?, own, instant, source, id, limit as i64),
        stored,
    )?;
    rows.iter().map(open).collect()
}

/// Attempts whose unit starts with `prefix`, such as every reading of one watch, newest first.
/// Callers decide who may see them.
pub fn under(tx: &Tx, prefix: &str, limit: usize) -> Result<Vec<Attempt>> {
    let rows = tx.all(
        &format!(
            "{ROW} AND a.logical_key BETWEEN ?2 AND ?2 || char(1114111)
             ORDER BY a.occurred_key DESC, a.attempt_id DESC LIMIT ?3"
        ),
        (tx.tenant()?, prefix, limit as i64),
        stored,
    )?;
    rows.iter().map(open).collect()
}

/// The last attempt that did not finish well under a reference. Callers decide who may see it.
pub fn traced(tx: &Tx, trace: &str) -> Result<Option<Attempt>> {
    let row = tx.one(
        &format!(
            "{ROW} AND a.trace_id = ?2 AND a.outcome IN {UNSUCCESSFUL}
             ORDER BY a.occurred_key DESC, a.attempt_id DESC LIMIT 1"
        ),
        (tx.tenant()?, trace),
        stored,
    )?;
    row.as_ref().map(open).transpose()
}

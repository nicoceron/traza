//! Answers of a public source that a person should look at before anyone relies on them, such as
//! a year that suddenly has no rows. Each workspace reviews the ones it ran into.

use serde::{Deserialize, Serialize};
use traza_db::{Event, Key, Tx};
use traza_kit::{
    At, Error, Limit, List, Page, Result, Str, choice, cursor_decode, digest, fmt, unchecked,
};
use traza_web::Caller;

use crate::{
    places,
    profile::Proof,
    recipes::{self, Record, Row},
};

pub const PERMISSION: &str = "quality:review";
/// What an anomaly is about: the answer to a sector question for a department and a year.
const TARGET: &str = "sector_answer";
const RULE_VERSION: i64 = 1;

choice! {
    /// What is strange in an answer. The name is also the one of the rule that found it.
    pub enum Oddity {
        EmptyYear = "source_year_empty" => "El año no tiene datos",
        MissingAmounts = "source_amounts_missing" => "Faltan valores en algunas filas",
        RepeatedContracts = "source_contracts_repeated" => "Hay contratos repetidos o sin número",
    }
}

choice! {
    pub enum Severity {
        Info = "info" => "Informativa",
        Low = "low" => "Baja",
        Medium = "medium" => "Media",
        High = "high" => "Alta",
        Critical = "critical" => "Crítica",
    }
}

choice! {
    pub enum Status {
        Open = "open" => "Sin revisar",
        UnderReview = "under_review" => "En revisión",
        Accepted = "accepted" => "Es un límite conocido",
        Resolved = "resolved" => "Corregido en la fuente",
        Rejected = "rejected" => "No era un problema",
    }
}

choice! {
    /// What a reviewer concludes.
    pub enum Conclusion {
        Accept = "accept" => "Es cierto y hay que tenerlo en cuenta",
        Resolve = "resolve" => "La fuente ya lo corrigió",
        Reject = "reject" => "No es un problema",
        More = "needs_more_evidence" => "Falta averiguar más",
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Anomaly {
    pub anomaly_id: String,
    pub target_type: String,
    pub target_id: String,
    pub anomaly_type: String,
    pub severity: Severity,
    pub status: Status,
    pub summary: String,
    pub rule_id: String,
    pub rule_version: i64,
    pub evidence: Vec<Proof>,
    pub first_seen_at: At,
    pub last_seen_at: At,
}

/// Body of `anomalies.review`.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Review {
    pub decision: Conclusion,
    pub reason: Str<1, 5000>,
    #[serde(default)]
    pub evidence: List<Proof, 50>,
}
unchecked!(Review);

/// A decision as the published contract gives it.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Decision {
    pub review_decision_id: String,
    pub target_type: String,
    pub target_id: String,
    pub decision: String,
    pub reason: String,
    pub reviewer_id: String,
    pub evidence: Vec<Proof>,
    pub supersedes_decision_id: Option<String>,
    pub created_at: At,
}

/// What `anomalies.list` accepts.
#[derive(Debug, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Search {
    #[serde(default)]
    pub statuses: Vec<String>,
    #[serde(default)]
    pub severities: Vec<String>,
    #[serde(default)]
    pub anomaly_types: Vec<String>,
    #[serde(default)]
    pub target_types: Vec<String>,
    pub target_id: Option<String>,
    #[serde(default, skip_serializing)]
    pub limit: Limit<50, 100>,
    #[serde(skip_serializing)]
    pub cursor: Option<String>,
}
unchecked!(Search);

/// Names the answer an anomaly is about.
pub fn target(recipe: &str, department: &str, year: i32) -> String {
    format!("{recipe}:{department}:{year}")
}

/// Everything strange in an answer, with a sentence for the person who reviews it.
fn oddities(record: &Record) -> Vec<(Oddity, String)> {
    let mut found = Vec::new();
    let place = places::name(&record.department.code).unwrap_or(&record.department.name);
    let (year, before) = (record.year, record.year - 1);
    let empty = |year: i32| record.empty_periods.contains(&year);
    if empty(year) && !empty(before) {
        found.push((
            Oddity::EmptyYear,
            format!("La fuente no trae filas de {place} para {year}, y para {before} sí."),
        ));
    }
    let groups = |fits: fn(&str) -> bool| {
        let odd = |row: &&Row| row.year == year && row.warnings.iter().any(|name| fits(name));
        record.rows.iter().filter(odd).count() as i64
    };
    let missing = groups(|name| name.starts_with("INCOMPLETE_"));
    if missing > 0 {
        let groups = fmt::count(missing, "grupo", "grupos");
        found.push((
            Oddity::MissingAmounts,
            format!(
                "En {groups} de {place} para {year} hay filas sin valor, y su total no se muestra."
            ),
        ));
    }
    let repeated = groups(|name| name.starts_with("DUPLICATE_"));
    if repeated > 0 {
        let groups = fmt::count(repeated, "grupo", "grupos");
        found.push((
            Oddity::RepeatedContracts,
            format!("En {groups} de {place} para {year} hay contratos repetidos o sin número, y su valor no se muestra."),
        ));
    }
    found
}

/// Remembers what is strange in an answer. Something already corrected that appears again in a
/// newer reading goes back to the list.
pub fn notice(caller: &Caller, record: &Record) -> Result<()> {
    let found = oddities(record);
    if found.is_empty() || caller.viewer.tenant.is_none() {
        return Ok(());
    }
    let target = target(&record.recipe.recipe_id, &record.department.code, record.year);
    let read = At::parse(&record.created_at).unwrap_or_else(At::now);
    let known = caller.read(|tx| about(tx, &target))?;
    let news = found.into_iter().filter(|(oddity, _)| {
        !known
            .iter()
            .any(|(item, _)| item.anomaly_type == oddity.as_str() && item.last_seen_at >= read)
    });
    let news: Vec<(Oddity, String)> = news.collect();
    if news.is_empty() {
        return Ok(());
    }
    let evidence: Vec<Proof> = record
        .evidence
        .iter()
        .map(|receipt| {
            let label = format!("{} {}", record.recipe.title, receipt.year);
            Proof {
                as_of: At::parse(&receipt.retrieved_at),
                ..Proof::published(
                    &receipt.revision_id,
                    &receipt.revision_id,
                    &label,
                    &receipt.source_url,
                )
            }
        })
        .collect();
    let evidence = serde_json::to_string(&evidence)?;
    caller.write(|tx| {
        let tenant = tx.tenant()?;
        for (oddity, summary) in &news {
            let id = format!("anomaly-{}", &digest(&(&target, oddity))[..32]);
            tx.run(
                "INSERT INTO quality_anomaly VALUES (?1, ?2, ?3, ?4, 'open', ?5, ?6, ?7, ?8, ?9, ?9)
                 ON CONFLICT (tenant_id, anomaly_id) DO UPDATE SET
                    summary = excluded.summary, evidence_json = excluded.evidence_json,
                    last_seen_at = excluded.last_seen_at,
                    status = CASE status WHEN 'resolved' THEN 'open' ELSE status END",
                (
                    tenant,
                    id,
                    oddity,
                    Severity::Medium,
                    TARGET,
                    &target,
                    summary,
                    &evidence,
                    tx.now(),
                ),
            )?;
        }
        Ok(())
    })
}

const COLUMNS: &str = "anomaly_id, target_type, target_id, anomaly_type, severity, status, \
                       summary, evidence_json, first_seen_at, last_seen_at";

fn anomaly(row: &traza_kit::rusqlite::Row<'_>) -> traza_kit::rusqlite::Result<Anomaly> {
    let kind: String = row.get(3)?;
    let evidence: String = row.get(7)?;
    Ok(Anomaly {
        anomaly_id: row.get(0)?,
        target_type: row.get(1)?,
        target_id: row.get(2)?,
        rule_id: kind.clone(),
        rule_version: RULE_VERSION,
        anomaly_type: kind,
        severity: row.get(4)?,
        status: row.get(5)?,
        summary: row.get(6)?,
        evidence: serde_json::from_str(&evidence).unwrap_or_default(),
        first_seen_at: row.get(8)?,
        last_seen_at: row.get(9)?,
    })
}

pub fn list(tx: &Tx, search: &Search) -> Result<Page<Anomaly>> {
    tx.require(PERMISSION)?;
    let scope = format!("anomalies:{}", digest(search));
    let after = cursor_decode(search.cursor.as_deref(), &scope)?;
    let after = after.and_then(|position| position.into_iter().next()).unwrap_or_default();
    // An empty list accepts everything.
    let sql = format!(
        "SELECT {COLUMNS} FROM quality_anomaly
         WHERE tenant_id = ?1 AND anomaly_id > ?2
           AND (?3 = '[]' OR status IN (SELECT value FROM json_each(?3)))
           AND (?4 = '[]' OR severity IN (SELECT value FROM json_each(?4)))
           AND (?5 = '[]' OR anomaly_type IN (SELECT value FROM json_each(?5)))
           AND (?6 = '[]' OR target_type IN (SELECT value FROM json_each(?6)))
           AND (?7 IS NULL OR target_id = ?7)
         ORDER BY anomaly_id LIMIT ?8"
    );
    let array = |values: &Vec<String>| serde_json::to_string(values).unwrap_or_default();
    let rows = tx.all(
        &sql,
        (
            tx.tenant()?,
            after,
            array(&search.statuses),
            array(&search.severities),
            array(&search.anomaly_types),
            array(&search.target_types),
            search.target_id.as_deref().filter(|id| !id.is_empty()),
            *search.limit as i64 + 1,
        ),
        anomaly,
    )?;
    Ok(Page::from_rows(rows, *search.limit, &scope, |row| vec![row.anomaly_id.clone()]))
}

/// What is known about an answer, each thing with the decision in force.
pub fn about(tx: &Tx, target: &str) -> Result<Vec<(Anomaly, Option<Decision>)>> {
    let sql = format!(
        "SELECT {COLUMNS} FROM quality_anomaly
         WHERE tenant_id = ? AND target_type = ? AND target_id = ? ORDER BY anomaly_type"
    );
    let found = tx.all(&sql, (tx.tenant()?, TARGET, target), anomaly)?;
    let decided = found.into_iter().map(|item| {
        let decision = decisions(tx, &item.anomaly_id)?.into_iter().next();
        Ok((item, decision))
    });
    decided.collect()
}

pub fn get(tx: &Tx, anomaly_id: &str) -> Result<Anomaly> {
    tx.require(PERMISSION)?;
    let sql =
        format!("SELECT {COLUMNS} FROM quality_anomaly WHERE tenant_id = ? AND anomaly_id = ?");
    let found = tx.one(&sql, (tx.tenant()?, anomaly_id), anomaly)?;
    found.ok_or_else(|| Error::missing("ANOMALY_NOT_FOUND", "Ese hallazgo no está en tu espacio."))
}

/// Every conclusion about an anomaly, the one in force first.
pub fn decisions(tx: &Tx, anomaly_id: &str) -> Result<Vec<Decision>> {
    tx.docs(
        "SELECT payload_json FROM quality_review WHERE tenant_id = ? AND anomaly_id = ?
         ORDER BY sequence DESC",
        (tx.tenant()?, anomaly_id),
    )
}

/// Records what a reviewer concludes about an anomaly. It never changes a figure.
pub fn review(tx: &Tx, anomaly_id: &str, body: &Review, key: &Key) -> Result<Decision> {
    get(tx, anomaly_id)?;
    let tenant = tx.tenant()?;
    let request = digest(&serde_json::json!({"anomaly": anomaly_id, "request": body}));
    let id = format!("review-{}", &digest(&serde_json::json!({"key": key.as_str()}))[..40]);
    let done: Option<(String, String)> = tx.one(
        "SELECT request_hash, payload_json FROM quality_review
         WHERE tenant_id = ? AND review_decision_id = ?",
        (tenant, &id),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    if let Some((asked, payload)) = done {
        return if asked == request {
            Ok(serde_json::from_str(&payload)?)
        } else {
            Err(Error::conflict(
                "ANOMALY_REVIEW_IDEMPOTENCY_CONFLICT",
                "Esa revisión ya se envió con otro contenido.",
            ))
        };
    }
    let (verdict, status) = match body.decision {
        Conclusion::Accept => ("approve", Status::Accepted),
        Conclusion::Resolve => ("approve", Status::Resolved),
        Conclusion::Reject => ("reject", Status::Rejected),
        Conclusion::More => ("needs_more_evidence", Status::UnderReview),
    };
    let prior = decisions(tx, anomaly_id)?.into_iter().next();
    let decided = Decision {
        review_decision_id: id,
        target_type: "anomaly".into(),
        target_id: anomaly_id.into(),
        decision: verdict.into(),
        reason: body.reason.to_string(),
        reviewer_id: tx.principal_id()?.into(),
        evidence: body.evidence.to_vec(),
        supersedes_decision_id: prior.map(|prior| prior.review_decision_id),
        created_at: tx.now(),
    };
    tx.run(
        "INSERT INTO quality_review (tenant_id, anomaly_id, review_decision_id, request_hash,
            payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            tenant,
            anomaly_id,
            &decided.review_decision_id,
            request,
            serde_json::to_string(&decided)?,
            tx.now(),
        ),
    )?;
    tx.run(
        "UPDATE quality_anomaly SET status = ?, last_seen_at = ? WHERE tenant_id = ? AND anomaly_id = ?",
        (status, tx.now(), tenant, anomaly_id),
    )?;
    let event = Event::new("quality.anomaly.reviewed", "review", "anomaly", anomaly_id);
    tx.audit(event.meta("decision", body.decision).meta("status", status))?;
    Ok(decided)
}

/// The question, department and year of the answer an anomaly is about.
pub fn asked(target: &str) -> Option<(&'static recipes::Recipe, &'static places::Place, i32)> {
    let mut parts = target.split(':');
    let recipe = recipes::recipe(parts.next()?)?;
    let place = places::get(parts.next()?)?;
    Some((recipe, place, parts.next()?.parse().ok()?))
}

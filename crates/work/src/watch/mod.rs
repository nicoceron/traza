//! Watches: a case whose lists Traza asks again every so often, and who answers for it.

pub mod run;
pub mod schedule;

use std::collections::BTreeMap;

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_access::plan::{self, Measure};
use traza_cases::{
    Cases,
    folder::VISIBLE,
    work::{Kind, Revision},
};
use traza_db::{Key, Lease, Tx};
use traza_kit::{At, Check, Error, Result, Rule, Str, canonical, choice, rule};
use traza_source::usage::{self, Outcome};

use crate::{
    portfolio::Short,
    refresh::{Asked, Observation, policy_of},
    said,
    store::{self, READ, Receipt, WRITE},
};

/// Longest time between two readings, in hours.
const YEAR: i64 = 8760;

choice! {
    /// Whether a watch does its work.
    pub enum Activity {
        Paused = "paused" => "En pausa",
        New = "never_succeeded" => "Sin primera lectura",
        Current = "current" => "Al día",
        Overdue = "overdue" => "Atrasado",
        Failed = "failed" => "No pudo leer",
    }
}

choice! {
    /// How often somebody asks for the lists of a company to be read again.
    pub enum Pace {
        Day = "24" => "Cada día",
        ThreeDays = "72" => "Cada tres días",
        Week = "168" => "Cada semana",
        Fortnight = "336" => "Cada dos semanas",
        Month = "720" => "Cada mes",
    }
}

impl Pace {
    pub const fn hours(self) -> i64 {
        match self {
            Self::Day => 24,
            Self::ThreeDays => 72,
            Self::Week => 168,
            Self::Fortnight => 336,
            Self::Month => 720,
        }
    }
}

/// Hours after which the last reading is called old when nobody says it. One missed turn is not
/// worth a warning.
pub const fn patience(interval: i64) -> i64 {
    if interval * 2 < YEAR { interval * 2 } else { YEAR }
}

fn yes() -> bool {
    true
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Content {
    pub title: Short,
    pub case_id: Short,
    pub owner: Short,
    pub policy_version: Str<1, 256>,
    /// Hours between two readings.
    pub interval_hours: i64,
    /// Hours after which the last complete reading is called old.
    pub freshness_hours: i64,
    #[serde(default = "yes")]
    pub enabled: bool,
}

impl Check for Content {
    fn check(&self) -> Result<(), Rule> {
        rule!((1..=YEAR).contains(&self.interval_hours), "WATCH_HOURS_INVALID", "interval_hours");
        rule!((1..=YEAR).contains(&self.freshness_hours), "WATCH_HOURS_INVALID", "freshness_hours");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Update {
    pub expected_version: i64,
    pub content: Content,
}

impl Check for Update {
    fn check(&self) -> Result<(), Rule> {
        self.content.check()
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Watch {
    #[serde(flatten)]
    pub content: Content,
    pub watch_id: String,
    pub tenant_id: String,
    pub version: i64,
    pub next_due: At,
    #[serde(default)]
    pub last_attempt: Option<At>,
    #[serde(default)]
    pub last_success: Option<At>,
    #[serde(default)]
    pub last_error: Option<String>,
    /// Version of each list that the last complete reading used.
    #[serde(default)]
    pub source_revisions: BTreeMap<String, String>,
    pub activity: Activity,
}

impl Watch {
    /// Its state depends on the hour, so it is told again every time it is read.
    fn at(mut self, now: At) -> Self {
        let late = |last: At| last + TimeDelta::hours(self.content.freshness_hours) < now;
        self.activity = if !self.content.enabled {
            Activity::Paused
        } else if self.last_error.is_some() {
            Activity::Failed
        } else {
            match self.last_success {
                None => Activity::New,
                Some(last) if late(last) => Activity::Overdue,
                Some(_) => Activity::Current,
            }
        };
        self
    }
}

/// A watch with what only the program needs to know.
pub struct Row {
    pub watch: Watch,
    pub observation: Option<Observation>,
    pub lease: Option<Lease>,
    /// The run that has not finished.
    pub run: Option<String>,
    /// Who last saved it. It runs only while that person has access.
    pub authorizer: String,
    pub generation: i64,
}

pub fn row(tx: &Tx, id: &str) -> Result<Row> {
    let tenant = store::scope(tx, READ)?;
    let found = tx.one(
        "SELECT payload_json, observation_json, lease_token, lease_until, operation_key,
            created_by, schedule_generation
         FROM repeat_watch WHERE tenant_id = ? AND watch_id = ?",
        (tenant, id),
        |row| {
            let lease = (row.get::<_, Option<String>>(2)?, row.get::<_, Option<At>>(3)?);
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, Option<String>>(1)?,
                lease,
                row.get::<_, Option<String>>(4)?,
                row.get::<_, Option<String>>(5)?,
                row.get::<_, i64>(6)?,
            ))
        },
    )?;
    let (watch, observation, lease, run, authorizer, generation) =
        found.ok_or_else(store::missing)?;
    let watch: Watch = serde_json::from_str(&watch)?;
    let watch = watch.at(tx.now());
    traza_cases::folder::visible(tx, &watch.content.case_id)?;
    Ok(Row {
        observation: observation.map(|text| serde_json::from_str(&text)).transpose()?,
        lease: match lease {
            (Some(token), Some(until)) => Some(Lease { token, until }),
            _ => None,
        },
        run,
        // Before it was recorded, whoever answered for a watch had also saved it.
        authorizer: authorizer.unwrap_or_else(|| watch.content.owner.to_string()),
        generation,
        watch,
    })
}

pub fn get(tx: &Tx, id: &str) -> Result<Watch> {
    row(tx, id).map(|row| row.watch)
}

/// Which watches to list.
#[derive(Debug, Clone, Default)]
pub struct Filter<'a> {
    pub after: &'a str,
    pub due_only: bool,
    pub case: Option<&'a str>,
}

pub fn list(tx: &Tx, filter: &Filter, limit: usize) -> Result<(Vec<Watch>, Option<String>)> {
    let tenant = store::scope(tx, READ)?;
    let rows: Vec<Watch> = tx.docs(
        &format!(
            "SELECT w.payload_json FROM repeat_watch w
             JOIN cases_case c ON c.tenant_id = w.tenant_id
               AND c.case_id = w.payload_json ->> '$.case_id'
             WHERE w.tenant_id = ?1 AND w.watch_id > ?2 AND {VISIBLE}
               AND (NOT ?3 OR (w.enabled = 1 AND cpdi_utc_deadline(w.next_due) <= ?4))
               AND (?5 IS NULL OR c.case_id = ?5)
             ORDER BY w.watch_id LIMIT ?6"
        ),
        (tenant, filter.after, filter.due_only, tx.now().stamp(), filter.case, limit as i64 + 1),
    )?;
    let rows = rows.into_iter().map(|watch| watch.at(tx.now())).collect();
    Ok(store::page(rows, limit, |watch: &Watch| &watch.watch_id))
}

/// Watches of several cases, at most `limit`.
pub fn of_cases(tx: &Tx, cases: &[&str], limit: usize) -> Result<Vec<Watch>> {
    let tenant = store::scope(tx, READ)?;
    let rows: Vec<Watch> = tx.docs(
        "SELECT payload_json FROM repeat_watch WHERE tenant_id = ?
           AND payload_json ->> '$.case_id' IN (SELECT value FROM json_each(?))
         ORDER BY watch_id LIMIT ?",
        (tenant, canonical(&cases), limit as i64),
    )?;
    Ok(rows.into_iter().map(|watch| watch.at(tx.now())).collect())
}

/// The case of a watch, when Traza can go on reading its lists under the policy it was made for.
fn suitable(tx: &Tx, cases: &Cases, content: &Content) -> Result<Revision> {
    store::answers(tx, &content.owner)?;
    let work = cases.get(tx, &content.case_id, None)?;
    if work.kind != Kind::Relationship || policy_of(&work) != content.policy_version.as_str() {
        return Err(Error::invalid(
            "WATCH_SCOPE_INVALID",
            "Un seguimiento necesita el caso de una contraparte y la misma política que tiene hoy.",
        ));
    }
    Asked::of(&work)?;
    Ok(work)
}

pub fn create(tx: &Tx, cases: &Cases, content: &Content, key: &Key) -> Result<Watch> {
    store::scope(tx, WRITE)?;
    let receipt = Receipt::new(key, "watch.create", content);
    if let Some(done) = receipt.answer::<Watch>(tx)? {
        get(tx, &done.watch_id)?;
        return Ok(done.at(tx.now()));
    }
    suitable(tx, cases, content)?;
    let watch = open(tx, content.clone(), tx.now())?;
    receipt.keep(tx, &watch)?;
    Ok(watch)
}

/// How somebody wants a company to be watched.
#[derive(Debug, Clone, Copy)]
pub struct Terms<'a> {
    pub owner: &'a str,
    pub interval: i64,
    pub freshness: i64,
    /// How long the first reading can wait for another one that is on its way.
    pub wait: TimeDelta,
}

impl<'a> Terms<'a> {
    pub fn new(owner: &'a str, interval: i64) -> Self {
        Self { owner, interval, freshness: patience(interval), wait: TimeDelta::zero() }
    }
}

/// Watches the company of a case, unless somebody already does.
pub fn follow(tx: &Tx, cases: &Cases, work: &Revision, terms: &Terms) -> Result<Option<Watch>> {
    store::scope(tx, WRITE)?;
    if !of_cases(tx, &[work.case_id.as_str()], 1)?.is_empty() {
        return Ok(None);
    }
    let content = Content {
        title: Str::clip(said::company(work)),
        case_id: Str::clip(&work.case_id),
        owner: Str::clip(terms.owner),
        policy_version: Str::clip(policy_of(work)),
        interval_hours: terms.interval,
        freshness_hours: terms.freshness,
        enabled: true,
    };
    suitable(tx, cases, &content)?;
    open(tx, content, tx.now() + terms.wait).map(Some)
}

/// Every watch that the person can open, up to `limit`, the ones that need somebody first.
pub fn board(tx: &Tx, limit: usize) -> Result<Vec<Watch>> {
    let (mut all, _) = list(tx, &Filter::default(), limit)?;
    let place = |activity| match activity {
        Activity::Failed => 0,
        Activity::Overdue => 1,
        Activity::New | Activity::Current => 2,
        Activity::Paused => 3,
    };
    all.sort_by_key(|watch| (place(watch.activity), watch.next_due));
    Ok(all)
}

fn open(tx: &Tx, content: Content, next_due: At) -> Result<Watch> {
    let tenant = tx.tenant()?;
    if content.enabled {
        plan::admit(tx, Measure::Watched, 1)?;
    }
    let watch = Watch {
        content,
        watch_id: tx.id("watch"),
        tenant_id: tenant.into(),
        version: 1,
        next_due,
        last_attempt: None,
        last_success: None,
        last_error: None,
        source_revisions: BTreeMap::new(),
        activity: Activity::New,
    };
    let watch = watch.at(tx.now());
    tx.run(
        "INSERT INTO repeat_watch
            (tenant_id, watch_id, version, next_due, enabled, payload_json, created_by)
         VALUES (?, ?, 1, ?, ?, ?, ?)",
        (
            tenant,
            &watch.watch_id,
            watch.next_due,
            watch.content.enabled,
            canonical(&watch),
            tx.principal_id()?,
        ),
    )?;
    tx.audit(store::event("watch_created", &watch.watch_id))?;
    Ok(watch)
}

/// Saves other terms. Whoever saves them answers for its next runs, and a run that was going on
/// can no longer report.
pub fn update(tx: &Tx, cases: &Cases, id: &str, body: &Update, key: &Key) -> Result<Watch> {
    store::scope(tx, WRITE)?;
    let before = row(tx, id)?;
    let asked = json!({
        "id": id, "expected_version": body.expected_version, "content": body.content
    });
    let receipt = Receipt::new(key, "watch.update", &asked);
    if let Some(done) = receipt.answer::<Watch>(tx)? {
        return Ok(done.at(tx.now()));
    }
    store::same_version(before.watch.version, body.expected_version)?;
    suitable(tx, cases, &body.content)?;
    if body.content.case_id != before.watch.content.case_id {
        return Err(Error::invalid(
            "WATCH_SUBJECT_IMMUTABLE",
            "Un seguimiento no cambia de caso. Crea uno nuevo para la otra empresa.",
        ));
    }
    if body.content.enabled && !before.watch.content.enabled {
        plan::admit(tx, Measure::Watched, 1)?;
    }
    let watch = replace(tx, before, |watch| {
        watch.content = body.content.clone();
        if let Some(last) = watch.last_attempt {
            watch.next_due = last + TimeDelta::hours(watch.content.interval_hours);
        }
    })?;
    receipt.keep(tx, &watch)?;
    Ok(watch)
}

/// Makes a watch due now, for someone who does not want to wait for its hour.
pub fn hurry(tx: &Tx, cases: &Cases, id: &str) -> Result<Watch> {
    store::scope(tx, WRITE)?;
    let before = row(tx, id)?;
    suitable(tx, cases, &before.watch.content)?;
    if !before.watch.content.enabled || before.watch.next_due <= tx.now() {
        return Ok(before.watch);
    }
    let now = tx.now();
    replace(tx, before, |watch| watch.next_due = now)
}

/// The next version of a watch, without the run that was going on.
fn replace(tx: &Tx, before: Row, change: impl FnOnce(&mut Watch)) -> Result<Watch> {
    if let Some(run) = &before.run {
        usage::release(tx, run, Outcome::Cancelled)?;
    }
    let mut watch = before.watch;
    change(&mut watch);
    watch.version += 1;
    let watch = watch.at(tx.now());
    tx.run(
        "UPDATE repeat_watch SET version = ?, payload_json = ?, enabled = ?, next_due = ?,
            created_by = ?, schedule_generation = schedule_generation + 1, lease_token = NULL,
            lease_until = NULL, operation_key = NULL, claim_revision = NULL
         WHERE tenant_id = ? AND watch_id = ?",
        (
            watch.version,
            canonical(&watch),
            watch.content.enabled,
            watch.next_due,
            tx.principal_id()?,
            &watch.tenant_id,
            &watch.watch_id,
        ),
    )?;
    tx.audit(store::event("watch_updated", &watch.watch_id).meta("version", watch.version))?;
    Ok(watch)
}

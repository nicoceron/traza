//! What needs attention first. The order of each case comes from its own policy.

use chrono::{NaiveDate, TimeDelta};
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Event, Key, Row, Tx, named_params, rusqlite, sealed};
use traza_kit::{
    At, Digest, Error, Page, Result, Str, canon, canonical, choice, cursor_decode, digest,
    unchecked,
};

use crate::{
    Cases, folder,
    policy::{self, Attention, Collection, Priority, Requirement},
    work::{Disposition, EvidenceKind, Execution, Identity, Kind, Outcome, Revision},
};

const ORDERING: &str = "case_policy_priority_tier_then_newest_revision_then_case_id/1";

/// How long one required check stays supported.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Window {
    pub check_id: String,
    pub missing: bool,
    pub observed_from: Option<At>,
    pub valid_until: Option<At>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OpenTask {
    pub task_id: String,
    pub title: String,
    pub owner: String,
    pub due_date: Option<NaiveDate>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Projection {
    schema_version: String,
    tenant_id: String,
    case_id: String,
    revision: i64,
    work_sha256: String,
    kind: Kind,
    title: String,
    owner: String,
    review_state: Disposition,
    updated_at: At,
    decision_expires_on: Option<NaiveDate>,
    candidate_findings: i64,
    identity_reviews_pending: i64,
    windows: Vec<Window>,
    tasks: Vec<OpenTask>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    priority_rule: Option<Priority>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    sha256: String,
}

fn windows(work: &Revision) -> Result<(Vec<Window>, Priority)> {
    let policy = policy::pinned(&work.evidence)?;
    let mut windows = Vec::new();
    if work.kind == Kind::Relationship && policy.is_none() {
        windows.push(Window {
            check_id: "published-policy-required".into(),
            missing: true,
            observed_from: None,
            valid_until: None,
        });
    }
    let rules = policy.iter().flat_map(|policy| policy.content.checks.iter());
    let mut required: Vec<&str> = rules
        .filter(|rule| rule.requirement == Requirement::Required)
        .map(|rule| &*rule.check_id)
        .chain(work.content.checks.iter().filter(|c| c.required).map(|c| &*c.check_id))
        .collect();
    required.sort_unstable();
    required.dedup();
    for id in required {
        let check = work.content.find_check(id);
        let rule = policy
            .as_ref()
            .and_then(|policy| policy.rule(id))
            .filter(|rule| rule.requirement == Requirement::Required);
        let found: Vec<_> = check
            .into_iter()
            .flat_map(|check| check.evidence_ids.iter())
            .filter_map(|id| work.evidence(id))
            .filter(|item| rule.is_none_or(|rule| policy::satisfies(rule, item)))
            .collect();
        // What a person checked rests on their signed review. When a policy asks for a file,
        // approving looks for it again.
        let by_hand = rule.is_none_or(|rule| rule.collection == Collection::Manual);
        let signed = by_hand && check.is_some_and(|c| c.review.settled() && !c.receipt.is_empty());
        let unanswered = check.is_none_or(|check| {
            check.execution != Execution::Succeeded
                || matches!(check.outcome, Outcome::NotChecked | Outcome::Unavailable)
        });
        let from = found.iter().map(|item| item.observed_at).max();
        let mut ends: Vec<At> = Vec::new();
        if let Some(rule) = rule {
            let fresh = TimeDelta::hours(rule.freshness_hours);
            ends.extend(found.iter().map(|item| item.observed_at + fresh));
        }
        if let Some(until) = check.and_then(|check| check.valid_until) {
            let day = until.succ_opt().unwrap_or(until).format("%Y-%m-%dT00:00:00Z").to_string();
            ends.extend(At::parse(&day));
        }
        if check.is_some_and(|check| check.outcome == Outcome::Stale) {
            ends.extend(from);
        }
        // An entry of a private list may expire before the evidence does.
        ends.extend(
            found
                .iter()
                .filter(|item| item.kind == EvidenceKind::PrivateList)
                .filter_map(|item| At::parse(item.text("valid_until")?)),
        );
        let missing = unanswered
            || (found.is_empty() && !signed)
            || ends.is_empty()
            || found.iter().any(|item| !item.complete);
        windows.push(Window {
            check_id: id.into(),
            missing,
            observed_from: from,
            valid_until: ends.into_iter().min(),
        });
    }
    Ok((windows, policy.map_or(Priority::DEFAULT, |policy| policy.content.priority_rule)))
}

/// Indexes a version for the queue. Runs in the transaction that saves it.
pub(crate) fn project(tx: &Tx, work: &Revision) -> Result<()> {
    let (windows, rule) = windows(work)?;
    let content = &work.content;
    let value = Projection {
        schema_version: "review-queue/1".into(),
        tenant_id: work.tenant_id.to_string(),
        case_id: work.case_id.to_string(),
        revision: work.revision,
        work_sha256: work.sha256.to_string(),
        kind: work.kind,
        title: work.title.to_string(),
        owner: content.owner.to_string(),
        review_state: content.decision.disposition,
        updated_at: work.updated_at,
        decision_expires_on: content.decision.expires_on,
        candidate_findings: content.checks.iter().filter(|c| c.open_finding()).count() as i64,
        identity_reviews_pending: content
            .checks
            .iter()
            .filter(|c| matches!(c.identity, Identity::Unresolved | Identity::Disputed))
            .count() as i64,
        windows,
        tasks: content
            .open_tasks()
            .map(|task| OpenTask {
                task_id: task.task_id.to_string(),
                title: task.title.to_string(),
                owner: task.owner.to_string(),
                due_date: task.due_date,
            })
            .collect(),
        priority_rule: (rule != Priority::DEFAULT).then_some(rule),
        sha256: String::new(),
    };
    let (payload, _) = sealed(&value, "sha256")?;
    tx.run(
        "INSERT INTO review_queue_projection (tenant_id, case_id, revision, work_sha256, kind,
            title, owner_id, review_state, updated_at, decision_expires_on, candidate_findings,
            payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rusqlite::params![
            value.tenant_id,
            value.case_id,
            value.revision,
            value.work_sha256,
            value.kind,
            value.title,
            value.owner,
            value.review_state,
            value.updated_at,
            value.decision_expires_on.map(|day| day.to_string()),
            value.candidate_findings,
            payload,
        ],
    )?;
    let sequence = tx.count("SELECT last_insert_rowid()", [])?;
    for window in &value.windows {
        tx.run(
            "INSERT INTO review_queue_evidence VALUES (?, ?, ?, ?, ?)",
            (sequence, &window.check_id, window.missing, window.observed_from, window.valid_until),
        )?;
    }
    for task in &value.tasks {
        let due = task.due_date.map(|day| day.to_string());
        tx.run(
            "INSERT INTO review_queue_task VALUES (?, ?, ?, ?)",
            (sequence, &task.task_id, &task.owner, due),
        )?;
    }
    Ok(())
}

choice! {
    pub enum Assignment {
        All = "all" => "Todo el equipo",
        Mine = "mine" => "Lo mío",
        Owned = "owned" => "Casos a mi cargo",
        Assigned = "assigned" => "Tareas asignadas a mí",
    }
}

choice! {
    pub enum Freshness {
        All = "all" => "Cualquier evidencia",
        Missing = "missing" => "Falta evidencia",
        Stale = "stale" => "Evidencia vencida",
        Current = "current" => "Evidencia al día",
    }
}

choice! {
    pub enum Seen {
        All = "all" => "Vistos y sin ver",
        Hide = "hide" => "Sin ver",
        Only = "only" => "Solo vistos",
    }
}

fn mine() -> Assignment {
    Assignment::Mine
}
fn any() -> Freshness {
    Freshness::All
}
fn hide() -> Seen {
    Seen::Hide
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QueueFilters {
    #[serde(default)]
    pub query: Str<0, 120>,
    #[serde(default)]
    pub kind: Option<Kind>,
    #[serde(default = "mine")]
    pub assignment: Assignment,
    #[serde(default)]
    pub owner: Str<0, 160>,
    #[serde(default)]
    pub review_state: Option<Disposition>,
    #[serde(default)]
    pub overdue: bool,
    #[serde(default = "any")]
    pub freshness: Freshness,
    #[serde(default = "hide")]
    pub acknowledged: Seen,
}
unchecked!(QueueFilters);

impl Default for QueueFilters {
    fn default() -> Self {
        Self {
            query: Str::default(),
            kind: None,
            assignment: mine(),
            owner: Str::default(),
            review_state: None,
            overdue: false,
            freshness: any(),
            acknowledged: hide(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QueueItem {
    pub tenant_id: String,
    pub case_id: String,
    pub revision: i64,
    pub work_sha256: String,
    pub kind: Kind,
    pub title: String,
    pub owner: String,
    pub review_state: Disposition,
    pub updated_at: At,
    pub priority: Attention,
    pub priority_rule: Priority,
    pub priority_tier: i64,
    pub missing_required: i64,
    pub stale_required: i64,
    pub candidate_findings: i64,
    pub identity_reviews_pending: i64,
    pub overdue_tasks: i64,
    pub decision_expired: bool,
    pub tasks: Vec<OpenTask>,
    pub assigned_to_me: bool,
    pub acknowledged: bool,
    pub attention_sha256: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct QueuePage {
    pub items: Vec<QueueItem>,
    pub next_cursor: Option<String>,
    pub as_of: At,
    pub projection_watermark: i64,
    pub ordering: &'static str,
    pub default_priority_rule: Priority,
    /// Cases in every page of this list.
    #[serde(skip)]
    pub total: i64,
}

/// How much is waiting, for the home page.
#[derive(Debug, Clone, Copy, Default, Serialize)]
pub struct Waiting {
    pub cases: i64,
    pub evidence: i64,
    pub findings: i64,
    pub overdue: i64,
    pub expired: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Acknowledge {
    pub expected_revision: i64,
    pub work_sha256: Digest,
    pub attention_sha256: Digest,
    pub reason: Str<10, 1000>,
}
unchecked!(Acknowledge);

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Acknowledgement {
    pub tenant_id: String,
    pub case_id: String,
    pub revision: i64,
    pub work_sha256: String,
    pub attention_sha256: String,
    pub principal_id: String,
    pub acknowledged_at: At,
    pub reason: String,
}

/// Required checks of an indexed version `p` that rest on nothing.
pub(crate) const MISSING: &str = "(SELECT count(*) FROM review_queue_evidence e
    WHERE e.sequence = p.sequence AND (e.missing = 1 OR e.observed_from > :asof))";

/// Required checks of an indexed version `p` whose evidence ended, by its own date or because
/// the private list it was compared with has a newer version.
pub(crate) const STALE: &str = "(SELECT count(*) FROM review_queue_evidence e
    WHERE e.sequence = p.sequence AND e.missing = 0 AND e.observed_from <= :asof
      AND (e.valid_until <= :asof OR EXISTS (SELECT 1 FROM private_list_case_use u
        WHERE u.tenant_id = p.tenant_id AND u.case_id = p.case_id AND u.case_revision = p.revision
          AND u.check_id = e.check_id AND u.required = 1 AND NOT EXISTS (
            SELECT 1 FROM private_list_revision h WHERE h.tenant_id = u.tenant_id
              AND h.list_id = u.list_id AND h.status = 'active'
              AND h.content_version = u.list_version AND h.retain_until >= :day
              AND h.review_due_on >= :day AND h.revision = (SELECT max(r.revision)
                FROM private_list_revision r WHERE r.tenant_id = u.tenant_id
                  AND r.list_id = u.list_id)))))";

/// Every open case with its live counts, ranked by the rule of its policy.
fn ranked() -> String {
    let [gaps, findings] = [Priority::GapsFirst, Priority::FindingsFirst].map(Priority::as_str);
    format!(
        "WITH available AS (
          SELECT p.*, {MISSING} AS missing_required, {STALE} AS stale_required,
            (SELECT count(*) FROM review_queue_task t WHERE t.sequence = p.sequence
               AND t.due_date < :day) AS overdue_tasks,
            EXISTS (SELECT 1 FROM review_queue_task t WHERE t.sequence = p.sequence
               AND t.owner_id = :actor) AS assigned_to_me,
            (p.decision_expires_on IS NOT NULL AND p.decision_expires_on <= :day)
               AS decision_expired,
            COALESCE(p.payload_json ->> '$.priority_rule', '{gaps}') AS priority_rule
          FROM review_queue_projection p JOIN cases_case c ON c.case_id = p.case_id
          WHERE p.tenant_id = :tenant AND p.sequence <= :watermark AND {visible}
            AND p.revision = (SELECT max(v.revision) FROM review_queue_projection v
               WHERE v.tenant_id = p.tenant_id AND v.case_id = p.case_id
                 AND v.sequence <= :watermark)
        ), ranked AS (
          SELECT a.*,
            CASE WHEN (CASE priority_rule WHEN '{findings}' THEN candidate_findings
                       ELSE missing_required + stale_required END) > 0 THEN 0
                 WHEN (CASE priority_rule WHEN '{findings}' THEN missing_required + stale_required
                       ELSE candidate_findings END) > 0 THEN 1
                 ELSE 2 END AS priority_rank,
            EXISTS (SELECT 1 FROM review_queue_acknowledgement k WHERE k.tenant_id = a.tenant_id
               AND k.case_id = a.case_id AND k.revision = a.revision AND k.principal_id = :actor
               AND k.missing_required = a.missing_required AND k.stale_required = a.stale_required
               AND k.overdue_tasks = a.overdue_tasks AND k.decision_expired = a.decision_expired
               AND k.acknowledged_at <= :asof) AS acknowledged
          FROM available a
        ) ",
        visible = folder::VISIBLE,
    )
}

fn damaged() -> Error {
    Error::integrity("REVIEW_QUEUE_INTEGRITY", "La cola de revisión no coincide con el caso.")
}

type Raw = (String, i64, i64, i64, bool, bool, bool, String, String, String);

fn raw(row: &Row<'_>) -> rusqlite::Result<Raw> {
    Ok((
        row.get("payload_json")?,
        row.get("missing_required")?,
        row.get("stale_required")?,
        row.get("overdue_tasks")?,
        row.get("decision_expired")?,
        row.get("assigned_to_me")?,
        row.get("acknowledged")?,
        row.get("priority_rank").map(|rank: i64| rank.to_string())?,
        row.get("updated_at")?,
        row.get("case_id")?,
    ))
}

fn item(tx: &Tx, row: &Raw) -> Result<QueueItem> {
    let (payload, missing, stale, overdue, expired, assigned, acknowledged, ..) = row;
    let value: Projection = serde_json::from_str(payload).map_err(|_| damaged())?;
    canon::verify_sealed(payload, "sha256", &value.sha256).map_err(|_| damaged())?;
    let bound = tx.exists(
        "SELECT 1 FROM work_revision WHERE tenant_id = ? AND case_id = ? AND revision = ? AND sha256 = ?",
        (&value.tenant_id, &value.case_id, value.revision, &value.work_sha256),
    )?;
    if !bound {
        return Err(damaged());
    }
    let rule = value.priority_rule.unwrap_or(Priority::DEFAULT);
    let (tier, category) = rule.tier(missing + stale, value.candidate_findings);
    let attention = json!({
        "work_sha256": value.work_sha256,
        "missing_required": missing,
        "stale_required": stale,
        "overdue_tasks": overdue,
        "decision_expired": expired,
    });
    Ok(QueueItem {
        tenant_id: value.tenant_id,
        case_id: value.case_id,
        revision: value.revision,
        work_sha256: value.work_sha256,
        kind: value.kind,
        title: value.title,
        owner: value.owner,
        review_state: value.review_state,
        updated_at: value.updated_at,
        priority: category,
        priority_rule: rule,
        priority_tier: tier,
        missing_required: *missing,
        stale_required: *stale,
        candidate_findings: value.candidate_findings,
        identity_reviews_pending: value.identity_reviews_pending,
        overdue_tasks: *overdue,
        decision_expired: *expired,
        tasks: value.tasks,
        assigned_to_me: *assigned,
        acknowledged: *acknowledged,
        attention_sha256: digest(&attention),
    })
}

const PENDING: &str = "SELECT w.payload_json FROM work_revision w
    WHERE (?1 IS NULL OR w.tenant_id = ?1)
      AND w.revision = (SELECT max(v.revision) FROM work_revision v
        WHERE v.tenant_id = w.tenant_id AND v.case_id = w.case_id)
      AND NOT EXISTS (SELECT 1 FROM review_queue_projection p WHERE p.tenant_id = w.tenant_id
        AND p.case_id = w.case_id AND p.revision = w.revision) LIMIT ?2";

/// Whether some case of the workspace has not been indexed yet.
pub(crate) fn pending(tx: &Tx) -> Result<bool> {
    tx.exists(PENDING, (tx.tenant()?, 1))
}

/// Indexes cases that came from an earlier installation. Returns whether any remain.
pub fn backfill(tx: &Tx, limit: i64) -> Result<bool> {
    tx.require("internal:review_queue_backfill")?;
    for payload in tx.values::<String>(PENDING, (None::<String>, limit))? {
        project(tx, &serde_json::from_str(&payload)?)?;
    }
    tx.exists(PENDING, (None::<String>, 1))
}

pub fn list(
    tx: &Tx,
    filters: &QueueFilters,
    cursor: Option<&str>,
    limit: usize,
) -> Result<QueuePage> {
    tx.require("case:read")?;
    let (tenant, actor) = (tx.tenant()?, tx.principal_id()?);
    if pending(tx)? {
        return Err(Error::unavailable(
            "REVIEW_QUEUE_INDEX_PENDING",
            "La cola se está preparando. Vuelve en unos segundos.",
        ));
    }
    let scope = format!("review-queue:{tenant}:{actor}:{}", digest(filters));
    let newest = tx.count(
        "SELECT COALESCE(max(sequence), 0) FROM review_queue_projection WHERE tenant_id = ?",
        [tenant],
    )?;
    let anchor = cursor_decode(cursor, &scope)?.map(|values| position(&values, tx.now(), newest));
    let anchor = anchor.transpose()?;
    let as_of = anchor.as_ref().map_or(tx.now(), |anchor| anchor.as_of);
    let watermark = anchor.as_ref().map_or(newest, |anchor| anchor.watermark);
    let owner = (!filters.owner.is_empty()).then_some(&*filters.owner);
    let rows = tx.all(
        &format!(
            "{}, listed AS (
               SELECT *, count(*) OVER () AS total FROM ranked
               WHERE (:query = '' OR instr(fold(title), fold(:query)) > 0)
               AND (:kind IS NULL OR kind = :kind) AND (:owner IS NULL OR owner_id = :owner)
               AND (:state IS NULL OR review_state = :state)
               AND CASE :assignment WHEN 'mine' THEN owner_id = :actor OR assigned_to_me
                     WHEN 'owned' THEN owner_id = :actor WHEN 'assigned' THEN assigned_to_me
                     ELSE 1 END
               AND (:overdue = 0 OR overdue_tasks > 0 OR decision_expired)
               AND CASE :freshness WHEN 'missing' THEN missing_required > 0
                     WHEN 'stale' THEN stale_required > 0
                     WHEN 'current' THEN missing_required + stale_required = 0 ELSE 1 END
               AND CASE :seen WHEN 'hide' THEN NOT acknowledged WHEN 'only' THEN acknowledged
                     ELSE 1 END
             ) SELECT * FROM listed
             WHERE :rank IS NULL OR priority_rank > :rank OR (priority_rank = :rank
               AND (updated_at < :updated OR (updated_at = :updated AND case_id > :last)))
             ORDER BY priority_rank, updated_at DESC, case_id LIMIT :limit",
            ranked()
        ),
        named_params! {
            ":tenant": tenant,
            ":actor": actor,
            ":asof": as_of,
            ":day": as_of.date().to_string(),
            ":watermark": watermark,
            ":query": &*filters.query,
            ":kind": filters.kind,
            ":owner": owner,
            ":state": filters.review_state,
            ":assignment": filters.assignment,
            ":overdue": filters.overdue,
            ":freshness": filters.freshness,
            ":seen": filters.acknowledged,
            ":rank": anchor.as_ref().map(|anchor| anchor.rank),
            ":updated": anchor.as_ref().map(|anchor| &anchor.updated),
            ":last": anchor.as_ref().map(|anchor| &anchor.last),
            ":limit": limit as i64 + 1,
        },
        |row| Ok((raw(row)?, row.get("total")?)),
    )?;
    let page = Page::from_rows(rows, limit, &scope, |(row, _)| {
        vec![as_of.stamp(), watermark.to_string(), row.7.clone(), row.8.clone(), row.9.clone()]
    });
    Ok(QueuePage {
        items: page.items.iter().map(|(row, _)| item(tx, row)).collect::<Result<_>>()?,
        next_cursor: page.next_cursor,
        as_of,
        projection_watermark: watermark,
        ordering: ORDERING,
        default_priority_rule: Priority::DEFAULT,
        total: page.items.first().map_or(0, |(_, total)| *total),
    })
}

/// Totals over everything a person has to look at.
pub fn waiting(tx: &Tx) -> Result<Waiting> {
    tx.require("case:read")?;
    let row = tx.one(
        &format!(
            "{} SELECT count(*), COALESCE(sum(missing_required + stale_required > 0), 0),
                COALESCE(sum(candidate_findings > 0), 0), COALESCE(sum(overdue_tasks), 0),
                COALESCE(sum(decision_expired), 0)
             FROM ranked WHERE NOT acknowledged AND (owner_id = :actor OR assigned_to_me)
               AND (priority_rank < 2 OR overdue_tasks > 0 OR decision_expired)",
            ranked()
        ),
        named_params! {
            ":tenant": tx.tenant()?,
            ":actor": tx.principal_id()?,
            ":asof": tx.now(),
            ":day": tx.now().date().to_string(),
            ":watermark": i64::MAX,
        },
        |row| {
            Ok(Waiting {
                cases: row.get(0)?,
                evidence: row.get(1)?,
                findings: row.get(2)?,
                overdue: row.get(3)?,
                expired: row.get(4)?,
            })
        },
    )?;
    Ok(row.unwrap_or_default())
}

/// The queue entry of one case, or `None` when the case has no saved work.
pub fn entry(tx: &Tx, case: &str) -> Result<Option<QueueItem>> {
    let row = tx.one(
        &format!("{} SELECT * FROM ranked WHERE case_id = :case", ranked()),
        named_params! {
            ":tenant": tx.tenant()?,
            ":actor": tx.principal_id()?,
            ":asof": tx.now(),
            ":day": tx.now().date().to_string(),
            ":watermark": i64::MAX,
            ":case": case,
        },
        raw,
    )?;
    row.map(|row| item(tx, &row)).transpose()
}

struct Anchor {
    as_of: At,
    watermark: i64,
    rank: i64,
    updated: String,
    last: String,
}

/// A page token holds for fifteen minutes, so the order cannot shift under the reader.
fn position(values: &[String], now: At, newest: i64) -> Result<Anchor> {
    let parsed = (|| {
        let [as_of, watermark, rank, updated, last] = values else { return None };
        let anchor = Anchor {
            as_of: At::parse(as_of)?,
            watermark: watermark.parse().ok()?,
            rank: rank.parse().ok()?,
            updated: updated.clone(),
            last: last.clone(),
        };
        let recent = anchor.as_of <= now && anchor.as_of + TimeDelta::minutes(15) >= now;
        let known = (0..=newest).contains(&anchor.watermark) && (0..=2).contains(&anchor.rank);
        (recent && known).then_some(anchor)
    })();
    parsed.ok_or_else(|| {
        Error::invalid("REVIEW_QUEUE_CURSOR_INVALID", "La cola cambió. Vuelve a la primera página.")
    })
}

fn stale() -> Error {
    Error::conflict("REVIEW_QUEUE_STALE", "El caso cambió. Ábrelo de nuevo.")
}

impl Cases {
    /// Hides a case from the person's queue until something about it changes. It approves
    /// nothing.
    pub fn acknowledge(
        &self,
        tx: &Tx,
        case: &str,
        body: &Acknowledge,
        key: &Key,
    ) -> Result<Acknowledgement> {
        tx.require("case:write")?;
        folder::visible(tx, case)?;
        let (tenant, person) = (tx.tenant()?, tx.principal_id()?);
        let mut request = serde_json::to_value(body)?;
        request["case_id"] = json!(case);
        let (hash, request) = (digest(&key.as_str()), digest(&request));
        let earlier = tx.one(
            "SELECT principal_id, request_sha256, payload_json FROM review_queue_operation
             WHERE tenant_id = ? AND key_hash = ?",
            (tenant, &hash),
            |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?))
            },
        )?;
        if let Some((who, stored, payload)) = earlier {
            if who == person && stored == request {
                return Ok(serde_json::from_str(&payload)?);
            }
            return Err(Error::conflict(
                "REVIEW_QUEUE_KEY_CONFLICT",
                "Esa clave ya se usó para otra acción.",
            ));
        }
        let work = self.get(tx, case, None)?;
        if work.revision != body.expected_revision || work.sha256 != body.work_sha256 {
            return Err(stale());
        }
        let item = entry(tx, case)?.ok_or_else(stale)?;
        if item.revision != work.revision || item.attention_sha256 != *body.attention_sha256 {
            return Err(stale());
        }
        let record = Acknowledgement {
            tenant_id: tenant.into(),
            case_id: case.into(),
            revision: work.revision,
            work_sha256: work.sha256.to_string(),
            attention_sha256: item.attention_sha256.clone(),
            principal_id: person.into(),
            acknowledged_at: tx.now(),
            reason: body.reason.to_string(),
        };
        tx.run(
            "INSERT OR IGNORE INTO review_queue_acknowledgement
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tenant,
                case,
                work.revision,
                person,
                &item.attention_sha256,
                item.missing_required,
                item.stale_required,
                item.overdue_tasks,
                item.decision_expired,
                tx.now(),
                canonical(&record),
            ),
        )?;
        let saved: String = tx
            .value(
                "SELECT payload_json FROM review_queue_acknowledgement WHERE tenant_id = ?
                   AND case_id = ? AND revision = ? AND principal_id = ? AND attention_sha256 = ?",
                (tenant, case, work.revision, person, &item.attention_sha256),
            )?
            .ok_or_else(|| Error::internal("acknowledgement vanished"))?;
        tx.run(
            "INSERT INTO review_queue_operation VALUES (?, ?, ?, ?, ?)",
            (tenant, hash, person, request, &saved),
        )?;
        tx.audit(
            Event::new("review_attention_acknowledged", "case:write", "case", case)
                .reason("attention_only_not_approval")
                .meta("revision", work.revision)
                .meta("attention_sha256", &item.attention_sha256)
                .meta("reason", &body.reason),
        )?;
        Ok(serde_json::from_str(&saved)?)
    }
}

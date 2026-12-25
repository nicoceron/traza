//! Every case of the workspace, with filters and a stable order.
//!
//! All the pages of one reading look at the same moment, so nobody misses a case or sees it
//! twice while others keep working. A folder without analysis keeps no versions, so one that
//! changes meanwhile waits at the start of the next reading. Filters never show more than a
//! person may already open.

use chrono::{Datelike, NaiveDate, NaiveTime, TimeDelta};
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Row, Tx, named_params, rusqlite};
use traza_kit::{
    At, Error, Identifier, Page, Result, Str, choice, cursor_decode, digest, nit,
    text::{fold, words},
};

use crate::{
    Cases,
    folder::{CaseStatus, VISIBLE},
    named,
    queue::{self, Freshness, MISSING, STALE},
    work::{Disposition, Kind, Review, Revision, ShortlistStatus, Stage},
};

/// Minutes that the pages of one reading stay consistent.
const SNAPSHOT: i64 = 60;

choice! {
    /// What a case tracks. A folder whose analysis has not started is also a case.
    pub enum Shelf {
        Opportunity = "opportunity" => "Oportunidad",
        Shortlist = "shortlist" => "Proveedores",
        Relationship = "relationship" => "Contraparte",
        Market = "market" => "Mercado",
        Case = "case" => "Sin análisis",
    }
}

impl From<Kind> for Shelf {
    fn from(kind: Kind) -> Self {
        match kind {
            Kind::Opportunity => Self::Opportunity,
            Kind::Shortlist => Self::Shortlist,
            Kind::Relationship => Self::Relationship,
            Kind::Market => Self::Market,
        }
    }
}

/// Where a case stands. Each kind tracks something different.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "String", into = "String")]
pub enum State {
    Decision(Disposition),
    Deal(Stage),
    Quotes(ShortlistStatus),
    Folder(CaseStatus),
}

impl State {
    pub fn all() -> impl Iterator<Item = Self> {
        let decisions = Disposition::ALL.iter().copied().map(Self::Decision);
        let deals = Stage::ALL.iter().copied().map(Self::Deal);
        let quotes = ShortlistStatus::ALL.iter().copied().map(Self::Quotes);
        let folders = CaseStatus::ALL.iter().copied().map(Self::Folder);
        decisions.chain(deals).chain(quotes).chain(folders)
    }

    pub fn of(work: &Revision) -> Self {
        let content = &work.content;
        match (&content.qualification, &content.shortlist) {
            (Some(deal), _) => Self::Deal(deal.status),
            (None, Some(list)) => Self::Quotes(list.status),
            (None, None) => Self::Decision(content.decision.disposition),
        }
    }

    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Decision(value) => value.as_str(),
            Self::Deal(value) => value.as_str(),
            Self::Quotes(value) => value.as_str(),
            Self::Folder(value) => value.as_str(),
        }
    }

    pub const fn label(self) -> &'static str {
        match self {
            Self::Decision(value) => value.label(),
            Self::Deal(value) => value.label(),
            Self::Quotes(value) => value.label(),
            Self::Folder(value) => value.label(),
        }
    }

    /// Its value in an address. Alone, the same word may belong to two kinds.
    pub fn code(self) -> String {
        let of = match self {
            Self::Decision(_) => "decision",
            Self::Deal(_) => "oportunidad",
            Self::Quotes(_) => "seleccion",
            Self::Folder(_) => "caso",
        };
        format!("{of}-{}", self.as_str())
    }
}

impl From<State> for String {
    fn from(state: State) -> Self {
        state.code()
    }
}

impl TryFrom<String> for State {
    type Error = &'static str;
    fn try_from(code: String) -> std::result::Result<Self, Self::Error> {
        Self::all().find(|state| state.code() == code).ok_or("CASE_STATE_UNKNOWN")
    }
}

choice! {
    /// How far the review of the checks of a case has gone.
    pub enum Checks {
        Unreviewed = "unreviewed" => "Con alguna sin revisar",
        Escalated = "escalated" => "Con alguna escalada",
        NeedsInformation = "needs_information" => "Con alguna a la que le falta información",
        Complete = "complete" => "Todas revisadas",
    }
}

choice! {
    /// When something in a case has to be looked at again.
    pub enum Due {
        Now = "hoy" => "Venció o vence hoy",
        Week = "semana" => "En 7 días o antes",
        Month = "mes" => "En 30 días o antes",
        Never = "sin-fecha" => "Sin fecha",
    }
}

impl Due {
    /// How far ahead it looks.
    fn ahead(self) -> TimeDelta {
        TimeDelta::days(match self {
            Self::Now | Self::Never => 0,
            Self::Week => 7,
            Self::Month => 30,
        })
    }
}

choice! {
    pub enum Order {
        Recent = "reciente" => "Lo último que cambió",
        Next = "proxima" => "Lo que vence primero",
    }
}

choice! {
    /// Which date of a case comes next.
    pub enum Next {
        Decision = "decision" => "Decisión",
        Evidence = "evidence" => "Evidencia",
        Task = "task" => "Tarea",
        Deal = "deal" => "Siguiente paso",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct LibraryFilters {
    /// Words of the title or of the companies and buyers of the case, an exact NIT or the
    /// identifier of a case.
    pub query: Str<0, 120>,
    pub kind: Option<Shelf>,
    pub owner: Option<Identifier>,
    /// Who has an open task in the case.
    pub assignee: Option<Identifier>,
    /// Who recorded the decision.
    pub reviewer: Option<Identifier>,
    pub checks: Option<Checks>,
    pub state: Option<State>,
    pub freshness: Freshness,
    pub due: Option<Due>,
    /// Calendar days in Colombia, both included.
    pub updated_from: Option<NaiveDate>,
    pub updated_to: Option<NaiveDate>,
    pub order: Order,
}

impl Default for LibraryFilters {
    fn default() -> Self {
        Self {
            query: Str::default(),
            kind: None,
            owner: None,
            assignee: None,
            reviewer: None,
            checks: None,
            state: None,
            freshness: Freshness::All,
            due: None,
            updated_from: None,
            updated_to: None,
            order: Order::Recent,
        }
    }
}

impl LibraryFilters {
    /// Fails when no case could ever match, and says why.
    fn check(&self) -> Result<()> {
        let refused = |text: &'static str| Err(Error::invalid("CASE_LIBRARY_QUERY_INVALID", text));
        let days = [self.updated_from, self.updated_to];
        if days.iter().flatten().any(|day| !(2000..=2100).contains(&day.year())) {
            return refused("Elige fechas entre los años 2000 y 2100.");
        }
        if matches!(days, [Some(from), Some(to)] if from > to) {
            return refused("La primera fecha es posterior a la segunda.");
        }
        let people = [&self.owner, &self.assignee, &self.reviewer];
        let analysed = people.iter().any(|person| person.is_some())
            || self.checks.is_some()
            || self.state.is_some_and(|state| !matches!(state, State::Folder(_)));
        if self.kind == Some(Shelf::Case) && analysed {
            return refused(
                "Un caso sin análisis todavía no tiene persona a cargo, tareas, verificaciones ni decisión.",
            );
        }
        Ok(())
    }

    /// The state asked for, in the place of its own column.
    fn states(&self) -> [Option<&'static str>; 4] {
        let mut codes = [None; 4];
        if let Some(state) = self.state {
            let place = match state {
                State::Decision(_) => 0,
                State::Deal(_) => 1,
                State::Quotes(_) => 2,
                State::Folder(_) => 3,
            };
            codes[place] = Some(state.as_str());
        }
        codes
    }

    /// The words a case must have, as a JSON list.
    fn terms(&self) -> Option<String> {
        let mut terms = words(&self.query);
        // A text made of signs is looked for as it is, not taken for an empty search.
        if terms.is_empty() && !self.query.is_empty() {
            terms.push(fold(&self.query));
        }
        (!terms.is_empty()).then(|| json!(terms).to_string())
    }
}

/// The instant when a calendar day starts in Colombia.
fn starts(day: NaiveDate) -> At {
    At::new(day.and_time(NaiveTime::MIN).and_utc()) + TimeDelta::hours(5)
}

#[derive(Debug, Clone, Serialize)]
pub struct LibraryItem {
    pub case_id: String,
    pub title: String,
    pub kind: Shelf,
    pub status: &'static str,
    #[serde(skip)]
    pub state: State,
    /// Someone may close the folder of a case without changing its decision.
    #[serde(skip)]
    pub folder: CaseStatus,
    pub revision: Option<i64>,
    pub work_sha256: Option<String>,
    pub owner: Option<String>,
    pub disposition: Option<Disposition>,
    pub decided_by: Option<String>,
    pub subjects: Vec<String>,
    pub subject_count: i64,
    /// Checks that must rest on evidence. Zero is not the same as having them all.
    #[serde(skip)]
    pub required: i64,
    pub missing_required: i64,
    pub stale_required: i64,
    pub unreviewed_checks: i64,
    pub candidate_findings: i64,
    pub open_tasks: i64,
    pub assigned_to_me: bool,
    pub has_opportunity_evidence: bool,
    pub updated_at: At,
    /// The first date that asks for attention, and what it belongs to.
    #[serde(skip)]
    pub next: Option<(NaiveDate, Next)>,
}

#[derive(Debug, Clone, Serialize)]
pub struct LibraryPage {
    pub items: Vec<LibraryItem>,
    pub next_cursor: Option<String>,
    pub as_of: At,
    pub projection_watermark: i64,
    pub order: &'static str,
    /// Cases that match in every page.
    #[serde(skip)]
    pub total: i64,
}

/// The cases a person asked for, each with its counts at one moment.
fn matching() -> String {
    format!(
        "WITH asked AS (
          SELECT c.tenant_id, c.case_id, c.title, c.status AS folder, l.sequence, l.revision,
            l.kind, l.owner_id, l.review_state, l.work_sha256, l.candidate_findings,
            l.decision_expires_on, COALESCE(l.updated_at, cpdi_utc_deadline(c.updated_at)) AS moved
          FROM cases_case c
          LEFT JOIN review_queue_projection l ON l.tenant_id = c.tenant_id
            AND l.case_id = c.case_id AND l.revision = (SELECT max(v.revision)
               FROM review_queue_projection v WHERE v.tenant_id = c.tenant_id
                 AND v.case_id = c.case_id AND v.sequence <= :watermark)
          WHERE c.tenant_id = :tenant AND {VISIBLE}
            AND (l.sequence IS NOT NULL OR cpdi_utc_deadline(c.updated_at) <= :asof)
            AND (:kind IS NULL OR COALESCE(l.kind, 'case') = :kind)
            AND (:owner IS NULL OR l.owner_id = :owner)
            AND (:assignee IS NULL OR EXISTS (SELECT 1 FROM review_queue_task t
                WHERE t.sequence = l.sequence AND t.owner_id = :assignee))
            AND (:decision IS NULL OR l.review_state = :decision)
            AND (:folder IS NULL OR c.status = :folder)
            AND (:words IS NULL OR c.case_id = :query
                OR EXISTS (SELECT 1 FROM work_company n WHERE n.nit = :nit
                  AND n.tenant_id = c.tenant_id AND n.case_id = c.case_id)
                OR NOT EXISTS (SELECT 1 FROM json_each(:words) word WHERE instr(fold(c.title || ' '
                  || COALESCE((SELECT group_concat(s.label, ' ') FROM cases_case_subject s
                       WHERE s.tenant_id = c.tenant_id AND s.case_id = c.case_id), '') || ' '
                  || COALESCE((SELECT group_concat(n.name, ' ') FROM work_company n
                       WHERE n.tenant_id = c.tenant_id AND n.case_id = c.case_id), '')
                  ), word.value) = 0))
            AND (COALESCE(:reviewer, :checks, :stage, :quotes) IS NULL
              OR EXISTS (SELECT 1 FROM work_revision w
                WHERE w.tenant_id = c.tenant_id AND w.case_id = c.case_id
                  AND w.revision = l.revision
                  AND (:reviewer IS NULL OR w.payload_json ->> '$.decision_by' = :reviewer)
                  AND (:stage IS NULL
                    OR w.payload_json ->> '$.content.qualification.status' = :stage)
                  AND (:quotes IS NULL
                    OR w.payload_json ->> '$.content.shortlist.status' = :quotes)
                  AND CASE WHEN :checks IS NULL THEN 1
                    WHEN :checks <> 'complete' THEN EXISTS (
                      SELECT 1 FROM json_each(w.payload_json, '$.content.checks') k
                      WHERE k.value ->> '$.review' = :checks)
                    ELSE json_array_length(w.payload_json, '$.content.checks') > 0 AND NOT EXISTS (
                      SELECT 1 FROM json_each(w.payload_json, '$.content.checks') k
                      WHERE k.value ->> '$.review' NOT IN ('accepted', 'rejected_match')) END))
        ), measured AS MATERIALIZED (
          SELECT p.*, {MISSING} AS missing_required, {STALE} AS stale_required,
            (SELECT count(*) FROM review_queue_evidence e WHERE e.sequence = p.sequence)
              AS required,
            (SELECT count(*) FROM review_queue_task t WHERE t.sequence = p.sequence) AS open_tasks,
            EXISTS (SELECT 1 FROM review_queue_task t WHERE t.sequence = p.sequence
               AND t.owner_id = :actor) AS assigned_to_me,
            CASE WHEN p.folder <> 'closed' THEN p.decision_expires_on END AS decision_day,
            CASE WHEN p.folder <> 'closed' THEN (SELECT min(date(e.valid_until, '-5 hours'))
               FROM review_queue_evidence e WHERE e.sequence = p.sequence AND e.missing = 0)
               END AS evidence_day,
            CASE WHEN p.folder <> 'closed' THEN (SELECT min(t.due_date)
               FROM review_queue_task t WHERE t.sequence = p.sequence) END AS task_day,
            CASE WHEN p.folder <> 'closed' AND p.kind = 'opportunity' THEN (
               SELECT w.payload_json ->> '$.content.qualification.due_date' FROM work_revision w
               WHERE w.tenant_id = p.tenant_id AND w.case_id = p.case_id
                 AND w.revision = p.revision AND w.payload_json ->> '$.content.qualification.status'
                   NOT IN ('won', 'lost', 'closed', 'not_relevant')) END AS deal_day
          FROM asked p
        ), dated AS (
          SELECT *, min(COALESCE(decision_day, '9999-12-31'), COALESCE(evidence_day, '9999-12-31'),
            COALESCE(task_day, '9999-12-31'), COALESCE(deal_day, '9999-12-31')) AS next_day
          FROM measured
        ), matched AS MATERIALIZED (
          SELECT * FROM dated
          WHERE CASE :freshness WHEN 'missing' THEN missing_required > 0
                WHEN 'stale' THEN stale_required > 0
                WHEN 'current' THEN sequence IS NOT NULL AND missing_required + stale_required = 0
                ELSE 1 END
            AND CASE WHEN :due IS NULL THEN 1 WHEN :due = 'sin-fecha' THEN next_day = '9999-12-31'
                ELSE next_day <= :until END
            AND (:from IS NULL OR moved >= :from) AND (:to IS NULL OR moved < :to)
        ) "
    )
}

/// One page of [`matching`] in a given order. The case breaks ties, so the order never shifts.
fn page(order: Order) -> String {
    let (key, after, sort) = match order {
        Order::Recent => ("moved", "<", "DESC"),
        Order::Next => ("next_day", ">", "ASC"),
    };
    format!(
        "{} SELECT m.*, (SELECT count(*) FROM matched) AS total,
           EXISTS (SELECT 1 FROM cases_opportunity_evidence e
              WHERE e.tenant_id = m.tenant_id AND e.case_id = m.case_id) AS purchases,
           (SELECT count(*) FROM cases_case_subject s
              WHERE s.tenant_id = m.tenant_id AND s.case_id = m.case_id) AS subject_count,
           (SELECT json_group_array(label) FROM (SELECT substr(s.label, 1, 500) AS label
              FROM cases_case_subject s WHERE s.tenant_id = m.tenant_id
                AND s.case_id = m.case_id ORDER BY s.added_at, s.case_subject_id LIMIT 5))
              AS subjects
         FROM (SELECT *, {key} AS key FROM matched) m
         WHERE :key IS NULL OR (key, case_id) {after} (:key, :last)
         ORDER BY key {sort}, case_id {sort} LIMIT :limit",
        matching()
    )
}

/// One row of [`matching`], before reading the case it stands for.
struct Found {
    case: String,
    title: String,
    folder: CaseStatus,
    work: Option<Indexed>,
    required: i64,
    missing: i64,
    stale: i64,
    tasks: i64,
    mine: bool,
    purchases: bool,
    subjects: String,
    subject_count: i64,
    moved: String,
    next: Option<(String, Next)>,
    key: String,
    total: i64,
}

/// What the index says about the newest version of a case.
#[derive(PartialEq)]
struct Indexed {
    revision: i64,
    kind: Kind,
    owner: String,
    disposition: Disposition,
    sha256: String,
    findings: i64,
}

fn found(row: &Row<'_>) -> rusqlite::Result<Found> {
    let work = match row.get("revision")? {
        None => None,
        Some(revision) => Some(Indexed {
            revision,
            kind: row.get("kind")?,
            owner: row.get("owner_id")?,
            disposition: row.get("review_state")?,
            sha256: row.get("work_sha256")?,
            findings: row.get("candidate_findings")?,
        }),
    };
    let mut days = Vec::new();
    for (name, what) in [
        ("decision_day", Next::Decision),
        ("evidence_day", Next::Evidence),
        ("task_day", Next::Task),
        ("deal_day", Next::Deal),
    ] {
        days.extend(row.get::<_, Option<String>>(name)?.map(|day| (day, what)));
    }
    Ok(Found {
        case: row.get("case_id")?,
        title: row.get("title")?,
        folder: row.get("folder")?,
        work,
        required: row.get("required")?,
        missing: row.get("missing_required")?,
        stale: row.get("stale_required")?,
        tasks: row.get("open_tasks")?,
        mine: row.get("assigned_to_me")?,
        purchases: row.get("purchases")?,
        subjects: row.get("subjects")?,
        subject_count: row.get("subject_count")?,
        moved: row.get("moved")?,
        next: days.into_iter().min(),
        key: row.get("key")?,
        total: row.get("total")?,
    })
}

/// Where the next page starts, in the moment the first one looked at.
struct Anchor {
    as_of: At,
    watermark: i64,
    key: String,
    last: String,
}

fn position(values: &[String], now: At, newest: i64) -> Result<Anchor> {
    let parsed = (|| {
        let [as_of, watermark, key, last] = values else { return None };
        let anchor = Anchor {
            as_of: At::parse(as_of)?,
            watermark: watermark.parse().ok()?,
            key: key.clone(),
            last: last.clone(),
        };
        let recent = anchor.as_of <= now && anchor.as_of + TimeDelta::minutes(SNAPSHOT) >= now;
        (recent && (0..=newest).contains(&anchor.watermark)).then_some(anchor)
    })();
    parsed.ok_or_else(|| {
        Error::invalid(
            "CASE_LIBRARY_CURSOR_INVALID",
            "La lista cambió desde que la abriste. Vuelve a la primera página.",
        )
    })
}

/// Fails while some case has not been read by the indexes this list relies on.
fn ready(tx: &Tx, filters: &LibraryFilters) -> Result<()> {
    if queue::pending(tx)? || (!filters.query.is_empty() && named::pending(tx)?) {
        return Err(Error::unavailable(
            "REVIEW_QUEUE_INDEX_PENDING",
            "Traza todavía está preparando la lista completa. Vuelve en unos segundos.",
        ));
    }
    Ok(())
}

pub fn list(
    tx: &Tx,
    cases: &Cases,
    filters: &LibraryFilters,
    cursor: Option<&str>,
    limit: usize,
) -> Result<LibraryPage> {
    tx.require("case:read")?;
    filters.check()?;
    ready(tx, filters)?;
    let (tenant, actor) = (tx.tenant()?, tx.principal_id()?);
    let scope = format!("case-library:{tenant}:{actor}:{}", digest(filters));
    let newest = tx.count(
        "SELECT COALESCE(max(sequence), 0) FROM review_queue_projection WHERE tenant_id = ?",
        [tenant],
    )?;
    let anchor = cursor_decode(cursor, &scope)?.map(|values| position(&values, tx.now(), newest));
    let anchor = anchor.transpose()?;
    let as_of = anchor.as_ref().map_or(tx.now(), |anchor| anchor.as_of);
    let watermark = anchor.as_ref().map_or(newest, |anchor| anchor.watermark);
    let [decision, stage, quotes, folder] = filters.states();
    let rows = tx.all(
        &page(filters.order),
        named_params! {
            ":tenant": tenant,
            ":actor": actor,
            ":asof": as_of,
            ":day": as_of.date().to_string(),
            ":watermark": watermark,
            ":kind": filters.kind,
            ":owner": filters.owner.as_deref(),
            ":assignee": filters.assignee.as_deref(),
            ":reviewer": filters.reviewer.as_deref(),
            ":decision": decision,
            ":stage": stage,
            ":quotes": quotes,
            ":folder": folder,
            ":checks": filters.checks,
            ":words": filters.terms(),
            ":query": filters.query.trim(),
            ":nit": nit::parse(&filters.query).map(|nit| nit.base),
            ":freshness": filters.freshness,
            ":due": filters.due,
            ":until": (as_of.local_date() + filters.due.map_or(TimeDelta::zero(), Due::ahead)).to_string(),
            ":from": filters.updated_from.map(starts),
            ":to": filters.updated_to.and_then(|day| day.succ_opt()).map(starts),
            ":key": anchor.as_ref().map(|anchor| &anchor.key),
            ":last": anchor.as_ref().map(|anchor| &anchor.last),
            ":limit": limit as i64 + 1,
        },
        found,
    )?;
    let total = rows.first().map_or(0, |row| row.total);
    let page = Page::from_rows(rows, limit, &scope, |row| {
        vec![as_of.stamp(), watermark.to_string(), row.key.clone(), row.case.clone()]
    });
    Ok(LibraryPage {
        items: page
            .items
            .into_iter()
            .map(|row| item(tx, cases, row, as_of))
            .collect::<Result<_>>()?,
        next_cursor: page.next_cursor,
        as_of,
        projection_watermark: watermark,
        order: "updated_desc_case_id/1",
        total,
    })
}

/// Everyone in charge of some case that this person may open.
pub fn owners(tx: &Tx) -> Result<Vec<String>> {
    tx.require("case:read")?;
    tx.values(
        &format!(
            "SELECT DISTINCT p.owner_id FROM review_queue_projection p
             JOIN cases_case c ON c.tenant_id = p.tenant_id AND c.case_id = p.case_id
             WHERE p.tenant_id = ? AND {VISIBLE}
               AND p.revision = (SELECT max(v.revision) FROM review_queue_projection v
                 WHERE v.tenant_id = p.tenant_id AND v.case_id = p.case_id)
             ORDER BY p.owner_id"
        ),
        [tx.tenant()?],
    )
}

fn damaged() -> Error {
    Error::integrity(
        "CASE_LIBRARY_INTEGRITY",
        "La lista de casos no coincide con uno de los casos guardados.",
    )
}

/// Reads the case behind a row and checks that the index still speaks about it.
fn item(tx: &Tx, cases: &Cases, row: Found, as_of: At) -> Result<LibraryItem> {
    let work = match &row.work {
        None => None,
        Some(seen) => {
            let work = cases.get(tx, &row.case, Some(seen.revision))?;
            let content = &work.content;
            let holds = Indexed {
                revision: work.revision,
                kind: work.kind,
                owner: content.owner.to_string(),
                disposition: content.decision.disposition,
                sha256: work.sha256.to_string(),
                findings: content.checks.iter().filter(|check| check.open_finding()).count() as i64,
            };
            Some(work).filter(|_| holds == *seen).ok_or_else(damaged).map(Some)?
        }
    };
    let next = row.next.and_then(|(day, what)| Some((day.parse().ok()?, what)));
    let blank = row.title.trim().is_empty();
    let plain = LibraryItem {
        title: if blank { row.case.clone() } else { Str::<0, 300>::clip(&row.title).into_string() },
        case_id: row.case,
        kind: Shelf::Case,
        status: row.folder.as_str(),
        state: State::Folder(row.folder),
        folder: row.folder,
        revision: None,
        work_sha256: None,
        owner: None,
        disposition: None,
        decided_by: None,
        subjects: serde_json::from_str(&row.subjects)?,
        subject_count: row.subject_count,
        required: row.required,
        missing_required: row.missing,
        stale_required: row.stale,
        unreviewed_checks: 0,
        candidate_findings: 0,
        open_tasks: row.tasks,
        assigned_to_me: row.mine,
        has_opportunity_evidence: row.purchases,
        updated_at: At::parse(&row.moved).ok_or_else(damaged)?,
        next,
    };
    let Some(work) = work else { return Ok(plain) };
    let content = &work.content;
    let unreviewed = content.checks.iter().filter(|check| check.review == Review::Unreviewed);
    // An approval ends on its date, even if nobody has written it in the case yet.
    let over = content.decision.expires_on.is_some_and(|day| day <= as_of.date());
    let state = match State::of(&work) {
        State::Decision(value) if value.approval() && over => State::Decision(Disposition::Expired),
        state => state,
    };
    Ok(LibraryItem {
        title: work.title.to_string(),
        kind: work.kind.into(),
        status: State::of(&work).as_str(),
        state,
        revision: Some(work.revision),
        owner: Some(content.owner.to_string()),
        disposition: Some(content.decision.disposition),
        decided_by: work.decision_by.as_ref().map(ToString::to_string),
        unreviewed_checks: unreviewed.count() as i64,
        candidate_findings: row.work.map_or(0, |seen| seen.findings),
        work_sha256: Some(work.sha256.to_string()),
        ..plain
    })
}

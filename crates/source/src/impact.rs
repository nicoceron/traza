//! Which saved work rests on each group of sources.

use std::collections::BTreeSet;

use serde::Serialize;
use serde_json::{Map, Value};
use traza_cases::{
    folder::VISIBLE,
    work::{Evidence, EvidenceKind, Revision},
};
use traza_db::Tx;
use traza_kit::{At, Error, Page, Result, choice, cursor_decode, cursor_encode, digest};

use crate::{
    capability::{self, DECISIONS, PROFILES, Serving, State, geo},
    catalog::{self, Binding},
};

/// Items of each kind that a count goes through.
const COUNTED: usize = 1000;
/// Items that a summary names.
const NAMED: usize = 20;

const DEPARTMENTS: &str = "department-brief/1";
const DANE: &str = "dane-profile-brief/1";
const CITY: &str = "city-brief/1";

/// The brief a case keeps, with its format and its digest. `None` when it belongs to another
/// workspace or it is not what its author sealed.
fn brief<'a>(item: &'a Evidence, tenant: &str) -> Option<(&'a str, &'a str)> {
    let text = |name: &str| item.payload.get(name).and_then(Value::as_str);
    let (schema, sha256) = (text("schema_version")?, text("sha256")?);
    let mut body = item.payload.clone();
    body.remove("sha256");
    (text("tenant_id")? == tenant && digest(&body) == sha256).then_some((schema, sha256))
}

/// Every city layer that a brief used. One that nobody reviewed leaves it without an answer.
fn layers(payload: &Map<String, Value>) -> Vec<String> {
    let mut used = BTreeSet::new();
    for snapshot in payload.get("snapshots").and_then(Value::as_array).into_iter().flatten() {
        let selector = &snapshot["selector"];
        used.extend(selector["layer_id"].as_str().map(geo));
        let related = selector["related_revisions"].as_object();
        used.extend(related.into_iter().flatten().map(|(layer, _)| geo(layer)));
    }
    let known = used.iter().all(|id| catalog::find(id).is_some());
    if known { used.into_iter().collect() } else { Vec::new() }
}

/// Groups that a piece of evidence came from. None when nobody can tell.
fn behind(item: &Evidence, tenant: &str) -> Vec<String> {
    if item.kind != EvidenceKind::Market {
        return catalog::ALL
            .iter()
            .filter(|binding| binding.evidence_kinds.contains(&item.kind))
            .map(|binding| binding.capability_id.clone())
            .collect();
    }
    let Some((schema, sha256)) = brief(item, tenant) else { return Vec::new() };
    let same = item.source_revision.as_str() == sha256;
    match schema {
        DEPARTMENTS if same => vec![DECISIONS.into()],
        DANE if same
            && item.complete
            && item.source_identity.as_str() == format!("dane:{DANE}")
            && item.evidence_id.as_str() == format!("profile-brief-{sha256}") =>
        {
            vec![PROFILES.into()]
        }
        CITY => layers(&item.payload),
        _ => Vec::new(),
    }
}

/// One group behind a case and how it stands now.
#[derive(Debug, Clone, Serialize)]
pub struct Dependence {
    pub capability_id: String,
    pub label: &'static str,
    pub evidence_ids: Vec<String>,
    pub serving_state: State,
    pub since: Option<At>,
    pub customer_message: Option<String>,
    pub decision_revision: Option<i64>,
}

/// How the sources of one exact version of a case stand now. It does not say whether the
/// evidence is old, only whether its sources are open.
#[derive(Debug, Clone, Serialize)]
pub struct Assessment {
    pub schema_version: &'static str,
    pub tenant_id: String,
    pub case_id: String,
    pub revision: i64,
    pub work_sha256: String,
    pub checked_at: At,
    pub capabilities: Vec<Dependence>,
    /// Evidence that does not come from any of the groups.
    pub unassessed_evidence_ids: Vec<String>,
}

pub fn assess(tx: &Tx, work: &Revision) -> Result<Assessment> {
    let groups: Vec<Vec<String>> =
        work.evidence.iter().map(|item| behind(item, &work.tenant_id)).collect();
    let mut capabilities = Vec::new();
    for binding in catalog::ALL.iter() {
        let evidence_ids: Vec<String> = work
            .evidence
            .iter()
            .zip(&groups)
            .filter(|(_, groups)| groups.contains(&binding.capability_id))
            .map(|(item, _)| item.evidence_id.to_string())
            .collect();
        if evidence_ids.is_empty() {
            continue;
        }
        let now = capability::serving(tx, &binding.capability_id)?;
        capabilities.push(Dependence {
            capability_id: now.capability_id,
            label: binding.label,
            evidence_ids,
            serving_state: now.state,
            since: now.since,
            customer_message: now.customer_message,
            decision_revision: now.decision_revision,
        });
    }
    let unassessed = work.evidence.iter().zip(&groups).filter(|(_, groups)| groups.is_empty());
    Ok(Assessment {
        schema_version: "workflow-source-impact/1",
        tenant_id: work.tenant_id.to_string(),
        case_id: work.case_id.to_string(),
        revision: work.revision,
        work_sha256: work.sha256.to_string(),
        checked_at: tx.now(),
        capabilities,
        unassessed_evidence_ids: unassessed.map(|(item, _)| item.evidence_id.to_string()).collect(),
    })
}

/// Evidence of a case that cannot be used now because one of its sources is closed.
pub fn blocked(tx: &Tx, work: &Revision) -> Result<BTreeSet<String>> {
    let closed = assess(tx, work)?.capabilities.into_iter();
    Ok(closed
        .filter(|group| group.serving_state != State::Active)
        .flat_map(|group| group.evidence_ids)
        .collect())
}

choice! {
    pub enum Work {
        Case = "case" => "Caso",
        Report = "report" => "Informe",
        Watch = "watch" => "Seguimiento",
    }
}

/// Something the workspace saved with data of a group.
#[derive(Debug, Clone, Serialize)]
pub struct Affected {
    pub kind: Work,
    pub item_id: String,
    pub case_id: String,
    pub case_revision: Option<i64>,
    pub capability_id: String,
    pub serving_state: State,
    pub report_status: Option<String>,
    pub since: Option<At>,
    /// Title of its case.
    #[serde(skip)]
    pub title: String,
}

/// A condition over one piece of evidence, `e.value`, and the value it is compared with.
fn condition(binding: &Binding) -> Option<(&'static str, String)> {
    const FORMAT: &str = "json_extract(e.value, '$.kind') = 'market'
        AND json_extract(e.value, '$.payload.schema_version') = ?3";
    let id = binding.capability_id.as_str();
    Some(match (id, catalog::layer_of(id)) {
        (DECISIONS, _) => (FORMAT, DEPARTMENTS.into()),
        (PROFILES, _) => (FORMAT, DANE.into()),
        (_, Some(layer)) => (
            "json_extract(e.value, '$.kind') = 'market' AND EXISTS (
                SELECT 1 FROM json_each(e.value, '$.payload.snapshots') s
                WHERE json_extract(s.value, '$.selector.layer_id') = ?3 OR EXISTS (
                    SELECT 1 FROM json_each(s.value, '$.selector.related_revisions') r
                    WHERE r.key = ?3))",
            layer.into(),
        ),
        _ => ("json_extract(e.value, '$.kind') = ?3", binding.evidence_kinds.first()?.to_string()),
    })
}

struct Row {
    item: String,
    case: String,
    revision: Option<i64>,
    status: Option<String>,
    title: String,
    evidence: Option<String>,
}

/// Where each kind of work is saved: its columns, its tables and the name of its identifier.
fn place(kind: Work) -> (&'static str, &'static str, &'static str) {
    match kind {
        Work::Case => (
            "w.case_id, w.case_id, w.revision, NULL, c.title,
                json_extract(w.payload_json, '$.evidence')",
            "work_revision w",
            "w.case_id",
        ),
        Work::Report => (
            "r.report_id, r.case_id, r.revision, q.status, c.title,
                json_extract(w.payload_json, '$.evidence')",
            "work_report r
                JOIN work_revision w ON w.tenant_id = r.tenant_id AND w.case_id = r.case_id
                    AND w.revision = r.revision
                LEFT JOIN reports_report_request q
                    ON q.report_id = r.report_id AND q.tenant_id = r.tenant_id",
            "r.report_id",
        ),
        Work::Watch => (
            "w.watch_id, json_extract(w.payload_json, '$.case_id'), NULL, NULL, c.title, NULL",
            "repeat_watch w",
            "w.watch_id",
        ),
    }
}

/// Which rows of a kind rest on a group, and the value that names it there. `None` when nothing
/// of that kind ever does.
fn resting_on(binding: &Binding, kind: Work) -> Option<(String, String)> {
    if kind == Work::Watch {
        let always = "w.enabled = 1 AND ?3 IS NOT NULL";
        return binding.watches_depend.then(|| (always.into(), String::new()));
    }
    let (condition, value) = condition(binding)?;
    // A report keeps the version it was made from. A case is what its last version says.
    let newest = "w.revision = (SELECT MAX(x.revision) FROM work_revision x
        WHERE x.tenant_id = w.tenant_id AND x.case_id = w.case_id) AND ";
    let newest = if kind == Work::Case { newest } else { "" };
    let rests = format!(
        "{newest}EXISTS (SELECT 1 FROM json_each(w.payload_json, '$.evidence') e
            WHERE {condition})"
    );
    Some((rests, value))
}

/// Work of one kind that rests on a group, after an identifier, and where to go on from.
fn scan(
    tx: &Tx,
    binding: &Binding,
    kind: Work,
    after: &str,
    limit: usize,
    serving: &Serving,
) -> Result<(Vec<Affected>, Option<String>)> {
    let Some((rests, value)) = resting_on(binding, kind) else { return Ok(Default::default()) };
    let (columns, tables, id) = place(kind);
    let case =
        if kind == Work::Watch { "json_extract(w.payload_json, '$.case_id')" } else { "w.case_id" };
    let mut rows = tx.all(
        &format!(
            "SELECT {columns} FROM {tables}
                JOIN cases_case c ON c.tenant_id = w.tenant_id AND c.case_id = {case}
             WHERE w.tenant_id = ?1 AND {id} > ?2 AND {rests} AND {VISIBLE}
             ORDER BY {id} LIMIT ?4"
        ),
        (tx.tenant()?, after, value, limit as i64 + 1),
        |row| {
            Ok(Row {
                item: row.get(0)?,
                case: row.get(1)?,
                revision: row.get(2)?,
                status: row.get(3)?,
                title: row.get(4)?,
                evidence: row.get(5)?,
            })
        },
    )?;
    let more = rows.len() > limit;
    rows.truncate(limit);
    let last = rows.last().filter(|_| more).map(|row| row.item.clone());
    let mut items = Vec::new();
    for row in rows {
        if let Some(evidence) = &row.evidence {
            let evidence: Vec<Evidence> = serde_json::from_str(evidence)?;
            let tenant = tx.tenant()?;
            if !evidence.iter().any(|item| behind(item, tenant).contains(&binding.capability_id)) {
                continue;
            }
        }
        items.push(Affected {
            kind,
            item_id: row.item,
            case_id: row.case,
            case_revision: row.revision,
            capability_id: binding.capability_id.clone(),
            serving_state: serving.state,
            report_status: row.status,
            since: serving.since,
            title: row.title,
        });
    }
    Ok((items, last))
}

/// Work of the person's own workspace that rests on a source that is closed now.
pub fn affected(
    tx: &Tx,
    id: &str,
    kind: Work,
    cursor: Option<&str>,
    limit: usize,
) -> Result<Page<Affected>> {
    if known(tx, id)?.1.state == State::Active {
        return Ok(Page { items: Vec::new(), next_cursor: None });
    }
    resting(tx, id, kind, cursor, limit)
}

/// The same work whether the source is closed or not, to know what closing it would touch.
pub fn resting(
    tx: &Tx,
    id: &str,
    kind: Work,
    cursor: Option<&str>,
    limit: usize,
) -> Result<Page<Affected>> {
    let (binding, serving) = known(tx, id)?;
    let revision = serving.decision_revision.map_or_else(|| "None".into(), |n| n.to_string());
    let scope = format!("affected:{}:{id}:{kind}:{revision}", tx.tenant()?);
    let after = cursor_decode(cursor, &scope)?.unwrap_or_default();
    let after = after.first().map(String::as_str).unwrap_or_default();
    let (items, last) = scan(tx, binding, kind, after, limit, &serving)?;
    Ok(Page { items, next_cursor: last.map(|last| cursor_encode(&scope, &[last])) })
}

/// A group and its state, for whoever may read cases.
fn known(tx: &Tx, id: &str) -> Result<(&'static Binding, Serving)> {
    tx.require("case:read")?;
    let binding = catalog::find(id).ok_or_else(capability::unknown)?;
    Ok((binding, capability::serving(tx, id)?))
}

/// How much of the workspace rests on a group. Only whoever may read cases sees it.
#[derive(Debug, Clone, Default)]
pub struct Reach {
    pub cases: usize,
    pub reports: usize,
    pub watches: usize,
    /// Whether there may be more than what was counted.
    pub capped: bool,
    pub sample: Vec<Affected>,
}

impl Reach {
    pub fn total(&self) -> usize {
        self.cases + self.reports + self.watches
    }
}

pub fn reach(tx: &Tx, id: &str) -> Result<Option<Reach>> {
    if !tx.can("case:read") {
        return Ok(None);
    }
    let binding = catalog::find(id).ok_or_else(capability::unknown)?;
    let serving = capability::serving(tx, id)?;
    let mut reach = Reach::default();
    for kind in Work::ALL {
        let (items, last) = scan(tx, binding, *kind, "", COUNTED, &serving)?;
        *match kind {
            Work::Case => &mut reach.cases,
            Work::Report => &mut reach.reports,
            Work::Watch => &mut reach.watches,
        } = items.len();
        reach.capped |= last.is_some();
        let room = NAMED - reach.sample.len();
        reach.sample.extend(items.into_iter().take(room));
    }
    Ok(Some(reach))
}

/// The version of a case that somebody asked about. It has to say which one.
pub fn exact(revision: i64) -> Result<i64> {
    if revision >= 1 {
        return Ok(revision);
    }
    Err(Error::invalid("IMPACT_REVISION_INVALID", "Falta decir qué versión del caso revisar."))
}

//! Whether two saved records are the same company.
//!
//! A mapping says what a person concluded about the company of a counterparty case and a record
//! kept in another case. It never joins them. Each step is a sealed version tied to the exact
//! evidence people looked at, so it stops counting when that evidence changes.

mod decide;

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Tx, named_params};
use traza_kit::{
    At, Digest, Error, Identifier, Page, Result, Str, canon, choice, digest, unchecked,
};

use crate::{
    Cases,
    folder::{self, VISIBLE},
    work::{Evidence, EvidenceKind, Kind, Revision},
};

pub type Reason = Str<3, 2000>;

/// One exact piece of evidence in one exact version of a case.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Pointer {
    pub case_id: Identifier,
    pub work_revision: i64,
    pub work_sha256: Digest,
    pub evidence_id: Identifier,
    pub evidence_sha256: Digest,
}

impl Pointer {
    pub fn to(work: &Revision, item: &Evidence) -> Self {
        Self {
            case_id: work.case_id.clone(),
            work_revision: work.revision,
            work_sha256: work.sha256.clone(),
            evidence_id: item.evidence_id.clone(),
            evidence_sha256: item.sha256.clone(),
        }
    }
}

/// A record as it was when someone compared it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Observation {
    pub pointer: Pointer,
    pub evidence: Evidence,
}

choice! {
    pub enum Status {
        Unresolved = "unresolved" => "Sin decidir",
        Accepted = "accepted" => "Es la misma empresa",
        Rejected = "rejected" => "Es otra empresa",
        Disputed = "disputed" => "No está claro",
    }
}

choice! {
    /// What a reviewer may conclude.
    pub enum Verdict {
        Accepted = "accepted" => "Es la misma empresa",
        Rejected = "rejected" => "Es otra empresa",
        Disputed = "disputed" => "No está claro",
    }
}

impl From<Verdict> for Status {
    fn from(verdict: Verdict) -> Self {
        match verdict {
            Verdict::Accepted => Self::Accepted,
            Verdict::Rejected => Self::Rejected,
            Verdict::Disputed => Self::Disputed,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreateMapping {
    pub subject: Pointer,
    pub source: Pointer,
    pub purpose: Reason,
    pub rationale: Reason,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReplaceObservations {
    pub subject: Pointer,
    pub source: Pointer,
    pub purpose: Reason,
    pub rationale: Reason,
    pub expected_revision: i64,
    pub expected_sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReviewMapping {
    pub expected_revision: i64,
    pub expected_sha256: Digest,
    pub decision: Verdict,
    pub rationale: Reason,
}
unchecked!(CreateMapping, ReplaceObservations, ReviewMapping);

/// One sealed version of what people concluded.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Mapping {
    pub schema_version: String,
    pub mapping_id: Identifier,
    pub tenant_id: Identifier,
    pub revision: i64,
    pub subject: Observation,
    pub source: Observation,
    pub purpose: Reason,
    pub status: Status,
    pub rationale: Reason,
    pub classification: String,
    /// Always false. Traza never joins two companies nor verifies them officially.
    pub canonical_merge: bool,
    pub official_verification: bool,
    pub updated_by: Identifier,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

/// A mapping and whether its evidence is still what the two cases hold.
#[derive(Debug, Clone, Serialize)]
pub struct MappingView {
    pub record: Mapping,
    pub subject_current: bool,
    pub source_current: bool,
    /// The status, or `stale` when either record changed after it.
    pub effective_state: &'static str,
}

impl MappingView {
    /// The names of both records.
    pub fn title(&self) -> String {
        let (subject, source) = (&self.record.subject.evidence, &self.record.source.evidence);
        format!("{} y {}", subject.title(), source.title())
    }

    pub fn current(&self) -> bool {
        self.subject_current && self.source_current
    }
}

fn missing() -> Error {
    Error::missing("IDENTITY_MAPPING_NOT_FOUND", "Esa comparación no existe o no tienes acceso.")
}

fn damaged() -> Error {
    Error::integrity(
        "IDENTITY_MAPPING_INTEGRITY_INVALID",
        "El historial guardado de esta comparación no es válido.",
    )
}

/// Both cases can be opened by whoever asks, so a restricted one never shows through a mapping.
fn both_visible() -> String {
    let side = |column: &str| {
        format!(
            "EXISTS (SELECT 1 FROM cases_case c WHERE c.tenant_id = m.tenant_id
                AND c.case_id = m.{column} AND {VISIBLE})"
        )
    };
    format!("{} AND {}", side("subject_case_id"), side("source_case_id"))
}

const NEWEST: &str = "m.revision = (SELECT max(n.revision) FROM identity_mapping_revision n
    WHERE n.tenant_id = m.tenant_id AND n.mapping_id = m.mapping_id)";

impl Cases {
    /// The newest version of a mapping, or one exact earlier version.
    pub fn mapping(&self, tx: &Tx, id: &str, revision: Option<i64>) -> Result<Mapping> {
        tx.require("case:read")?;
        let sql = format!(
            "SELECT m.sha256, m.payload_json, json_array(m.subject_case_id, m.subject_identity,
                m.source_case_id, m.source_identity, m.status, m.actor_id, m.revision),
                (SELECT p.sha256 FROM identity_mapping_revision p WHERE p.tenant_id = m.tenant_id
                    AND p.mapping_id = m.mapping_id AND p.revision = m.revision - 1)
             FROM identity_mapping_revision m WHERE m.tenant_id = ?1 AND m.mapping_id = ?2
                AND (?3 IS NULL OR m.revision = ?3) AND {} ORDER BY m.revision DESC LIMIT 1",
            both_visible()
        );
        let row = tx.one(&sql, (tx.tenant()?, id, revision), |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, Option<String>>(3)?,
            ))
        })?;
        let (sha, payload, bound, previous) = row.ok_or_else(missing)?;
        canon::verify_sealed(&payload, "sha256", &sha).map_err(|_| damaged())?;
        let record: Mapping = serde_json::from_str(&payload).map_err(|error| {
            tracing::error!(%error, "stored mapping unreadable");
            damaged()
        })?;
        let expected = traza_kit::canonical(&json!([
            record.subject.pointer.case_id,
            record.subject.evidence.source_identity,
            record.source.pointer.case_id,
            record.source.evidence.source_identity,
            record.status,
            record.updated_by,
            record.revision,
        ]));
        let intact = *record.mapping_id == *id
            && record.previous_sha256.as_deref() == previous.as_deref()
            && expected == bound;
        if intact { Ok(record) } else { Err(damaged()) }
    }

    pub fn mapping_view(&self, tx: &Tx, id: &str, revision: Option<i64>) -> Result<MappingView> {
        let record = self.mapping(tx, id, revision)?;
        let subject_current = self.still_there(tx, &record.subject)?;
        let source_current = self.still_there(tx, &record.source)?;
        let current = subject_current && source_current;
        let effective_state = if current { record.status.as_str() } else { "stale" };
        Ok(MappingView { record, subject_current, source_current, effective_state })
    }

    /// Whether the case still holds this exact record.
    fn still_there(&self, tx: &Tx, seen: &Observation) -> Result<bool> {
        let work = self.get(tx, &seen.pointer.case_id, None)?;
        Ok(work.evidence(&seen.pointer.evidence_id) == Some(&seen.evidence))
    }

    fn views(&self, tx: &Tx, mut ids: Vec<String>, limit: usize) -> Result<Page<MappingView>> {
        let more = ids.len() > limit;
        ids.truncate(limit);
        let next_cursor = if more { ids.last().cloned() } else { None };
        let items = ids.iter().map(|id| self.mapping_view(tx, id, None)).collect::<Result<_>>()?;
        Ok(Page { items, next_cursor })
    }

    /// Mappings of the company of a case, in a stable order.
    pub fn mappings(
        &self,
        tx: &Tx,
        case: &str,
        after: &str,
        limit: usize,
    ) -> Result<Page<MappingView>> {
        tx.require("case:read")?;
        folder::visible(tx, case)?;
        size(limit)?;
        let sql = format!(
            "SELECT m.mapping_id FROM identity_mapping_revision m WHERE m.tenant_id = ?
                AND m.subject_case_id = ? AND m.mapping_id > ? AND {NEWEST} AND {}
             ORDER BY m.mapping_id LIMIT ?",
            both_visible()
        );
        let ids = tx.values(&sql, (tx.tenant()?, case, after, limit as i64 + 1))?;
        self.views(tx, ids, limit)
    }

    /// Mappings where a case takes part on either side, newest first.
    pub fn mappings_of(&self, tx: &Tx, case: &str) -> Result<Vec<MappingView>> {
        tx.require("case:read")?;
        let sql = format!(
            "SELECT m.mapping_id FROM identity_mapping_revision m WHERE m.tenant_id = ?1
                AND (m.subject_case_id = ?2 OR m.source_case_id = ?2) AND {NEWEST} AND {}
             ORDER BY m.rowid DESC LIMIT 50",
            both_visible()
        );
        let ids: Vec<String> = tx.values(&sql, (tx.tenant()?, case))?;
        ids.iter().map(|id| self.mapping_view(tx, id, None)).collect()
    }

    /// Every mapping of the workspace, those nobody has decided first.
    pub fn every_mapping(
        &self,
        tx: &Tx,
        status: Option<Status>,
        cursor: Option<&str>,
        limit: usize,
    ) -> Result<Page<MappingView>> {
        tx.require("case:read")?;
        size(limit)?;
        let scope = format!("identity:{}:{}", tx.tenant()?, status.map_or("", Status::as_str));
        let anchor = traza_kit::cursor_decode(cursor, &scope)?.unwrap_or_default();
        let number = |at: usize| anchor.get(at).and_then(|value| value.parse::<i64>().ok());
        let sql = format!(
            "SELECT m.mapping_id, m.status <> 'unresolved', m.rowid
             FROM identity_mapping_revision m
             WHERE m.tenant_id = :tenant AND (:status IS NULL OR m.status = :status)
                AND (:row IS NULL OR (m.status <> 'unresolved', -m.rowid) > (:decided, -:row))
                AND {NEWEST} AND {}
             ORDER BY 2, m.rowid DESC LIMIT :limit",
            both_visible()
        );
        let rows = tx.all(
            &sql,
            named_params! {
                ":tenant": tx.tenant()?, ":status": status, ":decided": number(0),
                ":row": number(1), ":limit": limit as i64 + 1,
            },
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?, row.get::<_, i64>(2)?)),
        )?;
        let page =
            Page::from_rows(rows, limit, &scope, |row| vec![row.1.to_string(), row.2.to_string()]);
        let views = page.items.iter().map(|row| self.mapping_view(tx, &row.0, None));
        Ok(Page { items: views.collect::<Result<_>>()?, next_cursor: page.next_cursor })
    }

    /// Every version of a mapping, newest first.
    pub fn mapping_history(
        &self,
        tx: &Tx,
        id: &str,
        before: Option<i64>,
        limit: usize,
    ) -> Result<Page<Mapping>> {
        self.mapping(tx, id, None)?;
        size(limit)?;
        let mut revisions: Vec<i64> = tx.values(
            "SELECT revision FROM identity_mapping_revision WHERE tenant_id = ?1
                AND mapping_id = ?2 AND (?3 IS NULL OR revision < ?3)
             ORDER BY revision DESC LIMIT ?4",
            (tx.tenant()?, id, before, limit as i64 + 1),
        )?;
        let more = revisions.len() > limit;
        revisions.truncate(limit);
        let next_cursor = revisions.last().filter(|_| more).map(ToString::to_string);
        let items = revisions.into_iter().map(|revision| self.mapping(tx, id, Some(revision)));
        Ok(Page { items: items.collect::<Result<_>>()?, next_cursor })
    }

    /// Other companies the same record was accepted for, or is disputed with.
    pub fn mapping_conflicts(
        &self,
        tx: &Tx,
        id: &str,
        after: &str,
        limit: usize,
    ) -> Result<Page<MappingView>> {
        let record = self.mapping(tx, id, None)?;
        size(limit)?;
        let sql = format!(
            "SELECT m.mapping_id FROM identity_mapping_revision m WHERE m.tenant_id = ?
                AND m.source_identity = ? AND m.subject_identity <> ? AND m.mapping_id > ?
                AND m.status IN ('accepted', 'disputed') AND {NEWEST} AND {}
             ORDER BY m.mapping_id LIMIT ?",
            both_visible()
        );
        let same = record.source.evidence.source_identity.as_str();
        let company = record.subject.evidence.source_identity.as_str();
        let ids = tx.values(&sql, (tx.tenant()?, same, company, after, limit as i64 + 1))?;
        self.views(tx, ids, limit)
    }

    /// The version a command with this key already produced, for whoever sent it.
    pub fn mapping_operation(&self, tx: &Tx, key: &str, request: &str) -> Result<Mapping> {
        tx.require("case:read")?;
        self.answered(tx, key, request)?.ok_or_else(|| {
            Error::missing("IDENTITY_OPERATION_NOT_FOUND", "Ese cambio todavía no se ha guardado.")
        })
    }

    fn answered(&self, tx: &Tx, key: &str, request: &str) -> Result<Option<Mapping>> {
        let row = tx.one(
            "SELECT principal_id, request_sha256, mapping_id, revision
             FROM identity_mapping_operation WHERE tenant_id = ? AND key_hash = ?",
            (tx.tenant()?, digest(&key)),
            |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, i64>(3)?,
                ))
            },
        )?;
        let Some((person, stored, id, revision)) = row else { return Ok(None) };
        if person != tx.principal_id()? || stored != request {
            return Err(Error::conflict(
                "IDENTITY_OPERATION_MISMATCH",
                "Esa clave ya se usó para otro cambio.",
            ));
        }
        self.mapping(tx, &id, Some(revision)).map(Some)
    }
}

/// The same two records always share one mapping in the same case.
pub fn mapping_id(tenant: &str, case: &str, company: &str, other: &str) -> String {
    format!("im-{}", digest(&(tenant, case, company, other)))
}

/// The company of a counterparty case, which is the side every comparison starts from.
pub fn company(work: &Revision) -> Option<&Evidence> {
    let records = work.evidence.iter().filter(|item| item.kind == EvidenceKind::Directory);
    let alone = work.kind == Kind::Relationship && records.count() == 1;
    work.subject().filter(|_| alone)
}

fn size(limit: usize) -> Result<()> {
    if (1..=20).contains(&limit) {
        return Ok(());
    }
    Err(Error::invalid("IDENTITY_PAGE_INVALID", "Pide entre 1 y 20 comparaciones."))
}

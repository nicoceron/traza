//! Saves and reads the versions of a case.

use chrono::NaiveDate;
use serde::Serialize;
use serde_json::{Value, json};
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{Error, Identifier, List, Page, Result, Text, canon, cursor_decode, digest};

use crate::{
    Cases, Draft,
    assessment::RecordAssessment,
    drafts, escalation,
    folder::{self, VISIBLE},
    named, opportunity,
    policy::{self, ApplyPolicy, Requirement, SubjectType},
    queue,
    relationship::{self, Relationship},
    work::{
        AtRevision, Candidate, Content, CreateWork, Decision, Disposition, Evidence, EvidenceKind,
        HistoryItem, Kind, Outcome, Qualification, QuoteComparison, Review, ReviewCheck, Revision,
        Shortlist, ShortlistStatus, Summary, UpdateWork, approval_gaps, compare_quotes,
        is_candidate, owner_changes,
    },
};

/// Largest stored version, evidence included.
const MAX_BYTES: usize = 1_048_576;

/// What is missing before a decision can be approved.
#[derive(Debug, Clone, Serialize)]
pub struct Readiness {
    pub revision: i64,
    pub approval_gaps: Vec<String>,
    pub private_lists: Vec<Value>,
    pub quotes: Option<QuoteComparison>,
}

fn damaged() -> Error {
    Error::integrity("WORK_INTEGRITY_INVALID", "El historial guardado de este caso no es válido.")
}

/// Filters of the case list.
#[derive(Debug, Clone, Default)]
pub struct WorkFilter {
    pub query: String,
    pub kind: Option<Kind>,
    pub case: Option<String>,
    pub candidate: Option<String>,
}

impl Cases {
    /// The newest version of a case, or one exact earlier version.
    pub fn get(&self, tx: &Tx, case: &str, revision: Option<i64>) -> Result<Revision> {
        tx.require("case:read")?;
        self.load(tx, case, revision)
    }

    pub(crate) fn load(&self, tx: &Tx, case: &str, revision: Option<i64>) -> Result<Revision> {
        folder::visible(tx, case)?;
        let row = tx.one(
            "SELECT w.sha256, w.payload_json, (SELECT p.sha256 FROM work_revision p
                WHERE p.tenant_id = w.tenant_id AND p.case_id = w.case_id
                  AND p.revision = w.revision - 1)
             FROM work_revision w WHERE w.tenant_id = ?1 AND w.case_id = ?2
               AND (?3 IS NULL OR w.revision = ?3) ORDER BY w.revision DESC LIMIT 1",
            (tx.tenant()?, case, revision),
            |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, Option<String>>(2)?,
                ))
            },
        )?;
        let (sha, payload, previous) = row.ok_or_else(|| {
            Error::missing("WORK_NOT_FOUND", "Este caso todavía no tiene un trabajo guardado.")
        })?;
        read(&sha, &payload, previous.as_deref())
    }

    /// The version a command with this key already produced.
    pub fn operation(&self, tx: &Tx, key: &Key, request: &str) -> Result<Option<Revision>> {
        let row = tx.one(
            "SELECT principal_id, request_hash, case_id, revision FROM work_operation
             WHERE tenant_id = ? AND key_hash = ?",
            (tx.tenant()?, digest(&key.as_str())),
            |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, i64>(3)?,
                ))
            },
        )?;
        let Some((person, stored, case, revision)) = row else { return Ok(None) };
        let work = self.load(tx, &case, Some(revision))?;
        if person == tx.principal_id()? && stored == request {
            return Ok(Some(work));
        }
        Err(Error::conflict("WORK_OPERATION_CONFLICT", "Esa clave ya se usó para otro cambio."))
    }

    /// Saves the next version of a case. All its rules are checked here.
    pub fn append(
        &self,
        tx: &Tx,
        prior: &Revision,
        draft: Draft,
        key: &Key,
        request: &str,
    ) -> Result<Revision> {
        self.commit(tx, &prior.case_id, Some(prior), draft, key, request)
    }

    pub(crate) fn commit(
        &self,
        tx: &Tx,
        case: &str,
        prior: Option<&Revision>,
        mut draft: Draft,
        key: &Key,
        request: &str,
    ) -> Result<Revision> {
        let permission = if draft.expiry { "internal:decision_expiry" } else { "case:write" };
        tx.require(permission)?;
        folder::visible(tx, case)?;
        if !draft.relationships {
            guard_relationships(prior, &draft.content)?;
        }
        if relationship::basis_changed(prior, &draft.content, &draft.evidence) {
            draft.content.decision = Decision::default();
            draft.reopened.get_or_insert_with(|| "RELATIONSHIP_BASIS_CHANGED".into());
        }
        if !draft.escalations {
            escalation::guard_tasks(prior, &draft.content)?;
        }
        if escalation::reopen(prior, &mut draft)? {
            draft.reopened.get_or_insert_with(|| "ESCALATION_MATERIAL_CHANGED".into());
        }
        self.validate(tx, prior, &draft)?;

        let person = tx.principal_id()?;
        let decided = draft.content.decision.disposition != Disposition::Pending;
        let kept =
            prior.filter(|prior| decided && prior.content.decision == draft.content.decision);
        let decision_by = kept
            .and_then(|prior| prior.decision_by.as_ref().map(ToString::to_string))
            .or_else(|| decided.then(|| person.to_owned()));
        let decision_at =
            kept.and_then(|prior| prior.decision_at).or_else(|| decided.then(|| tx.now()));
        let (payload, sha) = sealed(
            &json!({
                "case_id": case,
                "tenant_id": tx.tenant()?,
                "kind": draft.kind,
                "revision": prior.map_or(1, |prior| prior.revision + 1),
                "title": draft.title,
                "content": draft.content,
                "evidence": draft.evidence,
                "updated_by": person,
                "updated_at": tx.now(),
                "decision_by": decision_by,
                "decision_at": decision_at,
                "previous_sha256": prior.map(|prior| &prior.sha256),
                "reopened_reason": draft.reopened,
            }),
            "sha256",
        )?;
        if payload.len() > MAX_BYTES {
            return Err(Error::invalid(
                "WORK_TOO_LARGE",
                "El caso supera el tamaño que Traza guarda. Quita evidencia o divide el caso.",
            ));
        }
        let work: Revision = serde_json::from_str(&payload)?;
        tx.run(
            "INSERT INTO work_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tx.tenant()?,
                case,
                work.revision,
                work.kind,
                work.content.owner.as_str(),
                tx.now(),
                person,
                &sha,
                payload,
            ),
        )?;
        queue::project(tx, &work)?;
        named::project(tx, &work)?;
        tx.run(
            "INSERT INTO work_operation VALUES (?, ?, ?, ?, ?, ?)",
            (tx.tenant()?, digest(&key.as_str()), person, request, case, work.revision),
        )?;
        folder::retitle(tx, case, &work.title)?;
        let moved = owner_changes(prior.map(|prior| &prior.content), &work.content);
        let mut event = Event::new("case.workflow.revised", permission, "case", case)
            .reason("private_workflow")
            .meta("revision", work.revision)
            .meta("sha256", &work.sha256)
            .meta("previous_sha256", &work.previous_sha256)
            .meta("reopened", &work.reopened_reason);
        if !moved.is_empty() {
            event = event.meta("owner_changes", moved);
        }
        tx.audit(event)?;
        drafts::settle(tx, key)?;
        for hook in &self.hooks {
            hook.written(tx, &work)?;
        }
        Ok(work)
    }

    /// Starts the work of a case. `found` are the observations the person picked.
    pub fn create(
        &self,
        tx: &Tx,
        body: &CreateWork,
        found: Vec<Evidence>,
        key: &Key,
    ) -> Result<Revision> {
        self.create_for(tx, body, found, key, &crate::request_hash("create", body))
    }

    /// The same for a command that asks for more than the case itself. `request` is the
    /// [`crate::request_hash`] of the whole command, so its key never answers for another one.
    pub fn create_for(
        &self,
        tx: &Tx,
        body: &CreateWork,
        found: Vec<Evidence>,
        key: &Key,
        request: &str,
    ) -> Result<Revision> {
        tx.require("case:create")?;
        tx.require("case:write")?;
        if let Some(done) = self.operation(tx, key, request)? {
            return Ok(done);
        }
        let mut content = body.content.clone();
        own_commands(&content, None)?;
        let untouched = content.decision.disposition == Disposition::Pending
            && content.checks.iter().all(|check| check.review == Review::Unreviewed);
        if !untouched {
            return Err(Error::invalid(
                "WORK_INITIAL_REVIEW_INVALID",
                "Un caso nuevo empieza sin decisiones ni revisiones.",
            ));
        }
        let mut evidence = found;
        let case = match &body.opportunity_case_id {
            Some(case) => {
                if self.load(tx, case, None).is_ok() {
                    return Err(Error::conflict(
                        "WORK_ALREADY_EXISTS",
                        "Este caso ya tiene un trabajo en curso.",
                    ));
                }
                evidence = vec![opportunity::evidence(tx, case)?];
                content.qualification = Some(Qualification::default());
                case.to_string()
            }
            None => {
                let folder = folder::CreateCase {
                    title: traza_kit::Str::clip(&*body.title),
                    description: Some(traza_kit::Str::clip(&*content.scope.question)),
                    purpose_code: "private_workflow".into(),
                    classification: folder::Classification::Sensitive,
                };
                let case = folder::create(tx, &folder, key, Some("workflow/1"))?.summary.case_id;
                for item in &evidence {
                    folder::add_subject(
                        tx,
                        &case,
                        &item.evidence_id,
                        &item.title(),
                        "Observación elegida de una fuente. No une identidades legales.",
                    )?;
                }
                case.to_string()
            }
        };
        if body.kind == Kind::Shortlist {
            let candidates = evidence
                .iter()
                .filter(|item| item.kind == EvidenceKind::Directory)
                .map(|item| Candidate::new(item.evidence_id.clone()))
                .collect();
            content.shortlist = Some(Shortlist {
                status: ShortlistStatus::Draft,
                candidates: List::new(candidates).map_err(crate::full("proveedores"))?,
                selected_id: None,
                rationale: traza_kit::Note::default(),
            });
        }
        let draft = Draft::new(body.kind, Text::clip(&*body.title), content, evidence);
        self.commit(tx, &case, None, draft, key, request)
    }

    /// Saves an edit of the whole content.
    pub fn update(&self, tx: &Tx, case: &str, body: &UpdateWork, key: &Key) -> Result<Revision> {
        self.update_as(tx, case, body, key)
    }

    /// Loads the newest version, lets `change` edit its content and saves the result. Forms use
    /// it so that each one touches only its own part of the case.
    pub fn edit(
        &self,
        tx: &Tx,
        case: &str,
        expected: i64,
        key: &Key,
        change: impl FnOnce(&Revision, &mut Content) -> Result<()>,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        // A repeated submission carries the version it was shown, so it finds its own answer.
        if let Some(done) = self.repeated(tx, key, case, expected)? {
            return Ok(done);
        }
        let prior = self.get(tx, case, None)?;
        crate::same_version(prior.revision, expected)?;
        let mut content = prior.content.clone();
        change(&prior, &mut content)?;
        self.update_as(tx, case, &UpdateWork { expected_revision: expected, content }, key)
    }

    /// The version this person already saved with this key on top of `expected`.
    pub fn repeated(
        &self,
        tx: &Tx,
        key: &Key,
        case: &str,
        expected: i64,
    ) -> Result<Option<Revision>> {
        let revision: Option<i64> = tx.value(
            "SELECT revision FROM work_operation WHERE tenant_id = ? AND key_hash = ?
               AND principal_id = ? AND case_id = ? AND revision = ?",
            (tx.tenant()?, digest(&key.as_str()), tx.principal_id()?, case, expected + 1),
        )?;
        revision.map(|revision| self.load(tx, case, Some(revision))).transpose()
    }

    pub(crate) fn update_as(
        &self,
        tx: &Tx,
        case: &str,
        body: &UpdateWork,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = crate::request_hash(&format!("update:{case}"), body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let prior = self.get(tx, case, None)?;
        crate::same_version(prior.revision, body.expected_revision)?;
        let mut draft = Draft::from(&prior);
        draft.content = body.content.clone();
        escalation::guard_edit(&prior, &draft.content)?;
        own_commands(&draft.content, Some(&prior.content))?;
        let rescoped = draft.content.scope != prior.content.scope;
        let recheck = rescoped || draft.content.checks != prior.content.checks;
        if recheck && prior.content.decision.disposition != Disposition::Pending {
            draft.content.decision = Decision::default();
            draft.reopened = Some("REVIEW_SCOPE_OR_CHECKS_CHANGED".into());
        }
        if rescoped {
            for check in draft.content.checks.as_mut_slice() {
                check.review = Review::Unreviewed;
            }
            if let Some(deal) = &mut draft.content.qualification
                && deal.status.cited()
            {
                deal.unsettle("Cambió el alcance; requiere nueva evaluación con evidencia citada.");
                draft.reopened = Some("COMMERCIAL_SCOPE_CHANGED".into());
            }
        }
        self.append(tx, &prior, draft, key, &request)
    }

    /// Records a person's judgement backed by exact quotes.
    pub fn assess_commercial(
        &self,
        tx: &Tx,
        case: &str,
        body: &RecordAssessment,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = crate::request_hash(&format!("commercial-assessment:{case}"), body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let prior = self.get(tx, case, None)?;
        crate::same_version(prior.revision, body.expected_revision)?;
        let item = self.assess(tx, &prior, body)?;
        let mut draft = Draft::from(&prior);
        let list = &mut draft.content.commercial_assessments;
        list.retain(|old| old.assessment_id != body.assessment_id);
        list.try_push(item).map_err(|_| {
            Error::invalid(
                "COMMERCIAL_ASSESSMENT_LIMIT",
                "Un caso guarda hasta veinte evaluaciones con cita.",
            )
        })?;
        draft.content.decision = Decision::default();
        if let Some(deal) = &mut draft.content.qualification {
            deal.unsettle("Cambió la evaluación citada; requiere revisar la calificación.");
        }
        draft.reopened = Some("COMMERCIAL_ASSESSMENT_CHANGED".into());
        self.append(tx, &prior, draft, key, &request)
    }

    /// Ties a counterparty case to an exact published policy and restarts its review.
    pub fn apply_policy(
        &self,
        tx: &Tx,
        case: &str,
        body: &ApplyPolicy,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = crate::request_hash(&format!("policy:{case}"), body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let prior = self.get(tx, case, None)?;
        crate::same_version(prior.revision, body.expected_revision)?;
        let policy =
            self.published(tx, &body.policy_id, body.policy_revision, &body.policy_sha256)?;
        if prior.kind != Kind::Relationship
            || policy.content.subject_type != SubjectType::LegalEntity
        {
            return Err(Error::invalid(
                "WORK_POLICY_SUBJECT_UNSUPPORTED",
                "Esta política no aplica a este tipo de caso.",
            ));
        }
        if prior.content.scope.jurisdiction != policy.content.jurisdiction {
            return Err(Error::invalid(
                "WORK_POLICY_JURISDICTION_MISMATCH",
                "La política es para otro país. Revisa el alcance del caso.",
            ));
        }
        let mut draft = Draft::from(&prior);
        draft.content.scope.policy_name = policy.content.name.as_str().into_str();
        draft.content.scope.policy_version = policy.binding().as_str().into_str();
        draft.content.decision = Decision::default();
        let checks = policy
            .content
            .checks
            .iter()
            .map(|rule| {
                let required = rule.requirement == Requirement::Required;
                let label = Text::clip(&*rule.label);
                let mut check = ReviewCheck::new(rule.check_id.clone(), label, required);
                if rule.requirement == Requirement::NotApplicable {
                    check.outcome = Outcome::NotApplicable;
                }
                check.rationale = traza_kit::Note::clip(&*rule.rationale);
                check
            })
            .collect();
        draft.content.checks = List::new(checks).map_err(crate::full("verificaciones"))?;
        draft.evidence.retain(|item| item.kind != EvidenceKind::Policy);
        draft.evidence.push(Evidence::with_id(
            &format!("policy-{}", policy.sha256),
            EvidenceKind::Policy,
            &policy.policy_id,
            &policy.revision.to_string(),
            &policy,
            true,
            policy.updated_at,
        )?);
        draft.reopened = Some("PUBLISHED_POLICY_APPLIED".into());
        self.append(tx, &prior, draft, key, &request)
    }

    /// Saves the answers of the official lists into a counterparty case.
    pub fn capture_screening(
        &self,
        tx: &Tx,
        case: &str,
        body: &AtRevision,
        found: Vec<Evidence>,
        key: &Key,
    ) -> Result<Revision> {
        tx.require("case:write")?;
        let request = screening_request(case, body);
        if let Some(done) = self.operation(tx, key, &request)? {
            return Ok(done);
        }
        let prior = self.get(tx, case, None)?;
        crate::same_version(prior.revision, body.expected_revision)?;
        let draft = self.compose_screening(&prior, found)?;
        self.append(tx, &prior, draft, key, &request)
    }

    pub fn list(
        &self,
        tx: &Tx,
        filter: &WorkFilter,
        cursor: Option<&str>,
        limit: usize,
    ) -> Result<Page<Summary>> {
        Ok(self.revisions(tx, filter, cursor, limit)?.map(|work| work.summary()))
    }

    /// Every version of a case, newest first, with who took over what.
    pub fn history(
        &self,
        tx: &Tx,
        case: &str,
        cursor: Option<&str>,
        limit: usize,
    ) -> Result<Page<HistoryItem>> {
        let filter = WorkFilter { case: Some(case.into()), ..WorkFilter::default() };
        let page = self.revisions(tx, &filter, cursor, limit)?;
        let mut items = Vec::with_capacity(page.items.len());
        for (index, work) in page.items.iter().enumerate() {
            let earlier = match page.items.get(index + 1) {
                Some(earlier) => Some(earlier.clone()),
                None if work.revision > 1 => Some(self.load(tx, case, Some(work.revision - 1))?),
                None => None,
            };
            items.push(HistoryItem {
                summary: work.summary(),
                reopened_reason: work.reopened_reason.clone(),
                owner_changes: owner_changes(earlier.as_ref().map(|e| &e.content), &work.content),
            });
        }
        Ok(Page { items, next_cursor: page.next_cursor })
    }

    /// Newest version of every case that matches, or every version of one case.
    pub fn revisions(
        &self,
        tx: &Tx,
        filter: &WorkFilter,
        cursor: Option<&str>,
        limit: usize,
    ) -> Result<Page<Revision>> {
        tx.require("case:read")?;
        let candidate = filter.candidate.as_deref();
        let valid = (1..=50).contains(&limit)
            && filter.query.chars().count() <= 120
            && candidate.is_none_or(is_candidate);
        if !valid {
            return Err(Error::invalid("WORK_QUERY_INVALID", "La búsqueda no es válida."));
        }
        let tenant = tx.tenant()?;
        if let Some(case) = &filter.case {
            folder::visible(tx, case)?;
        }
        let mut parts = vec![
            json!(filter.query),
            json!(filter.kind.map_or("", Kind::as_str)),
            json!(filter.case),
        ];
        parts.extend(candidate.map(|id| json!(id)));
        let scope = format!("work:{tenant}:{}", digest(&parts));
        let anchor = cursor_decode(cursor, &scope)?.unwrap_or_default();
        let position = anchor.get(2).and_then(|value| value.parse::<i64>().ok());
        let rows = tx.all(
            &format!(
                "SELECT w.sha256, w.payload_json, (SELECT p.sha256 FROM work_revision p
                    WHERE p.tenant_id = w.tenant_id AND p.case_id = w.case_id
                      AND p.revision = w.revision - 1), w.updated_at, w.case_id, w.revision
                 FROM work_revision w JOIN cases_case c ON c.case_id = w.case_id
                 WHERE w.tenant_id = ?1 AND {VISIBLE}
                   AND (?2 IS NULL AND w.revision = (SELECT max(v.revision) FROM work_revision v
                            WHERE v.tenant_id = w.tenant_id AND v.case_id = w.case_id)
                        OR w.case_id = ?2)
                   AND (?3 = '' OR instr(fold(c.title), fold(?3)) > 0)
                   AND (?4 IS NULL OR w.kind = ?4)
                   AND (?5 IS NULL OR EXISTS (SELECT 1 FROM json_each(w.payload_json, '$.evidence') e
                        WHERE e.value ->> '$.kind' = 'directory'
                          AND e.value ->> '$.source_identity' = ?5))
                   AND (?6 IS NULL OR (w.updated_at, w.case_id, w.revision) < (?6, ?7, ?8))
                 ORDER BY w.updated_at DESC, w.case_id DESC, w.revision DESC LIMIT ?9"
            ),
            (
                tenant,
                &filter.case,
                &filter.query,
                filter.kind,
                candidate,
                anchor.first(),
                anchor.get(1),
                position,
                limit as i64 + 1,
            ),
            |row| {
                Ok((
                    (row.get::<_, String>(0)?, row.get::<_, String>(1)?),
                    row.get::<_, Option<String>>(2)?,
                    row.get::<_, String>(3)?,
                    row.get::<_, String>(4)?,
                    row.get::<_, i64>(5)?,
                ))
            },
        )?;
        let page = Page::from_rows(rows, limit, &scope, |row| {
            vec![row.2.clone(), row.3.clone(), row.4.to_string()]
        });
        let next_cursor = page.next_cursor;
        let items = page
            .items
            .iter()
            .map(|row| read(&row.0.0, &row.0.1, row.1.as_deref()))
            .collect::<Result<_>>()?;
        Ok(Page { items, next_cursor })
    }

    /// Newest version of the latest cases that hold some kind of evidence.
    pub fn holding(&self, tx: &Tx, kind: EvidenceKind, limit: usize) -> Result<Vec<Revision>> {
        tx.require("case:read")?;
        let cases: Vec<String> = tx.all(
            &format!(
                "SELECT w.case_id FROM work_revision w JOIN cases_case c ON c.case_id = w.case_id
                 WHERE w.tenant_id = ?1 AND {VISIBLE}
                   AND w.revision = (SELECT max(v.revision) FROM work_revision v
                        WHERE v.tenant_id = w.tenant_id AND v.case_id = w.case_id)
                   AND EXISTS (SELECT 1 FROM json_each(w.payload_json, '$.evidence') e
                        WHERE e.value ->> '$.kind' = ?2)
                 ORDER BY w.updated_at DESC, w.case_id DESC LIMIT ?3"
            ),
            (tx.tenant()?, kind, limit as i64),
            |row| row.get(0),
        )?;
        cases.iter().map(|case| self.load(tx, case, None)).collect()
    }

    /// What still prevents an approval, and whether the quotes can be compared.
    pub fn readiness(&self, tx: &Tx, case: &str) -> Result<Readiness> {
        let work = self.get(tx, case, None)?;
        let today = work.content.scope.as_of.max(tx.now().date());
        let quotes = work
            .content
            .shortlist
            .as_ref()
            .map(|list| compare_quotes(list, work.content.scope.as_of));
        let mut private_lists = Vec::new();
        for hook in &self.hooks {
            private_lists.extend(hook.readiness(tx, &work)?);
        }
        Ok(Readiness {
            revision: work.revision,
            approval_gaps: self.open_gaps(tx, &work, today)?,
            private_lists,
            quotes,
        })
    }

    /// Codes of everything an approval still needs.
    pub fn open_gaps(&self, tx: &Tx, work: &Revision, as_of: NaiveDate) -> Result<Vec<String>> {
        let policy = policy::pinned(&work.evidence)?;
        let content = &work.content;
        let mut gaps = approval_gaps(content, as_of, policy.is_some());
        if work.kind == Kind::Relationship && policy.is_none() {
            gaps.push("PUBLISHED_POLICY_REQUIRED".into());
        }
        gaps.extend(policy::gaps(policy.as_ref(), content, &work.evidence, tx.now(), |rule| {
            self.proof(tx, &work.case_id, rule)
        })?);
        gaps.extend(self.relationship_gaps(tx, work)?);
        for hook in &self.hooks {
            gaps.extend(hook.gaps(tx, content, &work.evidence)?);
        }
        Ok(gaps)
    }
}

pub fn screening_request(case: &str, body: &AtRevision) -> String {
    crate::request_hash(&format!("screening:{case}"), body)
}

/// Verifies the seal and the link to the previous version.
fn read(sha: &str, payload: &str, previous: Option<&str>) -> Result<Revision> {
    canon::verify_sealed(payload, "sha256", sha).map_err(|_| damaged())?;
    let work: Revision = serde_json::from_str(payload).map_err(|error| {
        tracing::error!(%error, "stored case version unreadable");
        damaged()
    })?;
    let linked = work.previous_sha256.as_deref() == previous;
    if linked && *work.sha256 == *sha { Ok(work) } else { Err(damaged()) }
}

/// Reviews with their own command cannot be slipped in through a general edit.
fn own_commands(next: &Content, prior: Option<&Content>) -> Result<()> {
    let same_renewals = prior
        .map_or(next.renewal_reviews.is_empty(), |old| old.renewal_reviews == next.renewal_reviews);
    if !same_renewals {
        return Err(Error::invalid(
            "RENEWAL_COMMAND_REQUIRED",
            "La revisión de renovación se guarda desde su propio paso.",
        ));
    }
    let same_assessments = prior.map_or(next.commercial_assessments.is_empty(), |old| {
        old.commercial_assessments == next.commercial_assessments
    });
    if !same_assessments {
        return Err(Error::invalid(
            "COMMERCIAL_COMMAND_REQUIRED",
            "Las evaluaciones con cita se guardan desde su propio paso.",
        ));
    }
    Ok(())
}

fn guard_relationships(prior: Option<&Revision>, next: &Content) -> Result<()> {
    let before: &[Relationship] = prior.map_or(&[], |prior| &prior.content.relationship_assertions);
    if *before == *next.relationship_assertions {
        return Ok(());
    }
    Err(Error::invalid(
        "RELATIONSHIP_COMMAND_REQUIRED",
        "Las relaciones se registran desde su propio paso.",
    ))
}

/// Copies text between fields with different bounds.
trait IntoStr {
    fn into_str<const MIN: usize, const MAX: usize>(self) -> traza_kit::Str<MIN, MAX>;
}

impl IntoStr for &str {
    fn into_str<const MIN: usize, const MAX: usize>(self) -> traza_kit::Str<MIN, MAX> {
        traza_kit::Str::clip(self)
    }
}

/// Cases that already look at one of these companies.
pub fn cases_about(tx: &Tx, candidates: &[Identifier]) -> Result<Vec<(String, String)>> {
    let ids = traza_kit::canonical(&candidates);
    tx.all(
        &format!(
            "SELECT DISTINCT e.value ->> '$.source_identity', w.case_id
             FROM work_revision w JOIN cases_case c ON c.case_id = w.case_id,
                json_each(w.payload_json, '$.evidence') e
             WHERE w.tenant_id = ?1 AND {VISIBLE}
               AND w.revision = (SELECT max(v.revision) FROM work_revision v
                    WHERE v.tenant_id = w.tenant_id AND v.case_id = w.case_id)
               AND e.value ->> '$.kind' = 'directory'
               AND e.value ->> '$.source_identity' IN (SELECT value FROM json_each(?2))
             LIMIT 500"
        ),
        (tx.tenant()?, ids),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
}

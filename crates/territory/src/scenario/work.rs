//! Scenarios kept in cases: saving one, opening it again, comparing two and replacing one with
//! a corrected version.

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::{
    Cases, Draft, request_hash, same_version, seal,
    work::{Content, CreateWork, Decision, Evidence, EvidenceKind, Kind, Review, Revision, Scope},
};
use traza_db::{Key, Tx};
use traza_kit::{At, Check, Digest, Error, Identifier, List, Result, Rule, Str, rule, unchecked};
use traza_web::Caller;

use super::{Difference, Evaluation, Scenario, difference, evaluate};
use crate::address;

/// The exact version of a case and the scenario in it that a person is looking at.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selector {
    pub revision: i64,
    pub work_sha256: Digest,
    pub evidence_id: Identifier,
    pub evidence_sha256: Digest,
}

/// Body of `scenarios.save`: a new market case whose question is the one of the scenario.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SaveScenario {
    #[serde(default = "crate::brief::market")]
    pub kind: Kind,
    pub title: Str<1, 200>,
    pub content: Content,
    #[serde(default)]
    pub opportunity_case_id: Option<Identifier>,
    #[serde(default)]
    pub candidate_ids: List<Identifier, 10>,
    #[serde(default)]
    pub market_query: Str<0, 120>,
    #[serde(default)]
    pub market_family: Str<0, 80>,
    pub scenario: Scenario,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EditPreview {
    pub baseline: Selector,
    pub scenario: Scenario,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Revise {
    pub baseline: Selector,
    pub scenario: Scenario,
    /// Digest of the comparison the person saw.
    pub preview_sha256: Digest,
    /// Inputs that changed and whose origin the person confirmed.
    #[serde(default)]
    pub reviewed_input_keys: List<String, 30>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CompareKept {
    pub baseline: Selector,
    pub candidate: Selector,
}
unchecked!(CompareKept);

/// A comparison signed for the person who asked for it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Comparison {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub principal_id: Identifier,
    pub case_id: Identifier,
    pub baseline: Selector,
    pub candidate: Option<Selector>,
    pub difference: Difference,
    pub sha256: Digest,
}

/// A scenario found in a case and calculated again.
#[derive(Debug, Clone)]
pub struct Selected {
    pub work: Revision,
    pub result: Evaluation,
}

impl Check for SaveScenario {
    fn check(&self) -> Result<(), Rule> {
        self.scenario.check()?;
        self.work().check()?;
        let (case, scenario) = (&self.content.scope, &self.scenario.scope);
        let same = self.kind == Kind::Market
            && *self.title == *self.scenario.title
            && case.question == scenario.question
            && case.geography == scenario.geography
            && case.as_of == scenario.as_of
            && self.market_query.is_empty()
            && self.market_family.is_empty();
        rule!(same, "SCENARIO_WORK_SCOPE_MISMATCH");
        Ok(())
    }
}

impl Check for EditPreview {
    fn check(&self) -> Result<(), Rule> {
        self.scenario.check()
    }
}

impl Check for Revise {
    fn check(&self) -> Result<(), Rule> {
        self.scenario.check()
    }
}

impl SaveScenario {
    /// The body a page sends: the case takes its title and scope from the scenario.
    pub fn new(owner: Identifier, scenario: Scenario) -> Self {
        let scope = &scenario.scope;
        let scope = Scope::new(scope.question.clone(), scope.geography.clone(), scope.as_of);
        Self {
            kind: Kind::Market,
            title: Str::clip(&scenario.title),
            content: Content::new(owner, scope),
            opportunity_case_id: None,
            candidate_ids: List::default(),
            market_query: Str::default(),
            market_family: Str::default(),
            scenario,
        }
    }

    fn work(&self) -> CreateWork {
        CreateWork {
            kind: self.kind,
            title: self.title.clone(),
            content: self.content.clone(),
            opportunity_case_id: self.opportunity_case_id.clone(),
            candidate_ids: self.candidate_ids.clone(),
            market_query: self.market_query.clone(),
            market_family: self.market_family.clone(),
        }
    }
}

impl Selector {
    /// The scenario of a case version, when it has one.
    pub fn of(work: &Revision) -> impl Iterator<Item = Self> + '_ {
        let scenarios = work.evidence.iter().filter(|item| item.kind == EvidenceKind::Scenario);
        scenarios.map(|evidence| Self {
            revision: work.revision,
            work_sha256: work.sha256.clone(),
            evidence_id: evidence.evidence_id.clone(),
            evidence_sha256: evidence.sha256.clone(),
        })
    }

    /// Address of the page that shows this exact scenario.
    pub fn href(&self, tenant: &str, case: &str) -> String {
        address(
            "/scenarios",
            &[
                ("tenant", tenant),
                ("case_id", case),
                ("revision", &self.revision.to_string()),
                ("work_sha256", &self.work_sha256),
                ("evidence_id", &self.evidence_id),
                ("evidence_sha256", &self.evidence_sha256),
            ],
        )
    }
}

/// A calculated scenario as a case keeps it.
pub fn evidence(result: &Evaluation) -> Result<Evidence> {
    let id = format!("scenario-{}", result.sha256);
    let identity = identity(result);
    let kind = EvidenceKind::Scenario;
    Evidence::with_id(&id, kind, &identity, &result.input_sha256, result, true, At::now())
}

fn identity(result: &Evaluation) -> String {
    format!("scenario:{}", result.request.template)
}

/// The scenario kept as evidence, calculated again. Anything that does not match is damage.
pub fn verified(kept: &Evidence) -> Result<Evaluation> {
    let damaged = || {
        Error::integrity(
            "SCENARIO_INTEGRITY",
            "El escenario guardado no coincide con su cálculo. No se puede usar.",
        )
    };
    let payload = Value::Object(kept.payload.clone());
    let result: Evaluation = serde_json::from_value(payload).map_err(|_| damaged())?;
    let same = evaluate(&result.request).is_ok_and(|again| again == result)
        && *kept.source_identity == *identity(&result)
        && *kept.source_revision == *result.input_sha256
        && *kept.evidence_id == *format!("scenario-{}", result.sha256)
        && kept.complete;
    if same { Ok(result) } else { Err(damaged()) }
}

/// Finds the scenario a person selected and refuses it when the case no longer says the same.
pub fn selected(tx: &Tx, cases: &Cases, case: &str, selector: &Selector) -> Result<Selected> {
    let moved = || {
        Error::conflict(
            "SCENARIO_SELECTION_CHANGED",
            "Ese escenario cambió desde que lo abriste. Ábrelo de nuevo desde el caso.",
        )
    };
    let work = cases.get(tx, case, Some(selector.revision))?;
    if work.sha256 != selector.work_sha256 {
        return Err(moved());
    }
    let found: Vec<&Evidence> =
        work.evidence.iter().filter(|item| item.evidence_id == selector.evidence_id).collect();
    let scenario = work.kind == Kind::Market
        && found.first().is_some_and(|item| item.kind == EvidenceKind::Scenario);
    if !scenario {
        return Err(Error::invalid(
            "SCENARIO_SELECTION_INVALID",
            "Elige un escenario guardado en un caso de mercado.",
        ));
    }
    // A case of the old application can hold the same scenario twice.
    let evidence = found.into_iter().find(|item| item.sha256 == selector.evidence_sha256);
    let evidence = evidence.ok_or_else(moved)?;
    let result = verified(evidence)?;
    Ok(Selected { work, result })
}

/// Opens a case with a scenario.
pub fn save(caller: &Caller, body: &SaveScenario, key: &Key) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    let kept = evidence(&evaluate(&body.scenario)?)?;
    let request = request_hash("create", body);
    caller.write(|tx| cases.create_for(tx, &body.work(), vec![kept], key, &request))
}

fn signed(
    tx: &Tx,
    case: &str,
    baseline: &Selector,
    candidate: Option<&Selector>,
    difference: &Difference,
) -> Result<Comparison> {
    seal(&json!({
        "schema_version": "retained-scenario-comparison/1",
        "tenant_id": tx.tenant()?,
        "principal_id": tx.principal_id()?,
        "case_id": case,
        "baseline": baseline,
        "candidate": candidate,
        "difference": difference,
    }))
}

/// What changes if a kept scenario is replaced with `body.scenario`.
pub fn preview(tx: &Tx, cases: &Cases, case: &str, body: &EditPreview) -> Result<Comparison> {
    let baseline = selected(tx, cases, case, &body.baseline)?;
    let difference = difference(&baseline.result, &evaluate(&body.scenario)?)?;
    signed(tx, case, &body.baseline, None, &difference)
}

/// Compares two scenarios kept in the same case.
pub fn compare(tx: &Tx, cases: &Cases, case: &str, body: &CompareKept) -> Result<Comparison> {
    let baseline = selected(tx, cases, case, &body.baseline)?;
    let candidate = selected(tx, cases, case, &body.candidate)?;
    let difference = difference(&baseline.result, &candidate.result)?;
    signed(tx, case, &body.baseline, Some(&body.candidate), &difference)
}

/// Replaces the scenario of a case with the one the person reviewed. The decision and the
/// checks of the case start again, because they were made with other numbers.
pub fn revise(tx: &Tx, cases: &Cases, case: &str, body: &Revise, key: &Key) -> Result<Revision> {
    tx.require("case:write")?;
    let request = request_hash(&format!("scenario:{case}"), body);
    if let Some(done) = cases.operation(tx, key, &request)? {
        return Ok(done);
    }
    let prior = cases.get(tx, case, None)?;
    same_version(prior.revision, body.baseline.revision)?;
    if prior.sha256 != body.baseline.work_sha256 {
        return Err(Error::conflict(
            "VERSION_CONFLICT",
            "Este caso cambió mientras lo editabas. Ábrelo de nuevo antes de guardar.",
        ));
    }
    let edit = EditPreview { baseline: body.baseline.clone(), scenario: body.scenario.clone() };
    let reviewed = preview(tx, cases, case, &edit)?;
    check_reviewed(body, &reviewed)?;
    let mut draft = Draft::from(&prior);
    rescope(&mut draft, &reviewed.difference.baseline.request, &body.scenario);
    let replaced = &body.baseline.evidence_id;
    if draft.content.checks.iter().any(|check| check.evidence_ids.contains(replaced)) {
        return Err(Error::invalid(
            "SCENARIO_CHECK_REFERENCE",
            "Una verificación del caso cita este escenario. Quita esa cita antes de cambiarlo.",
        ));
    }
    replace(&mut draft.evidence, replaced, evidence(&reviewed.difference.candidate)?);
    draft.reopened = Some("SCENARIO_INPUTS_CHANGED".into());
    cases.append(tx, &prior, draft, key, &request)
}

/// Puts the corrected scenario where the old one was. When the correction says the same as
/// another scenario of the case, that one stays and the old one goes.
fn replace(kept: &mut Vec<Evidence>, old: &Identifier, new: Evidence) {
    if new.evidence_id != *old && kept.iter().any(|item| item.evidence_id == new.evidence_id) {
        kept.retain(|item| item.evidence_id != *old);
    } else if let Some(item) = kept.iter_mut().find(|item| item.evidence_id == *old) {
        *item = new;
    }
}

fn check_reviewed(body: &Revise, reviewed: &Comparison) -> Result<()> {
    if reviewed.sha256 != body.preview_sha256 {
        return Err(Error::conflict(
            "SCENARIO_PREVIEW_CHANGED",
            "El cálculo cambió después de tu revisión. Vuelve a calcular antes de guardar.",
        ));
    }
    if reviewed.difference.review_input_keys != body.reviewed_input_keys[..] {
        return Err(Error::invalid(
            "SCENARIO_INPUT_REVIEW_REQUIRED",
            "Confirma de dónde sale cada dato que cambiaste.",
        ));
    }
    if reviewed.difference.baseline.request.template != body.scenario.template {
        return Err(Error::invalid(
            "SCENARIO_TEMPLATE_CHANGED",
            "Para usar otra fórmula, guarda un escenario nuevo.",
        ));
    }
    Ok(())
}

/// The case follows its scenario in everything it took from it. A title or a question that
/// someone wrote for the case itself stays.
fn rescope(draft: &mut Draft, before: &Scenario, after: &Scenario) {
    if *draft.title == *before.title {
        draft.title = Str::clip(&after.title);
    }
    let scope = &mut draft.content.scope;
    if scope.question == before.scope.question {
        scope.question = after.scope.question.clone();
    }
    if scope.geography == before.scope.geography {
        scope.geography = after.scope.geography.clone();
    }
    if scope.as_of == before.scope.as_of {
        scope.as_of = after.scope.as_of;
    }
    draft.content.decision = Decision::default();
    for check in draft.content.checks.as_mut_slice() {
        check.review = Review::Unreviewed;
    }
}

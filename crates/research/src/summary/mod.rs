//! What a run answers and what it leaves without an answer. Each sentence cites the results that
//! support it, and one that they do not support is taken out and said to be missing.

mod say;

use serde::Serialize;
use traza_db::Tx;
use traza_kit::{Error, Result, canon, choice, error::explain};

use crate::{
    observe::{Draft, Kind, Observation},
    plan::{Disposition, Step, Unsupported},
    run::{self, Progress, Run, State, StepState, turn},
    store::{self, PlanVersion},
    verify,
};

/// Sentences, and things without an answer, that one summary has room for.
const MOST: usize = 80;
/// Results that one sentence may cite.
const CITED: usize = 20;

/// One sentence and the results that support it.
#[derive(Debug, Clone, Serialize)]
pub struct Claim {
    pub claim_id: String,
    pub step_id: String,
    pub text: String,
    pub observation_ids: Vec<String>,
    pub relations: Vec<String>,
}

choice! {
    pub enum Lack {
        NoAnswer = "sin_respuesta" => "Sin respuesta",
        NoSource = "sin_capacidad_aprobada" => "Ninguna fuente lo dice",
        Pending = "pendiente" => "Todavía no",
    }
}

/// Something that was asked and nobody answered.
#[derive(Debug, Clone, Serialize)]
pub struct Unanswered {
    pub item_id: String,
    pub subquestion: String,
    pub status: Lack,
    pub reason: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Summary {
    pub schema_version: &'static str,
    pub run_id: String,
    pub plan_version: i64,
    pub run_state: State,
    pub claims: Vec<Claim>,
    pub unanswered: Vec<Unanswered>,
    pub removed_claims: usize,
    /// A person decides, always.
    pub conclusion: &'static str,
    pub sha256: String,
}

/// What one step answered, and what it left without an answer.
pub struct Part {
    pub step_id: String,
    pub claims: Vec<Claim>,
    pub lacks: Vec<Unanswered>,
    /// Sentences that its results did not support.
    removed: usize,
}

/// Everything a page about a run needs, read at once.
pub struct Told {
    pub plan: PlanVersion,
    pub run: Run,
    pub observations: Vec<Observation>,
    /// One for each step, in the order of the plan.
    pub parts: Vec<Part>,
    /// What was asked and no step looks for.
    pub outside: Vec<Unanswered>,
}

pub fn of_run(tx: &Tx, id: &str) -> Result<Told> {
    let run = run::get(tx, id)?;
    let plan = store::plan(tx, &run.investigation_id, Some(run.plan_version))?;
    if plan.sha256 != run.plan_sha256 {
        return Err(Error::integrity(
            "INVESTIGATION_PLAN_INTEGRITY_INVALID",
            "Un plan guardado no coincide con su sello. No se muestra.",
        ));
    }
    let observations = turn::observations(tx, id, None)?;
    let steps = plan.plan.steps.iter();
    let parts = steps
        .filter_map(|step| Some(part(step, run.step(&step.step_id)?, &observations)))
        .collect();
    let outside = plan.plan.unsupported.iter().map(outside).collect();
    Ok(Told { plan, run, observations, parts, outside })
}

impl Told {
    /// All of it as one sealed answer.
    pub fn summary(&self) -> Result<Summary> {
        let claims = self.parts.iter().flat_map(|part| &part.claims);
        let lacks = self.parts.iter().flat_map(|part| &part.lacks);
        let mut summary = Summary {
            schema_version: "investigation-summary/1",
            run_id: self.run.run_id.clone(),
            plan_version: self.run.plan_version,
            run_state: self.run.state,
            claims: claims.take(MOST).cloned().collect(),
            unanswered: self.outside.iter().chain(lacks).take(MOST).cloned().collect(),
            removed_claims: self.parts.iter().map(|part| part.removed).sum(),
            conclusion: "human_review_required",
            sha256: String::new(),
        };
        (_, summary.sha256) = canon::seal(serde_json::to_value(&summary)?, "sha256");
        Ok(summary)
    }
}

fn part(step: &Step, progress: &Progress, observations: &[Observation]) -> Part {
    let of_step = |item: &&Observation| {
        item.step_id == step.step_id && item.generation == progress.generation
    };
    let items: Vec<&Observation> = observations.iter().filter(of_step).collect();
    let supported = |claim: &Claim| {
        let cites = |item: &&&Observation| claim.observation_ids.contains(&item.observation_id);
        let cited: Vec<&Draft> = items.iter().filter(cites).map(|item| &item.draft).collect();
        cited.len() == claim.observation_ids.len()
            && verify::holds(&claim.text, &claim.relations, &cited)
    };
    let (claims, unsupported): (Vec<_>, Vec<_>) =
        say::sentences(step, &items).into_iter().partition(supported);
    let removed = unsupported.len();
    let mut lacks: Vec<Unanswered> = unsupported
        .into_iter()
        .map(|claim| Unanswered {
            item_id: format!("removed-{}", claim.claim_id),
            subquestion: step.subquestion.clone(),
            status: Lack::NoAnswer,
            reason: "Una frase decía algo que los resultados no dicen, así que se quitó.".into(),
        })
        .collect();
    if claims.is_empty() {
        lacks.push(silent(step, progress));
    }
    lacks.extend(gaps(step, progress, &items));
    Part { step_id: step.step_id.clone(), claims, lacks, removed }
}

/// A part of the question that has no step.
fn outside(item: &Unsupported) -> Unanswered {
    let by_choice = matches!(
        item.disposition,
        Disposition::Missing | Disposition::Excluded | Disposition::Full
    );
    Unanswered {
        item_id: item.item_id.clone(),
        subquestion: item.label.clone(),
        status: if by_choice { Lack::NoAnswer } else { Lack::NoSource },
        reason: item.reason.clone(),
    }
}

/// A step that says nothing, with the reason.
fn silent(step: &Step, progress: &Progress) -> Unanswered {
    let reason = match progress.state {
        StepState::Queued => "Falta empezar este paso.".to_owned(),
        StepState::Running => "Este paso se está consultando ahora.".to_owned(),
        StepState::Failed => {
            format!("{} Eso no significa que no haya registros.", why(progress))
        }
        StepState::Cancelled | StepState::Skipped => why(progress),
        _ if progress.error_code.is_some() => why(progress),
        _ => "La fuente respondió y no tenía nada que conteste esto.".to_owned(),
    };
    Unanswered {
        item_id: format!("step-{}", step.step_id),
        subquestion: step.subquestion.clone(),
        status: if progress.state.pending() { Lack::Pending } else { Lack::NoAnswer },
        reason,
    }
}

/// Why a step ended like that, in a sentence.
pub fn why(progress: &Progress) -> String {
    let known = progress.error_code.as_deref().and_then(explain);
    known.unwrap_or("La fuente no respondió bien.").to_owned()
}

/// What the results of a step say that they leave out.
fn gaps(step: &Step, progress: &Progress, items: &[&Observation]) -> Vec<Unanswered> {
    let mut gaps = Vec::new();
    let mut gap = |subquestion: String, reason: String| {
        gaps.push(Unanswered {
            item_id: format!("gap-{}-{}", step.step_id, gaps.len() + 1),
            subquestion,
            status: Lack::NoAnswer,
            reason,
        });
    };
    for item in items {
        let status = item.value("status");
        if item.kind == Kind::ListCheck && matches!(status, Some("unavailable" | "partial")) {
            let told = item.value("errors").or(item.value("not_checked"));
            let reason = told.unwrap_or("No se pudo leer completa.");
            gap(format!("¿Aparece en {}?", item.label), reason.to_owned());
        }
        if let Some(missing) = item.value("not_loaded") {
            let reason = format!("No se pudo leer {missing}. Puede haber más empresas ahí.");
            gap(step.subquestion.clone(), reason);
        }
        let unattributed = item.number("unattributed").filter(|count| !count.is_zero());
        if let Some(count) = unattributed {
            let reason = format!(
                "SECOP II tiene otros contratos en sus cuentas que podrían ser de otra empresa. Son {}.",
                traza_kit::fmt::dec(count, 0)
            );
            gap(step.subquestion.clone(), reason);
        }
    }
    let stale = progress.error_code.as_deref() == Some("SOURCE_STALE");
    if stale {
        gap(step.subquestion.clone(), why(progress));
    }
    gaps
}

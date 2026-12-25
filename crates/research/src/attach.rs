//! Takes results of a run to a case. They go as they were read, and whoever decides there sees
//! where each one came from.

use std::collections::HashSet;

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::{
    Cases, Draft,
    work::{Decision, Disposition, Evidence, EvidenceKind},
};
use traza_db::{Key, Tx};
use traza_kit::{At, Check, Digest, Error, Identifier, List, Result, Rule, rule};

use crate::{
    observe::{Draft as Found, Observation},
    run::{self, Happened, Run, StepState, turn},
    store::{Action, READ, event, once, scope},
};

/// Evidence that one version of a case has room for.
const ROOM: usize = 40;
/// Results shown as already taken to a case.
const SHOWN: i64 = 400;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Attach {
    pub case_id: Identifier,
    pub expected_case_revision: i64,
    pub observation_ids: List<Identifier, 20>,
}

impl Check for Attach {
    fn check(&self) -> Result<(), Rule> {
        let ids = &self.observation_ids;
        rule!(!ids.is_empty(), "INVESTIGATION_ATTACH_EMPTY", "observation_ids");
        let distinct: HashSet<&str> = ids.iter().map(|id| id.as_str()).collect();
        rule!(distinct.len() == ids.len(), "INVESTIGATION_ATTACH_DUPLICATE", "observation_ids");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Attached {
    pub observation_id: String,
    pub observation_sha256: String,
    pub evidence_id: Identifier,
    pub evidence_sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Receipt {
    pub run_id: String,
    pub case_id: Identifier,
    pub case_revision: i64,
    pub case_sha256: String,
    pub attached: Vec<Attached>,
    pub attached_by: String,
    pub attached_at: At,
}

/// A result and the case that has it.
#[derive(Debug, Clone, Serialize)]
pub struct Kept {
    pub observation_id: String,
    pub case_id: String,
    pub case_revision: i64,
    pub evidence_id: String,
    pub attached_by: String,
    pub attached_at: At,
}

/// Adds results to a case as a new version of it. A decision already made goes back to pending,
/// because it was made without them.
pub fn attach(tx: &Tx, cases: &Cases, key: &Key, run: &str, body: &Attach) -> Result<Receipt> {
    let tenant = scope(tx, READ)?;
    once(tx, key, Action::Attach, run, body, || {
        let run = run::get(tx, run)?;
        let prior = cases.get(tx, &body.case_id, None)?;
        if prior.revision != body.expected_case_revision {
            return Err(Error::conflict(
                "INVESTIGATION_CASE_CONFLICT",
                "El caso cambió mientras escogías. Ábrelo de nuevo.",
            ));
        }
        let mut draft = Draft::from(&prior);
        let mut attached = Vec::new();
        for id in body.observation_ids.iter() {
            let found = turn::observation(tx, &run.run_id, id)?;
            let item = evidence(&run, &found)?;
            if draft.evidence.iter().any(|old| old.evidence_id == item.evidence_id) {
                continue;
            }
            attached.push(Attached {
                observation_id: found.observation_id,
                observation_sha256: found.sha256,
                evidence_id: item.evidence_id.clone(),
                evidence_sha256: item.sha256.clone(),
            });
            draft.keep(item);
        }
        if attached.is_empty() {
            return Err(Error::invalid(
                "INVESTIGATION_EVIDENCE_ALREADY_ATTACHED",
                "Ese caso ya tiene estos resultados.",
            ));
        }
        if draft.evidence.len() > ROOM {
            return Err(Error::invalid(
                "INVESTIGATION_ATTACH_LIMIT",
                "Un caso guarda hasta 40 evidencias. Escoge menos resultados.",
            ));
        }
        if draft.content.decision.disposition != Disposition::Pending {
            draft.content.decision = Decision::default();
            draft.reopened = Some("INVESTIGATION_EVIDENCE_ATTACHED".into());
        }
        let request = traza_cases::request_hash(&format!("attach:{}", run.run_id), body);
        let saved = cases.append(tx, &prior, draft, key, &request)?;
        let receipt = Receipt {
            run_id: run.run_id.clone(),
            case_id: body.case_id.clone(),
            case_revision: saved.revision,
            case_sha256: saved.sha256.to_string(),
            attached,
            attached_by: tx.principal_id()?.to_owned(),
            attached_at: tx.now(),
        };
        record(tx, tenant, &run, &receipt)?;
        Ok(receipt)
    })
}

/// A result as a case keeps it.
fn evidence(run: &Run, found: &Observation) -> Result<Evidence> {
    let mut payload = json!({
        "schema_version": "investigation-evidence/1",
        "name": found.label,
        "reference": {
            "investigation_id": run.investigation_id,
            "plan_version": run.plan_version,
            "plan_sha256": run.plan_sha256,
            "run_id": run.run_id,
            "step_id": found.step_id,
            "observation_id": found.observation_id,
            "observation_sha256": found.sha256,
        },
        "observation": found,
        "boundary": "Resultado de una investigación. No confirma quién es la empresa ni aprueba nada.",
    });
    if Found::is_sample(found) {
        payload["sample"] = Value::Bool(true);
    }
    let step = run.step(&found.step_id);
    Evidence::with_id(
        &format!("investigation-{}", &found.sha256[..48]),
        EvidenceKind::Investigation,
        &found.locator.source_id,
        &found.locator.source_revision,
        &payload,
        step.is_some_and(|step| step.state == StepState::Succeeded),
        found.observed_at,
    )
}

fn record(tx: &Tx, tenant: &str, run: &Run, receipt: &Receipt) -> Result<()> {
    for item in &receipt.attached {
        tx.run(
            "INSERT INTO investigation_attachment VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tenant,
                &run.run_id,
                &item.observation_id,
                &receipt.case_id,
                receipt.case_revision,
                &item.evidence_id,
                &receipt.attached_by,
                receipt.attached_at,
            ),
        )?;
    }
    let detail = json!({
        "case_id": receipt.case_id,
        "case_revision": receipt.case_revision,
        "count": receipt.attached.len(),
    });
    run::note(tx, &run.run_id, Happened::Attached, None, &detail)?;
    let event = event("evidence_attached", &run.investigation_id).meta("run_id", &run.run_id);
    tx.audit(event.meta("case_id", &receipt.case_id).meta("case_revision", receipt.case_revision))?;
    Ok(())
}

/// The results of a run that some case has.
pub fn of_run(tx: &Tx, run: &str) -> Result<Vec<Kept>> {
    let tenant = scope(tx, READ)?;
    run::get(tx, run)?;
    tx.all(
        "SELECT observation_id, case_id, case_revision, evidence_id, attached_by, attached_at
         FROM investigation_attachment WHERE tenant_id = ? AND run_id = ?
         ORDER BY attached_at, observation_id LIMIT ?",
        (tenant, run, SHOWN),
        |row| {
            Ok(Kept {
                observation_id: row.get(0)?,
                case_id: row.get(1)?,
                case_revision: row.get(2)?,
                evidence_id: row.get(3)?,
                attached_by: row.get(4)?,
                attached_at: row.get(5)?,
            })
        },
    )
}

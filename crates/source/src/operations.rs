//! Everything known about each group of sources, for whoever runs the installation.

use serde::Serialize;
use serde_json::Value;
use traza_db::{Key, Tx};
use traza_kit::{At, Error, Result};
use traza_net::Lake;
use traza_web::Caller;

use crate::{
    aspects,
    capability::{self, Serving},
    catalog::{self, Binding},
    check,
    contract::{self, Contract},
    decision::{self, Action, Aspect, Decide, Decision, Findings, Gate, Verdict},
    impact::{self, Affected, Reach},
    incident::{self, Active},
    meaning::{self, Review, Standing},
    runtime::{self, Runtime},
};

/// One group: what it is, whether it is open and how it is doing.
#[derive(Debug, Clone, Serialize)]
pub struct Overview {
    pub binding: &'static Binding,
    pub serving: Serving,
    pub runtime: Option<Runtime>,
    pub runtime_error: Option<String>,
    pub semantic_gate: Gate,
}

impl Overview {
    fn read(
        tx: &Tx,
        lake: &Lake,
        binding: &'static Binding,
        serving: Serving,
        reviews: &[Review],
    ) -> Self {
        let (runtime, runtime_error) = match runtime::runtime(tx, lake, &binding.capability_id) {
            Ok(runtime) => (Some(runtime), None),
            // The rest of the page still helps, and the state of the source is known.
            Err(error) => {
                tracing::error!(%error, capability = binding.capability_id, "source unreadable");
                (None, Some("SOURCE_INDEX_INVALID".into()))
            }
        };
        let semantic_gate = aspects::meaning(runtime.as_ref(), reviews);
        Self { binding, serving, runtime, runtime_error, semantic_gate }
    }

    /// The four aspects in the order people read them.
    pub fn gates(&self) -> Vec<Gate> {
        let mut gates = self.runtime.as_ref().map(|now| now.gates.clone()).unwrap_or_default();
        gates.push(self.semantic_gate.clone());
        gates.sort_by_key(|gate| gate.gate);
        gates
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Overviews {
    pub items: Vec<Overview>,
    pub index_available: bool,
    pub generated_at: At,
}

/// Every group as it is now.
pub fn all(tx: &Tx, lake: &Lake) -> Result<Overviews> {
    tx.require("source:operate")?;
    let reviews = meaning::current(tx)?;
    let states = capability::all(tx)?;
    let items = catalog::ALL
        .iter()
        .zip(states)
        .map(|(binding, serving)| Overview::read(tx, lake, binding, serving, &reviews))
        .collect();
    Ok(Overviews { items, index_available: true, generated_at: tx.now() })
}

pub fn one(tx: &Tx, lake: &Lake, id: &str) -> Result<Overview> {
    tx.require("source:operate")?;
    let binding = catalog::find(id).ok_or_else(capability::unknown)?;
    let serving = capability::serving(tx, id)?;
    Ok(Overview::read(tx, lake, binding, serving, &meaning::current(tx)?))
}

/// What closing a group would touch.
#[derive(Debug, Clone, Serialize)]
pub struct Impact {
    pub capability_id: String,
    pub surfaces: &'static [&'static str],
    pub evidence_kinds: Vec<String>,
    pub watches_depend: bool,
    pub unaffected_capabilities: Vec<&'static str>,
    #[serde(flatten)]
    pub work: WorkCounts,
    pub tenant_sample: Vec<Affected>,
}

#[derive(Debug, Clone, Serialize)]
pub struct WorkCounts {
    /// `requires_case_read` when the person may not see cases, so nothing is counted.
    pub tenant_work: &'static str,
    pub tenant_cases: Option<usize>,
    pub tenant_reports: Option<usize>,
    pub tenant_watches: Option<usize>,
    pub tenant_counts_capped: bool,
}

impl WorkCounts {
    /// Adds up several groups. One that cannot be seen hides them all.
    fn of<'a>(reaches: impl IntoIterator<Item = &'a Option<Reach>>) -> Self {
        let mut sum = Some(Reach::default());
        for reach in reaches {
            sum = sum.zip(reach.as_ref()).map(|(sum, reach)| Reach {
                cases: sum.cases + reach.cases,
                reports: sum.reports + reach.reports,
                watches: sum.watches + reach.watches,
                capped: sum.capped || reach.capped,
                sample: Vec::new(),
            });
        }
        Self {
            tenant_work: if sum.is_some() { "visible" } else { "requires_case_read" },
            tenant_cases: sum.as_ref().map(|sum| sum.cases),
            tenant_reports: sum.as_ref().map(|sum| sum.reports),
            tenant_watches: sum.as_ref().map(|sum| sum.watches),
            tenant_counts_capped: sum.is_some_and(|sum| sum.capped),
        }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct Detail {
    #[serde(flatten)]
    pub overview: Overview,
    pub schema_incidents: Vec<Active>,
    pub schema_incident_snapshot_sha256: String,
    pub decisions: Vec<Decision>,
    pub impact: Impact,
}

pub fn detail(tx: &Tx, lake: &Lake, id: &str) -> Result<Detail> {
    let overview = one(tx, lake, id)?;
    let open = incident::active(tx, id)?;
    let reach = impact::reach(tx, id)?;
    let binding = overview.binding;
    let others = catalog::ALL.iter().map(|other| other.capability_id.as_str());
    Ok(Detail {
        schema_incident_snapshot_sha256: incident::snapshot(&open),
        schema_incidents: open,
        decisions: decision::history(tx, id, None, 10)?.items,
        impact: Impact {
            capability_id: id.into(),
            surfaces: binding.surfaces,
            evidence_kinds: binding.evidence_kinds.iter().map(ToString::to_string).collect(),
            watches_depend: binding.watches_depend,
            unaffected_capabilities: others.filter(|other| *other != id).collect(),
            work: WorkCounts::of([&reach]),
            tenant_sample: reach.map(|reach| reach.sample).unwrap_or_default(),
        },
        overview,
    })
}

/// Pauses, withdraws or reopens a group. To reopen one that a change of format closed, Traza
/// checks first that the change is over.
pub async fn decide(caller: &Caller, id: &str, body: &Decide, key: &Key) -> Result<Decision> {
    let lake = caller.get::<Lake>();
    let (done, open) = caller.read(|tx| {
        tx.require("source:operate")?;
        catalog::find(id).ok_or_else(capability::unknown)?;
        let done = decision::replay(tx, key.as_str(), &body.request(id))?;
        Ok((done, incident::active(tx, id)?))
    })?;
    if let Some(done) = done {
        return Ok(done);
    }
    let mut proof = None;
    if body.action == Action::Restore && !open.is_empty() {
        let seen = body.incident_snapshot_sha256.as_ref().map(|sha256| sha256.as_str());
        if seen != Some(incident::snapshot(&open).as_str()) {
            return Err(incident::changed());
        }
        proof = Some(check::prove(caller, id, &open).await?);
    }
    caller.write(|tx| {
        let now = one(tx, lake, id)?;
        let mut gates = now.gates();
        if proof.is_some() {
            // What closed it was checked a moment ago, so that check is the newest one.
            gates.retain(|gate| gate.gate != Aspect::Schema);
            let (code, detail) = if catalog::layer_of(id).is_some() {
                ("GEO_RETAINED_REVISION_VERIFIED", "El archivo de la capa está completo.")
            } else {
                ("INCIDENT_SCHEMAS_REVALIDATED", "Se comprobó de nuevo lo que cerró esta fuente.")
            };
            gates.push(Gate::new(Aspect::Schema, Verdict::Passed, code, detail));
        }
        let index_sha256 = now.runtime.map(|runtime| runtime.index_sha256);
        decision::decide(tx, id, body, &Findings { gates, index_sha256, proof: proof.clone() }, key)
    })
}

/// A description, who reviewed it last and where that leaves it.
#[derive(Debug, Clone, Serialize)]
pub struct Reviewed {
    pub contract: &'static Contract,
    pub decision: Option<Review>,
    pub decision_state: Standing,
}

impl Reviewed {
    fn new(contract: &'static Contract, decision: Option<Review>) -> Self {
        Self { contract, decision_state: Standing::of(contract, decision.as_ref()), decision }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct ReviewedPage {
    pub items: Vec<Reviewed>,
    pub ontology_version: &'static str,
    pub generated_at: At,
}

/// Every description with the last review of each one.
pub fn meanings(tx: &Tx) -> Result<ReviewedPage> {
    tx.require("semantics:review")?;
    let mut reviews = meaning::current(tx)?;
    let items = contract::all()
        .iter()
        .map(|contract| {
            let mine = reviews.iter().position(|review| review.mapping_id == contract.mapping_id);
            Reviewed::new(contract, mine.map(|index| reviews.swap_remove(index)))
        })
        .collect();
    Ok(ReviewedPage { items, ontology_version: contract::version(), generated_at: tx.now() })
}

#[derive(Debug, Clone, Serialize)]
pub struct MeaningImpact {
    pub mapping_id: String,
    pub used_by: Vec<String>,
    /// Groups that a rejection closes.
    pub reject_blocks: Vec<String>,
    pub serving: Vec<Serving>,
    #[serde(flatten)]
    pub work: WorkCounts,
}

#[derive(Debug, Clone, Serialize)]
pub struct MeaningDetail {
    #[serde(flatten)]
    pub reviewed: Reviewed,
    pub raw_contract: &'static Value,
    pub history: Vec<Review>,
    pub impact: MeaningImpact,
}

pub(crate) fn description(mapping: &str) -> Result<&'static Contract> {
    contract::find(mapping).ok_or_else(|| {
        Error::missing(
            "MEANING_CONTRACT_NOT_FOUND",
            "Ese significado no está entre los que Traza usa.",
        )
    })
}

pub fn meaning(tx: &Tx, mapping: &str) -> Result<MeaningDetail> {
    tx.require("semantics:review")?;
    let contract = description(mapping)?;
    let used = &contract.used_by;
    let reaches = used.iter().map(|id| impact::reach(tx, id)).collect::<Result<Vec<_>>>()?;
    Ok(MeaningDetail {
        reviewed: Reviewed::new(contract, meaning::latest(tx, mapping, None)?),
        raw_contract: &contract.original,
        history: meaning::history(tx, mapping, None, 20)?.items,
        impact: MeaningImpact {
            mapping_id: mapping.into(),
            used_by: used.clone(),
            reject_blocks: used.clone(),
            serving: used.iter().map(|id| capability::serving(tx, id)).collect::<Result<_>>()?,
            work: WorkCounts::of(&reaches),
        },
    })
}

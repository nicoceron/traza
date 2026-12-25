//! The plan of an investigation: what will be asked, to whom, and what stays without an answer.
//! The same question, scope and installation always give the same plan, and its digest is what a
//! person approves.

mod compile;
pub mod guess;
pub mod input;
mod named;
mod titles;

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;
use traza_kit::choice;

pub use compile::compile;
pub use input::Input;

use crate::{
    capability::{Capability, Context, Limits},
    topic,
};

pub const PLANNER: &str = "investigation-planner/1";
pub const MAX_STEPS: usize = 8;
/// Results that one run may keep.
pub const MAX_ROWS: usize = 400;

choice! {
    /// Why a part of the question has no step.
    pub enum Disposition {
        Unanswerable = "no_approved_capability" => "Ninguna fuente lo responde",
        Missing = "missing_scope" => "Falta un dato",
        Closed = "capability_not_configured" => "La fuente está cerrada",
        Excluded = "excluded_by_user" => "Lo quitaste",
        Full = "step_budget" => "No cabe",
        Buyer = "channel_incompatible" => "No sirve para ese comprador",
    }
}

/// Values a step was approved with. `null` says that nothing narrows it.
pub type Parameters = BTreeMap<String, Value>;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Step {
    pub step_id: String,
    pub ordinal: usize,
    pub capability_id: Capability,
    pub capability_version: String,
    pub title: String,
    pub subquestion: String,
    pub parameters: Parameters,
    pub depends_on: Vec<String>,
    pub topic_ids: Vec<String>,
    pub source_ids: Vec<String>,
    pub limits: Limits,
    pub limitations: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Unsupported {
    pub item_id: String,
    pub topic_id: String,
    pub label: String,
    pub matched_text: String,
    pub disposition: Disposition,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Budget {
    pub steps: usize,
    pub max_rows: usize,
    pub max_bytes: i64,
    pub max_duration_seconds: i64,
    pub max_source_calls: i64,
    pub cost_units: i64,
    pub max_attempts_per_step: i64,
    pub provider_cost: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Preview {
    pub planner_version: String,
    pub capability_version: String,
    pub input: Input,
    pub context: Context,
    pub topics: Vec<topic::Match>,
    pub steps: Vec<Step>,
    pub unsupported: Vec<Unsupported>,
    pub budget: Budget,
    pub executable: bool,
    /// What the sources can say to somebody who sells to the buyer that was named.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub answerability: Option<Value>,
    pub preview_sha256: String,
}

impl Preview {
    pub fn step(&self, id: &str) -> Option<&Step> {
        self.steps.iter().find(|step| step.step_id == id)
    }
}

impl Step {
    pub fn text(&self, name: &str) -> Option<&str> {
        self.parameters.get(name)?.as_str()
    }

    pub fn number(&self, name: &str) -> Option<i64> {
        self.parameters.get(name)?.as_i64()
    }
}

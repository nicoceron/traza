//! The assistant: a question in the words of a person, answered by Claude with the readers that
//! Traza already has. It only reads, and it only says what the records it cites say.

mod check;
pub mod claude;
mod desk;
pub mod key;
mod say;
pub mod store;
mod tools;
pub mod work;

use std::time::Duration;

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use traza_cases::folder::Proof;
use traza_kit::{At, Check, Error, Identifier, Result, Rule, Str, choice, rule};

use crate::query::Hash;

pub use desk::Record;
pub use say::{Class, Part, Sentence};
pub use tools::Receipt;

pub const READ: &str = "agent:read";
pub const RUN: &str = "agent:run";

/// Changes when the same question may get another answer from the same records.
const PROMPT: &str = "traza-assistant/1";

/// What one question may take before it stops.
const CALLS: usize = 12;
const ROWS: usize = 1_000;
const TURNS: usize = 16;
const PATIENCE: Duration = Duration::from_mins(10);
/// In dollars of the United States.
const COST: Decimal = Decimal::ONE;

choice! {
    /// What somebody wants to receive.
    pub enum Wants {
        Answer = "answer" => "Una respuesta corta",
        Analysis = "analysis" => "Un análisis por partes",
        Report = "report_draft" => "El borrador de un informe",
    }
}

fn answer() -> Wants {
    Wants::Answer
}

fn spanish() -> Str<2, 20> {
    Str::clip("es-CO")
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Question {
    /// The only case that it may read.
    #[serde(default)]
    pub case_id: Option<Identifier>,
    #[serde(default = "spanish")]
    pub locale: Str<2, 20>,
    pub purpose_code: Str<1, 200>,
    pub question: Str<1, 20_000>,
    #[serde(default = "answer")]
    pub requested_output: Wants,
}

impl Question {
    /// One that somebody writes on a page.
    pub fn new(words: &str, case: Option<Identifier>, wants: Wants) -> Result<Self> {
        Ok(Self {
            case_id: case,
            locale: spanish(),
            purpose_code: Str::clip("page"),
            question: Str::new(words).map_err(Error::internal)?,
            requested_output: wants,
        })
    }
}

impl Check for Question {
    fn check(&self) -> std::result::Result<(), Rule> {
        let spanish = matches!(&*self.locale, "es" | "es-CO");
        rule!(spanish, "AGENT_LOCALE_UNSUPPORTED", "locale");
        rule!(self.question.chars().any(char::is_alphabetic), "AGENT_QUESTION_EMPTY", "question");
        Ok(())
    }
}

choice! {
    #[derive(Default)]
    pub enum Status {
        Pending = "pending" => "En espera",
        Running = "running" => "Buscando la respuesta",
        Completed = "completed" => "Respondida",
        Insufficient = "insufficient_evidence" => "Sin respuesta en los registros",
        Blocked = "blocked" => "No se respondió",
        #[default]
        Failed = "failed" => "Falló",
    }
}

impl Status {
    pub const fn going(self) -> bool {
        matches!(self, Self::Pending | Self::Running)
    }
}

choice! {
    /// What a sentence is, so nobody takes a guess for a fact.
    pub enum Kind {
        Fact = "source_fact" => "Lo dice la fuente",
        Figure = "metric" => "Cifra",
        Inference = "inference" => "Interpretación",
        Limit = "limitation" => "Límite",
    }
}

/// One sentence of the answer, with the records that support it.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Claim {
    pub claim_id: String,
    pub claim_type: Kind,
    pub evidence_ids: Vec<String>,
    pub text: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Answer {
    pub agent_run_id: String,
    pub answer_markdown: Option<String>,
    pub caveats: Vec<String>,
    pub claims: Vec<Claim>,
    pub duration_ms: u64,
    #[serde(with = "rust_decimal::serde::str")]
    pub estimated_cost_usd: Decimal,
    pub evidence: Vec<Proof>,
    pub model: String,
    pub prompt_version: String,
    pub status: Status,
    pub tool_call_count: u64,
    pub unresolved_questions: Vec<String>,
}

/// A question as it stands now.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct State {
    pub agent_run_id: String,
    pub created_at: At,
    pub model: Option<String>,
    pub principal_id: String,
    pub prompt_version: Option<String>,
    pub request_hash: Hash,
    pub result: Option<Answer>,
    pub safe_error_code: Option<String>,
    pub status: Status,
    pub tenant_id: Option<String>,
    pub updated_at: At,
}

/// How a question ended.
#[derive(Default)]
pub struct Ending {
    pub status: Status,
    /// Why there is no answer, when there is none.
    pub reason: Option<String>,
    /// The model that answered.
    pub model: Option<String>,
    pub parts: Vec<Part>,
    /// The records that the parts cite, in the order of their numbers.
    pub records: Vec<Record>,
    pub caveats: Vec<String>,
    pub unresolved: Vec<String>,
    /// Whether what was read is made up.
    pub sample: bool,
}

impl Ending {
    /// One without an answer.
    fn without(status: Status, reason: &str) -> Self {
        Self { status, reason: Some(reason.into()), ..Self::default() }
    }
}

//! What an answer is made of, exactly as it is kept and saved in cases.

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_kit::{At, choice};

use super::{Context, Described};

choice! {
    /// Whether an answer was just read, kept from earlier today, or is all there is because the
    /// source failed.
    pub enum Delivery {
        Fetched = "fetched" => "Recién consultado",
        Reused = "reused" => "Leído antes el mismo día",
        Stale = "stale" => "Última copia disponible",
    }
}

choice! {
    /// Whether a group can be compared with the year before.
    pub enum Standing {
        Comparable = "comparable" => "Se puede comparar",
        NoBaseline = "missing_or_zero_baseline" => "Sin un valor anterior con qué comparar",
        MethodologyBreak = "methodology_break" => "La forma de medir cambió en 2022",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Department {
    pub code: String,
    pub name: String,
}

/// One group of one year, such as a crop in one state and cycle.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Row {
    pub kind: String,
    pub year: i32,
    pub records: u64,
    pub warnings: Vec<String>,
    /// Labels and figures of the question this row answers.
    #[serde(flatten)]
    pub values: Map<String, Value>,
}

impl Row {
    /// The label the source gives. `None` when the source left it empty.
    pub fn label(&self, dimension: &str) -> Option<&str> {
        self.values.get(dimension).and_then(Value::as_str)
    }

    /// A figure. `None` when it was withheld because some rows lack it.
    pub fn number(&self, name: &str) -> Option<Decimal> {
        let Value::Number(number) = self.values.get(name)? else { return None };
        let text = number.to_string();
        text.parse().ok().or_else(|| Decimal::from_scientific(&text).ok())
    }

    /// The figure as saved evidence writes it, with the decimals the answer carries.
    pub fn written(&self, name: &str) -> Option<String> {
        self.values.get(name).filter(|value| value.is_number()).map(ToString::to_string)
    }

    pub fn group(&self, dimensions: &[String]) -> Vec<Option<String>> {
        dimensions.iter().map(|name| self.label(name).map(str::to_owned)).collect()
    }
}

/// A group beside the same group one year earlier.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Comparison {
    pub metric: String,
    pub previous_year: i32,
    pub year: i32,
    pub previous: Option<f64>,
    pub current: Option<f64>,
    pub change_percent: Option<f64>,
    pub comparison_status: Standing,
    #[serde(flatten)]
    pub group: Map<String, Value>,
}

/// What was asked to the source for one year, and what proves its answer.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Receipt {
    pub dataset_id: String,
    pub source_url: String,
    pub query: Vec<(String, String)>,
    pub year: i32,
    pub group_count: usize,
    pub retrieved_at: String,
    pub body_sha256: String,
    pub size_bytes: usize,
    pub revision_id: String,
    pub manifest_sha256: String,
}

/// An answer as it is kept. Its digest never changes.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Record {
    pub schema_version: String,
    pub run_id: String,
    pub recipe: Described,
    pub department: Department,
    pub year: i32,
    pub rows: Vec<Row>,
    pub comparisons: Vec<Comparison>,
    pub evidence: Vec<Receipt>,
    pub coverage: String,
    pub empty_periods: Vec<i32>,
    pub scratch_removed: bool,
    pub created_at: String,
}

/// An answer as it is delivered now, with what the DANE says about the same years.
#[derive(Debug, Serialize)]
pub struct Answer {
    #[serde(flatten)]
    pub record: Record,
    pub cache_status: Delivery,
    pub served_at: At,
    /// Why the source could not be read, when this is an older copy.
    pub upstream_error: Option<String>,
    pub retained_result_sha256: String,
    pub territory_context: Context,
}

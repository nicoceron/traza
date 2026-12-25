//! Everything a report may show, read back from its parts.

use serde::de::DeserializeOwned;
use serde_json::{Map, Value};
use traza_cases::{
    assessment::Assessment,
    relationship::Relationship,
    renewal::RenewalReview,
    work::{Decision, Evidence, Qualification, ReviewCheck, Shortlist, Task},
};

use crate::issued::Field;

/// Only what the report includes. A covered part is simply not here, so it cannot reach the
/// page or the file.
#[derive(Default)]
pub struct Contents {
    pub scope: Map<String, Value>,
    pub decision: Option<Decision>,
    pub owner: Option<String>,
    pub note: Option<String>,
    pub checks: Option<Vec<ReviewCheck>>,
    pub tasks: Option<Vec<Task>>,
    pub deal: Option<Qualification>,
    pub suppliers: Option<Shortlist>,
    pub renewals: Option<Vec<RenewalReview>>,
    pub assessments: Option<Vec<Assessment>>,
    pub relations: Option<Vec<Relationship>>,
    pub evidence: Vec<Evidence>,
    /// Records of an earlier shape, drawn field by field.
    pub other: Vec<(String, Value)>,
}

impl Contents {
    pub fn of(fields: &[Field]) -> Self {
        let mut all = Self::default();
        for field in fields {
            if let Some(name) = field.field_id.strip_prefix("scope.") {
                all.scope.insert(name.into(), field.value.clone());
            } else if !all.typed(field) {
                all.other.push((field.label.clone(), field.value.clone()));
            }
        }
        all
    }

    fn typed(&mut self, field: &Field) -> bool {
        let value = &field.value;
        match field.field_id.as_str() {
            "decision" => put(&mut self.decision, value),
            "owner" => put(&mut self.owner, value),
            "note" => put(&mut self.note, value),
            "checks" => put(&mut self.checks, value),
            "tasks" => put(&mut self.tasks, value),
            "qualification" => put(&mut self.deal, value),
            "shortlist" => put(&mut self.suppliers, value),
            "renewal_reviews" => put(&mut self.renewals, value),
            "commercial_assessments" => put(&mut self.assessments, value),
            "relationship_assertions" => put(&mut self.relations, value),
            _ => {
                let mut item = None;
                let read = put(&mut item, value);
                self.evidence.extend(item);
                read
            }
        }
    }

    /// A text of the scope, when it is included and says something.
    pub fn scope(&self, name: &str) -> Option<&str> {
        self.scope.get(name)?.as_str().filter(|text| !text.trim().is_empty())
    }

    pub fn proof(&self, id: &str) -> Option<&Evidence> {
        self.evidence.iter().find(|item| item.evidence_id == *id)
    }

    /// Name of a piece of evidence. A covered one is only counted.
    pub fn named(&self, id: &str, covered: &str) -> String {
        self.proof(id).map_or_else(|| covered.to_owned(), Evidence::title)
    }
}

fn put<T: DeserializeOwned>(slot: &mut Option<T>, value: &Value) -> bool {
    *slot = serde_json::from_value(value.clone()).ok();
    slot.is_some()
}

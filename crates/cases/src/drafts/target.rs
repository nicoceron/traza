//! What a draft writes, and the shape its text must have.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_kit::{Check, Digest, Identifier, Rule, canonical, choice, digest, rule, unchecked};

use crate::work::Kind;

/// Largest text of one draft, in bytes of canonical JSON.
const BYTES: usize = 49_152;
const DEPTH: usize = 12;
/// Browsers read larger whole numbers with rounding.
const LARGEST_NUMBER: u64 = (1 << 53) - 1;

type Checked = std::result::Result<(), Rule>;

choice! {
    pub enum TargetKind { NewCase = "new_case" => "Caso nuevo", CaseRevision = "case_revision" => "Caso abierto" }
}

choice! {
    pub enum Shape { Workflow = "workflow" => "Análisis", CaseNote = "case_note" => "Nota" }
}

/// The exact thing a draft writes. One person has one draft for each.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Target {
    pub kind: TargetKind,
    pub form: Shape,
    #[serde(default)]
    pub case_id: Option<Identifier>,
    #[serde(default)]
    pub work_kind: Option<Kind>,
    /// Digest of what a new case starts from.
    #[serde(default)]
    pub selection_sha256: Option<Digest>,
}

impl Target {
    pub fn draft_id(&self) -> String {
        format!("draft-{}", &digest(self)[..40])
    }
}

impl Check for Target {
    fn check(&self) -> Checked {
        let has =
            (self.case_id.is_some(), self.work_kind.is_some(), self.selection_sha256.is_some());
        let expected = match (self.kind, self.form) {
            (TargetKind::CaseRevision, Shape::Workflow) => (true, false, false),
            (TargetKind::NewCase, Shape::Workflow) => (false, true, true),
            (TargetKind::NewCase, Shape::CaseNote) => (false, false, false),
            (TargetKind::CaseRevision, Shape::CaseNote) => {
                return Err(Rule::on("DRAFT_TARGET_INVALID", "target"));
            }
        };
        rule!(has == expected, "DRAFT_TARGET_INVALID", "target");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Save {
    pub target: Target,
    pub expected_version: i64,
    #[serde(default)]
    pub base_revision: Option<i64>,
    pub payload: Map<String, Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Discard {
    pub expected_version: i64,
}
unchecked!(Discard);

impl Check for Save {
    fn check(&self) -> Checked {
        self.target.check()?;
        self.payload.values().try_for_each(|value| plain(value, 1))?;
        rule!(canonical(&self.payload).len() <= BYTES, "DRAFT_TOO_LARGE", "payload");
        let based = self.base_revision.is_some_and(|base| base >= 1);
        let on_case = self.target.kind == TargetKind::CaseRevision;
        rule!(
            based == on_case && based == self.base_revision.is_some(),
            "DRAFT_BASE_REVISION_INVALID",
            "base_revision"
        );
        self.shape()
    }
}

impl Save {
    fn shape(&self) -> Checked {
        let payload = &self.payload;
        let short = |value: &Value| value.as_str().is_some_and(|text| text.chars().count() <= 300);
        let (known, whole) = match self.target.form {
            Shape::Workflow => (
                ["title", "content", "selection"].as_slice(),
                payload.get("content").is_some_and(Value::is_object),
            ),
            Shape::CaseNote => {
                (["title", "body"].as_slice(), payload.get("body").is_none_or(Value::is_string))
            }
        };
        rule!(
            whole
                && payload.keys().all(|key| known.contains(&key.as_str()))
                && payload.get("title").is_none_or(short),
            "DRAFT_PAYLOAD_SHAPE_INVALID",
            "payload"
        );
        let selection = payload.get("selection").filter(|value| !value.is_null());
        // A new case keeps what it starts from, so the draft still works after leaving the page.
        match (&self.target.selection_sha256, selection) {
            (None, None) => Ok(()),
            (None, Some(_)) => Err(Rule::on("DRAFT_PAYLOAD_SHAPE_INVALID", "payload")),
            (Some(expected), found) => {
                let kind = self.target.work_kind.map(Kind::as_str);
                let same = found.is_some_and(|found| {
                    found.is_object()
                        && found["kind"].as_str() == kind
                        && digest(found) == **expected
                });
                rule!(same, "DRAFT_SELECTION_MISMATCH", "payload");
                Ok(())
            }
        }
    }
}

/// Text, yes or no, whole numbers, lists and objects, not too deep.
fn plain(value: &Value, depth: usize) -> Checked {
    rule!(depth <= DEPTH, "DRAFT_PAYLOAD_TOO_DEEP", "payload");
    match value {
        Value::Null | Value::Bool(_) | Value::String(_) => Ok(()),
        Value::Number(number) => {
            rule!(!number.is_f64(), "DRAFT_PAYLOAD_TYPE_INVALID", "payload");
            let small = number.as_i64().is_some_and(|n| n.unsigned_abs() <= LARGEST_NUMBER);
            rule!(small, "DRAFT_PAYLOAD_NUMBER_INVALID", "payload");
            Ok(())
        }
        Value::Array(items) => items.iter().try_for_each(|item| plain(item, depth + 1)),
        Value::Object(items) => items.values().try_for_each(|item| plain(item, depth + 1)),
    }
}

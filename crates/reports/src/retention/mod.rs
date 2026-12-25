//! Removing the files of a report once the time to keep its case is over.
//!
//! A person first sees what would go and everything that prevents it. Ordering a removal needs
//! that exact plan. From then on nobody can open the report, and its files are erased one by
//! one, each with its own receipt, so an interrupted removal ends where it stopped. The case,
//! its versions and the history of who read the report stay.

pub mod api;
mod cases;
mod order;
mod plan;
mod removal;

pub use cases::{
    Amount, CaseReports, Family, Kept, MOST, Shelf, Standing, counts, of_case, removed, shelves,
};
pub use order::{operation, retire};
pub use plan::{plan, reviewed};
pub use removal::{FileReceipt, Outcome, Progress, finish, resume, status};

use serde::{Deserialize, Serialize};
use traza_cases::lifecycle::{Access, Lifecycle};
use traza_db::Event;
use traza_kit::{At, Digest, Identifier, Str, choice, unchecked};

use crate::issued::ReportFile;

choice! {
    /// What keeps the reports of a case.
    pub enum Blocker {
        Open = "CASE_ACCESS_NOT_RESTRICTED" => "El caso sigue abierto. Primero restringe quién lo puede abrir.",
        Undated = "RETENTION_DEADLINE_NOT_SET" => "El caso no tiene fecha hasta la que se conserva.",
        NotDue = "RETENTION_NOT_DUE" => "Todavía no termina el plazo del caso.",
        Held = "ACTIVE_HOLD" => "Hay una orden de conservar todo lo de este caso.",
    }
}

impl Blocker {
    /// Everything that keeps the reports of a case today, in the order someone would solve it.
    fn of(access: Access, until: Option<At>, held: bool, now: At) -> Vec<Self> {
        let date = match until {
            None => Some(Self::Undated),
            Some(until) if until > now => Some(Self::NotDue),
            Some(_) => None,
        };
        let open = (access != Access::Restricted).then_some(Self::Open);
        [open, date, held.then_some(Self::Held)].into_iter().flatten().collect()
    }

    fn all(case: &Lifecycle, now: At) -> Vec<Self> {
        Self::of(case.access, case.retain_until, case.held().next().is_some(), now)
    }
}

/// A report and the digests that tie it to its request, its version of the case and its files.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Member {
    pub report_id: Identifier,
    pub report_version: i64,
    pub report_state_sha256: Digest,
    pub request_sha256: Digest,
    pub case_revision: i64,
    pub work_sha256: Digest,
    pub derivative_sha256: Option<Digest>,
    pub parent_report_id: Option<Identifier>,
    pub artifacts: Vec<ReportFile>,
}

/// Exactly what would be removed today. Confirming quotes its digest, so nothing else can go.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub principal_id: Identifier,
    pub case_id: Identifier,
    pub selected_report_id: Identifier,
    pub lifecycle_version: i64,
    pub retain_until: Option<At>,
    pub family: Vec<Member>,
    pub shares_sha256: Digest,
    pub holds_sha256: Digest,
    pub artifact_count: usize,
    pub artifact_bytes: u64,
    pub parent_preserved: bool,
    pub blockers: Vec<Blocker>,
    pub sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Retire {
    pub plan_sha256: Digest,
    pub confirm_report_id: Identifier,
    pub reason: Reason,
}
unchecked!(Retire);

pub type Reason = Str<10, 1000>;

/// A removal that someone ordered. Nothing undoes it, not even opening the case again.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Removal {
    pub schema_version: String,
    pub plan: Plan,
    pub created_by: Identifier,
    pub created_at: At,
    pub key_sha256: Digest,
    pub request_sha256: Digest,
    pub reason: String,
    pub sha256: Digest,
}

fn event(kind: &str, case: &str) -> Event {
    Event::new(kind, "case:lifecycle", "case_lifecycle", case).reason("private_lifecycle")
}

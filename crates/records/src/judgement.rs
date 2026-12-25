//! What another person thinks of a noted value or of a declaration of owners.

use serde::{Deserialize, Serialize};
use traza_cases::{Cases, citation::ExtractionReview, independent};
use traza_db::Tx;
use traza_kit::{Check, Error, List, Result, Rule, choice, rule};

use crate::{
    document::Reason,
    link::{self, Link},
};

choice! {
    /// Whether other evidence of the case says the same.
    pub enum Corroboration {
        None = "not_corroborated" => "Sin contrastar",
        Agrees = "corroborated" => "Otra evidencia coincide",
        Contradicts = "contradicted" => "Otra evidencia lo contradice",
    }
}

/// A person's judgement about a noted value or a declaration of owners.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Judgement {
    pub expected_revision: i64,
    pub review: ExtractionReview,
    pub corroboration: Corroboration,
    #[serde(default)]
    pub links: List<Link, 10>,
    pub rationale: Reason,
}

impl Check for Judgement {
    fn check(&self) -> Result<(), Rule> {
        let supported = self.corroboration == Corroboration::None || !self.links.is_empty();
        rule!(supported, "CORROBORATION_EVIDENCE_REQUIRED", "links");
        Ok(())
    }
}

/// The rules every judgement shares. `noted_by` cannot accept their own work.
pub(crate) fn judge(
    tx: &Tx,
    cases: &Cases,
    case: &str,
    noted_by: &str,
    body: &Judgement,
    before: (ExtractionReview, Corroboration, &List<Link, 10>),
) -> Result<()> {
    if (body.review, body.corroboration, &body.links) == before {
        return Err(Error::invalid(
            "REVIEW_STATE_UNCHANGED",
            "Elige un resultado distinto del que ya tiene.",
        ));
    }
    let approves =
        body.review == ExtractionReview::Accepted || body.corroboration == Corroboration::Agrees;
    if approves && tx.principal_id()? == noted_by {
        return Err(independent());
    }
    link::check(tx, cases, case, &body.links)
}

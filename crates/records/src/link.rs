//! Points from a judgement to the evidence of the same case that supports it.

use serde::{Deserialize, Serialize};
use traza_cases::Cases;
use traza_db::Tx;
use traza_kit::{Digest, Error, Identifier, Kind, Result, choice, text::excerpt};

use crate::{
    chain,
    document::{self, Document, Quarantine},
    extraction::{self, Extraction},
    intake,
};

choice! {
    pub enum LinkKind {
        Evidence = "case_evidence" => "Evidencia del caso",
        Document = "document" => "Documento",
        Extraction = "extraction" => "Dato anotado",
        Submission = "submission" => "Entrega de la otra empresa",
    }
}

/// One piece of evidence, tied to its exact content.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Link {
    pub kind: LinkKind,
    pub reference_id: Identifier,
    pub reference_sha256: Digest,
}

impl Link {
    /// Text that a list of choices sends back.
    pub(crate) fn token(&self) -> String {
        format!("{}|{}|{}", self.kind, self.reference_id, self.reference_sha256)
    }

    pub(crate) fn parse(token: &str) -> Option<Self> {
        let mut parts = token.splitn(3, '|');
        Some(Self {
            kind: LinkKind::parse(parts.next()?)?,
            reference_id: Identifier::new(parts.next()?).ok()?,
            reference_sha256: Digest::new(parts.next()?).ok()?,
        })
    }
}

/// What a reference contains today, if it is still part of the case.
pub(crate) fn content(
    tx: &Tx,
    cases: &Cases,
    case: &str,
    kind: LinkKind,
    id: &str,
) -> Result<Option<Digest>> {
    match kind {
        LinkKind::Evidence => {
            let work = cases.get(tx, case, None)?;
            let found = work.evidence.iter().find(|item| *item.evidence_id == *id);
            Ok(found.map(|item| item.sha256.clone()))
        }
        LinkKind::Document => {
            let found = known(chain::load::<Document>(tx, id, None))?;
            let usable =
                |found: &Document| *found.case_id == *case && found.quarantine == Quarantine::Clean;
            Ok(found.filter(usable).map(|found| found.object.sha256))
        }
        LinkKind::Extraction => {
            let found = known(chain::load::<Extraction>(tx, id, None))?;
            Ok(found.filter(|found| *found.case_id == *case).map(|found| found.sha256))
        }
        LinkKind::Submission => tx.value(
            "SELECT sha256 FROM kyb_submission
             WHERE tenant_id = ? AND receipt_id = ? AND case_id = ?",
            (tx.tenant()?, id, case),
        ),
    }
}

fn known<T>(found: Result<T>) -> Result<Option<T>> {
    match found {
        Ok(value) => Ok(Some(value)),
        Err(error) if error.kind() == Kind::NotFound => Ok(None),
        Err(error) => Err(error),
    }
}

/// Fails unless every link points to the exact content of something in the case.
pub(crate) fn check(tx: &Tx, cases: &Cases, case: &str, links: &[Link]) -> Result<()> {
    for link in links {
        let found = content(tx, cases, case, link.kind, &link.reference_id)?;
        if found.as_ref() != Some(&link.reference_sha256) {
            return Err(Error::conflict(
                "CORROBORATION_LINK_INVALID",
                "Una de las evidencias cambió o no es de este caso. Elígela de nuevo.",
            ));
        }
    }
    Ok(())
}

/// Everything in a case that can support a judgement, with words that tell each one apart.
/// `except` leaves out the value being judged.
pub(crate) fn choices(
    tx: &Tx,
    cases: &Cases,
    case: &str,
    except: Option<&str>,
) -> Result<Vec<(Link, String)>> {
    let mut found = Vec::new();
    let mut add = |kind: LinkKind, id: &str, sha: &Digest, label: String| -> Result<()> {
        let reference_id = traza_cases::ident(id)?;
        let label = format!("{}, {label}", kind.label());
        found.push((Link { kind, reference_id, reference_sha256: sha.clone() }, label));
        Ok(())
    };
    for view in document::of_case(tx, case)? {
        let document = &view.document;
        // What the other company has not handed in yet is still theirs.
        let ours = document.request_id.is_none() || intake::submitted(tx, document)?;
        if ours && document.quarantine == Quarantine::Clean {
            add(
                LinkKind::Document,
                &document.document_id,
                &document.object.sha256,
                view.title().into(),
            )?;
        }
    }
    for view in extraction::of_case(tx, case)? {
        let extraction = &view.extraction;
        if except != Some(extraction.extraction_id.as_str()) {
            let value = view.value.as_deref().unwrap_or("dato eliminado");
            let label = format!("{} {}", extraction.label, excerpt(value, 60));
            add(LinkKind::Extraction, &extraction.extraction_id, &extraction.sha256, label)?;
        }
    }
    for item in cases.get(tx, case, None)?.evidence.iter() {
        add(LinkKind::Evidence, &item.evidence_id, &item.sha256, excerpt(&item.title(), 90))?;
    }
    let submissions = tx.all(
        "SELECT receipt_id, sha256, submitted_at FROM kyb_submission
         WHERE tenant_id = ? AND case_id = ? ORDER BY submitted_at DESC",
        (tx.tenant()?, case),
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, Digest>(1)?, row.get(2)?)),
    )?;
    for (receipt, sha, at) in submissions {
        add(LinkKind::Submission, &receipt, &sha, format!("del {}", traza_kit::time::moment(at)))?;
    }
    Ok(found)
}

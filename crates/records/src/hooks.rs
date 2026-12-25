//! What the documents of a case add to its other pages.
//!
//! The case was already opened by whoever asks, in the same transaction, so nothing here checks
//! the permission again.

use traza_cases::{
    Draft, Hook, citation,
    citation::{Bound, Citation, DocumentText, ExtractionReview, LocatorMethod, Resolved},
    folder::VISIBLE,
    policy::PolicyCheck,
    work::{Revision, Task, TaskStatus},
};
use traza_db::Tx;
use traza_kit::{At, Error, Result, canonical, digest, text::words};
use traza_web::{Caller, Finder, Hit};

use crate::{
    chain,
    document::{self, Document, page_key},
    extraction::{self, Extraction},
    place, proof,
    request::Status,
};

/// Documents, noted values and requests, as the rest of a case sees them.
pub struct Hooks;

impl Hook for Hooks {
    fn guard(&self, tx: &Tx, prior: Option<&Revision>, next: &Draft) -> Result<()> {
        prior.map_or(Ok(()), |prior| awaited(tx, prior, next))
    }

    fn document(&self, tx: &Tx, work: &Revision, text: &DocumentText) -> Option<Result<Resolved>> {
        Some(resolve(tx, work, text))
    }

    fn proof(&self, tx: &Tx, case: &str, rule: &PolicyCheck) -> Result<Option<At>> {
        proof::accepted(tx, case, rule)
    }

    fn quotes(&self, tx: &Tx, work: &Revision) -> Result<Vec<(DocumentText, String)>> {
        quotes(tx, work)
    }
}

/// A task that waits for the other company ends with the receipt of what it sent, and cannot be
/// dropped while the link still works.
fn awaited(tx: &Tx, prior: &Revision, next: &Draft) -> Result<()> {
    let requests = tx.all(
        "SELECT task_id, status, expires_at, receipt_id FROM kyb_request_state
         WHERE tenant_id = ? AND case_id = ?",
        (tx.tenant()?, &prior.case_id),
        |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, Status>(1)?,
                row.get::<_, At>(2)?,
                row.get::<_, Option<String>>(3)?,
            ))
        },
    )?;
    let find = |tasks: &[Task], id: &str| tasks.iter().find(|task| *task.task_id == *id).cloned();
    for (id, status, expires_at, receipt) in requests {
        let open = matches!(status, Status::Issued | Status::Opened) && expires_at > tx.now();
        let before = find(&prior.content.tasks, &id);
        let Some(task) = find(&next.content.tasks, &id) else {
            if before.is_some() && open {
                return Err(still_open());
            }
            continue;
        };
        if before.is_some_and(|before| before.status == task.status) {
            continue;
        }
        if task.status == TaskStatus::Cancelled && open {
            return Err(still_open());
        }
        let received = status == Status::Submitted
            && receipt.is_some_and(|receipt| task.receipt.contains(&receipt));
        if task.status == TaskStatus::Done && !received {
            return Err(Error::invalid(
                "KYB_TASK_SUBMISSION_RECEIPT_REQUIRED",
                "Esta tarea espera la respuesta de la otra empresa. Ciérrala desde la solicitud, en Documentos.",
            )
            .on("receipt"));
        }
    }
    Ok(())
}

fn still_open() -> Error {
    Error::conflict(
        "KYB_TASK_REQUEST_OPEN",
        "Hay una solicitud abierta para esta tarea. Anúlala en Documentos antes de quitarla.",
    )
}

/// Finds the exact words behind a citation, and fails when they are no longer the same.
fn resolve(tx: &Tx, work: &Revision, text: &DocumentText) -> Result<Resolved> {
    let current: Document = chain::load(tx, &text.document_id, None)?;
    let latest: Extraction = chain::load(tx, &text.extraction_id, None)?;
    if current.case_id != work.case_id || latest.case_id != work.case_id {
        return Err(citation::invalid());
    }
    current.released()?;
    let document: Document = chain::load(tx, &text.document_id, Some(text.document_revision))?;
    let cited: Extraction = chain::load(tx, &text.extraction_id, Some(text.extraction_revision))?;
    let view = extraction::view(tx, cited)?;
    let (Some(quote), Some(value)) = (view.quote, view.value) else {
        return Err(citation::invalid());
    };
    let item = view.extraction;
    let exact = item.document_id == text.document_id
        && document.sha256 == text.document_sha256
        && item.sha256 == text.extraction_sha256
        && item.locator.object_sha256 == document.object.sha256
        && document.released().is_ok();
    if !exact {
        return Err(citation::invalid());
    }
    // Checking the same file again leaves another version, but not another evidence.
    if current.object.sha256 != document.object.sha256 || latest.sha256 != item.sha256 {
        return Err(Error::conflict(
            "COMMERCIAL_EVIDENCE_CHANGED",
            "El dato citado cambió desde entonces. Cítalo de nuevo como está hoy.",
        ));
    }
    if matches!(item.review, ExtractionReview::Rejected | ExtractionReview::NeedsInformation) {
        return Err(Error::conflict(
            "COMMERCIAL_EVIDENCE_UNAVAILABLE",
            "Quien revisó ese dato no lo aceptó, así que no sirve como evidencia.",
        ));
    }
    if item.locator.method == LocatorMethod::Span && !in_place(tx, &item, &quote)? {
        return Err(citation::invalid());
    }
    Ok(Resolved {
        bound: Bound {
            selection: Citation::Document(text.clone()),
            provenance: item.provenance.into(),
            processing: item.processing.as_str().into(),
            source_identity: item.document_id.to_string(),
            source_revision: document.revision.to_string(),
            artifact_sha256: document.object.sha256,
            quote_sha256: item.locator.quote_sha256.clone(),
            locator: Some(item.locator),
            extraction_review: Some(item.review),
        },
        quote,
        value,
    })
}

/// Whether the page still says `quote` exactly where it was read.
fn in_place(tx: &Tx, item: &Extraction, quote: &str) -> Result<bool> {
    let place = &item.locator;
    let (Some(start), Some(end)) = (place.start, place.end) else { return Ok(false) };
    let page = document::content(tx, &item.document_id, "page", &page_key(place.page_number))?;
    Ok(page.is_some_and(|page| {
        place.page_text_sha256.as_deref() == Some(digest(&page).as_str())
            && place::span(&page, start, end) == Some(quote)
    }))
}

/// Every value that can be cited today, with words that tell each one apart. The ones another
/// person already checked come first, because only those can hold up a conclusion.
fn quotes(tx: &Tx, work: &Revision) -> Result<Vec<(DocumentText, String)>> {
    let documents = document::of_case(tx, &work.case_id)?;
    let mut found = Vec::new();
    for view in extraction::of_case(tx, &work.case_id)? {
        let item = view.extraction;
        let usable =
            matches!(item.review, ExtractionReview::Unreviewed | ExtractionReview::Accepted);
        let source = documents.iter().find(|one| {
            one.document.document_id == item.document_id && one.document.released().is_ok()
        });
        let (Some(source), Some(value), true) = (source, view.value, usable) else { continue };
        let checked = item.review == ExtractionReview::Accepted;
        let words = format!(
            "{value}{} ({}, página {} de {})",
            if checked { "" } else { ", sin revisar" },
            item.label,
            item.locator.page_number,
            source.title()
        );
        let text = DocumentText {
            extraction_id: item.extraction_id,
            extraction_revision: item.revision,
            extraction_sha256: item.sha256,
            document_id: source.document.document_id.clone(),
            document_revision: source.document.revision,
            document_sha256: source.document.sha256.clone(),
        };
        found.push((checked, (text, words)));
    }
    found.sort_by_key(|(checked, _)| !checked);
    Ok(found.into_iter().map(|(_, quote)| quote).collect())
}

/// Finds the documents of the workspace by their name. What the other company has not handed in
/// yet stays out, because it can still take it back.
pub(crate) struct ByName;

impl Finder for ByName {
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        let words = words(query);
        if words.is_empty() || !caller.can("case:read") {
            return Ok(Vec::new());
        }
        caller.read(|tx| {
            tx.all(
                &format!(
                    "SELECT c.case_id, c.title, s.document_id, n.text
                     FROM document_content n
                     JOIN document_state s ON s.tenant_id = n.tenant_id
                        AND s.document_id = n.document_id
                     JOIN cases_case c ON c.case_id = s.case_id AND c.tenant_id = s.tenant_id
                     WHERE n.tenant_id = ?1 AND n.kind = 'name'
                       AND s.quarantine NOT IN ('deletion_pending', 'deleted') AND {VISIBLE}
                       AND (s.request_id IS NULL OR EXISTS (
                            SELECT 1 FROM kyb_submission k, json_each(k.payload_json, '$.documents') d
                            WHERE k.tenant_id = s.tenant_id AND k.request_id = s.request_id
                              AND d.value ->> '$.document_id' = s.document_id))
                       AND NOT EXISTS (SELECT 1 FROM json_each(?2) w
                            WHERE instr(fold(n.text), w.value) = 0)
                     ORDER BY length(n.text), n.text, s.document_id LIMIT ?3"
                ),
                (tx.tenant()?, canonical(&words), limit as i64),
                |row| {
                    let (case, id): (String, String) = (row.get(0)?, row.get(2)?);
                    Ok(Hit {
                        group: "Documentos",
                        title: row.get(3)?,
                        detail: row.get(1)?,
                        href: format!("/cases/{case}/documentos/{id}"),
                    })
                },
            )
        })
    }
}

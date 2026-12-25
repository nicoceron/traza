//! What each step does to a file, and what it leaves written about it.

use traza_cases::digest_of;
use traza_db::Tx;
use traza_kit::{Digest, Result, digest};

use crate::{
    Records, chain,
    document::{
        self, Document, Quarantine, Reading, Scan, ScanOutcome, TextSummary, page_key, put_content,
    },
    inspect,
    intake::event,
    reader::{Failure, Piece},
    scan::{STRUCTURE_ONLY, Verdict},
    work::{Step, Turn, schedule, wait},
};

/// What a step found.
pub(crate) enum Done {
    Checked(Verdict),
    Read(Result<Vec<Piece>, Failure>),
    /// Whether the bytes were still there.
    Erased(Result<bool>),
}

pub(crate) fn checked(tx: &Tx, turn: &Turn, prior: &Document, verdict: Verdict) -> Result<()> {
    let released = prior.quarantine == Quarantine::Clean;
    let mut next = chain::next(tx, prior)?;
    let (outcome, engine, signature, reason, retry) = match verdict {
        Verdict::Clean { engine } => (ScanOutcome::Clean, engine, String::new(), "", false),
        Verdict::Infected { engine, signature } => {
            (ScanOutcome::Infected, engine, signature, "", false)
        }
        Verdict::Unavailable { code, retry } => {
            tracing::warn!(code, document = turn.id, "a file could not be checked");
            (ScanOutcome::Unavailable, String::new(), String::new(), code, retry)
        }
    };
    let retry = retry && turn.attempt < turn.step.attempts();
    let then = match outcome {
        ScanOutcome::Clean if !released && prior.media_type.readable() => Some(Step::Extract),
        ScanOutcome::Unavailable if retry || released => Some(Step::Scan),
        _ => None,
    };
    let scan = Scan {
        outcome,
        engine: engine.clone(),
        signature: signature.clone(),
        reason_code: reason.into(),
        attempt: turn.attempt,
        scanned_at: tx.now(),
    };
    match outcome {
        ScanOutcome::Clean => {
            next.quarantine = Quarantine::Clean;
            if !released && prior.media_type.readable() {
                next.extraction = TextSummary::new(Reading::Queued, "");
            } else if !released {
                next.extraction = TextSummary::new(Reading::NotApplicable, "IMAGE_NO_TEXT_LAYER");
            }
            next.scan = Some(scan);
            document::save(tx, &next)?;
        }
        ScanOutcome::Infected => {
            next.quarantine = Quarantine::Infected;
            next.extraction = TextSummary::new(Reading::Withdrawn, "DOCUMENT_INFECTED");
            next.scan = Some(scan);
            if !released {
                next.extraction = TextSummary::new(Reading::NotStarted, "");
            }
            document::save(tx, &next)?;
        }
        // A file that was already open for the team stays as it was until the antivirus answers.
        ScanOutcome::Unavailable if released => {}
        ScanOutcome::Unavailable => {
            next.quarantine = Quarantine::ScanUnavailable;
            next.scan = Some(scan);
            document::save(tx, &next)?;
        }
    }
    let minutes = if then == Some(Step::Scan) { wait(turn.attempt) } else { None };
    schedule(tx, &turn.id, then, minutes, then != Some(Step::Scan))?;
    tx.audit(
        event("document.scanned", "case:write", prior)
            .meta("outcome", outcome)
            .meta("engine", engine)
            .meta("signature", signature)
            .meta("reason_code", reason)
            .meta("attempt", turn.attempt),
    )?;
    Ok(())
}

pub(crate) fn read(
    tx: &Tx,
    turn: &Turn,
    prior: &Document,
    result: Result<Vec<Piece>, Failure>,
) -> Result<()> {
    let summary = match result {
        Err(failure) => TextSummary::new(Reading::Failed, failure.code),
        Ok(pages) => {
            tx.run(
                "DELETE FROM document_content
                 WHERE tenant_id = ? AND document_id = ? AND kind = 'page'",
                (tx.tenant()?, &turn.id),
            )?;
            let mut extraction = TextSummary::new(Reading::NoTextLayer, "");
            for (page, number) in pages.iter().zip(1_u32..) {
                put_content(tx, &turn.id, "page", &page_key(number), &page.text)?;
                extraction.pages_with_text += u32::from(!page.text.is_empty());
                if page.truncated {
                    extraction.truncated_pages.push(number);
                }
            }
            if extraction.pages_with_text > 0 {
                extraction.status = Reading::Completed;
            }
            extraction.page_count = u32::try_from(pages.len()).ok();
            extraction.pages_sha256 = Some(pages_digest(&pages)?);
            extraction.completed_at = Some(tx.now());
            extraction
        }
    };
    let mut next = chain::next(tx, prior)?;
    next.extraction = summary;
    let saved = document::save(tx, &next)?;
    schedule(tx, &turn.id, None, None, true)?;
    tx.audit(
        event("document.text_extracted", "case:write", &saved)
            .meta("status", saved.extraction.status)
            .meta("page_count", saved.extraction.page_count)
            .meta("reason_code", &saved.extraction.reason_code),
    )?;
    Ok(())
}

/// Digest of the number, text and completeness of every page.
fn pages_digest(pages: &[Piece]) -> Result<Digest> {
    let list: Vec<_> = pages.iter().zip(1_u32..).collect();
    digest_of(
        &list
            .iter()
            .map(|(page, number)| (number, digest(&page.text), page.truncated))
            .collect::<Vec<_>>(),
    )
}

pub(crate) fn erased(tx: &Tx, turn: &Turn, prior: &Document, present: bool) -> Result<()> {
    let mut next = chain::next(tx, prior)?;
    next.quarantine = Quarantine::Deleted;
    let receipt = next.deletion.as_mut().ok_or_else(<Document as chain::Chained>::damaged)?;
    receipt.object_deleted = true;
    receipt.object_deleted_at = Some(tx.now());
    let requested_by = receipt.requested_by.clone();
    let saved = document::save(tx, &next)?;
    schedule(tx, &turn.id, None, None, true)?;
    tx.audit(
        event("document.deleted", "case:lifecycle", &saved)
            .meta("object_sha256", &saved.object.sha256)
            .meta("object_was_present", present)
            .meta("requested_by", requested_by),
    )?;
    Ok(())
}

pub(crate) async fn perform(records: &Records, turn: &Turn) -> Done {
    let object = turn.object.clone();
    if turn.step == Step::Purge {
        return Done::Erased(records.disk(move |files| files.delete(&object)).await);
    }
    let bytes = records.disk(move |files| files.open(&object)).await;
    let bytes = match (bytes, turn.step) {
        (Ok(bytes), _) => bytes,
        (Err(error), step) => {
            tracing::error!(%error, document = turn.id, "a stored file could not be opened");
            let code = "STORED_OBJECT_UNAVAILABLE";
            return match step {
                Step::Scan => Done::Checked(Verdict::Unavailable { code, retry: true }),
                _ => Done::Read(Err(Failure { code, retry: true })),
            };
        }
    };
    if turn.step == Step::Extract {
        return Done::Read(records.reader.read(turn.media, &bytes).await);
    }
    if !inspect::is(turn.media, &bytes) {
        return Done::Checked(Verdict::Unavailable {
            code: "FILE_STRUCTURE_INVALID",
            retry: false,
        });
    }
    Done::Checked(match &records.antivirus {
        Some(antivirus) => antivirus.check(&bytes).await,
        None => Verdict::Clean { engine: STRUCTURE_ONLY.into() },
    })
}

//! How a file comes in, is opened and is removed.

use axum::body::Bytes;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_access::plan::{self, Measure};
use traza_cases::{folder, request_hash};
use traza_db::{Event, Key, Tx};
use traza_kit::{Error, Identifier, Result, canonical, sha256, unchecked};
use traza_web::{Caller, Shared, UploadField, axum};

use crate::{
    Records,
    chain::{self, unsealed},
    document::{
        self, CASE_LIMIT, Deletion, Document, DocumentView, Origin, Quarantine, Reading, Reason,
        RetentionBinding, SCHEMA, Source, TextSummary,
    },
    files::{Stored, key_part},
    inspect::{self, Media},
    receipt::{self, Resource},
    scan::STRUCTURE_ONLY,
    slug::Slug,
    work::{self, Step},
};

/// A file as it arrived, already recognised.
pub(crate) struct Incoming {
    pub name: String,
    pub media: Media,
    pub bytes: Bytes,
}

impl Incoming {
    pub fn new(field: &UploadField) -> Result<Self> {
        let (media, name) = inspect::accept(&field.file_name, &field.media_type, &field.bytes)?;
        Ok(Self { name, media, bytes: field.bytes.clone() })
    }
}

/// The case a file belongs to and whose word it is.
pub(crate) struct Place {
    pub case_id: Identifier,
    pub origin: Origin,
    pub provenance: Source,
    /// The request it answers and which of its documents it is.
    pub request: Option<(Identifier, Slug)>,
}

impl Place {
    /// Digest that ties an idempotency key to this exact file in this exact place.
    fn command(&self, file: &Incoming) -> String {
        let (sha, size, media) = (sha256(&file.bytes), file.bytes.len(), file.media);
        match &self.request {
            None => request_hash(
                "document.upload",
                &json!({"case_id": self.case_id, "provenance": self.provenance, "sha256": sha,
                    "size_bytes": size, "media_type": media}),
            ),
            Some((request, slot)) => request_hash(
                "portal.upload",
                &json!({"request_id": request, "requirement_key": slot, "sha256": sha,
                    "size_bytes": size, "media_type": media}),
            ),
        }
    }
}

/// Who brings a file: someone of the team, or the outside company through its link.
pub(crate) trait Bearer: Sync {
    /// Runs `work` in a transaction, after checking again that the bearer may still add files.
    fn within<T>(&self, work: impl FnOnce(&Tx, Place) -> Result<T>) -> Result<T>;

    /// Further conditions of a file that has not been received yet.
    fn admit(&self, _: &Tx, _: &Place, _: &Incoming) -> Result<()> {
        Ok(())
    }
}

/// Someone of the team, adding a file to a case.
pub(crate) struct Team<'a> {
    pub caller: &'a Caller,
    pub case_id: Identifier,
    pub provenance: Source,
}

impl Bearer for Team<'_> {
    fn within<T>(&self, work: impl FnOnce(&Tx, Place) -> Result<T>) -> Result<T> {
        self.caller.write(|tx| {
            tx.require("case:write")?;
            folder::visible(tx, &self.case_id)?;
            let place = Place {
                case_id: self.case_id.clone(),
                origin: Origin::Team,
                provenance: self.provenance,
                request: None,
            };
            work(tx, place)
        })
    }
}

/// The place a file will have, written down before its bytes so that a stop half way through
/// leaves nothing behind.
struct Reservation {
    upload_id: String,
    document_id: Identifier,
    object: Stored,
}

enum Start {
    Known(Box<DocumentView>),
    New(Reservation),
}

/// Receives a file once per key: its place, then its bytes, then its record.
pub(crate) async fn receive(
    app: &Shared,
    bearer: &impl Bearer,
    file: &Incoming,
    key: &Key,
) -> Result<DocumentView> {
    let records = app.get::<Records>();
    let start = bearer.within(|tx, place| {
        if let Some(view) = known(tx, key, &place.command(file))? {
            return Ok(Start::Known(Box::new(view)));
        }
        bearer.admit(tx, &place, file)?;
        reserve(tx, records, &place, file).map(Start::New)
    })?;
    let place = match start {
        Start::Known(view) => return Ok(*view),
        Start::New(reservation) => reservation,
    };
    let (object, bytes) = (place.object.clone(), file.bytes.clone());
    let kept = records.disk(move |files| files.put(&object, &bytes)).await.map_err(|error| {
        tracing::error!(%error, "a file could not be stored");
        Error::unavailable(
            "DOCUMENT_STORAGE_FAILED",
            "El archivo no se pudo guardar. No quedó registrado; vuelve a intentarlo.",
        )
    });
    let committed =
        kept.and_then(|()| bearer.within(|tx, where_to| commit(tx, &where_to, &place, file, key)));
    match committed {
        Ok((view, true)) => {
            work::soon(app, &view.document.tenant_id, &view.document.document_id);
            Ok(view)
        }
        // Someone else finished the same command first, or it failed. These bytes are extra.
        Ok((view, false)) => {
            work::forget(app, &place.upload_id, &place.object).await;
            Ok(view)
        }
        Err(error) => {
            work::forget(app, &place.upload_id, &place.object).await;
            Err(error)
        }
    }
}

fn known(tx: &Tx, key: &Key, request: &str) -> Result<Option<DocumentView>> {
    let Some(done) = receipt::find(tx, key.as_str(), request)? else { return Ok(None) };
    let version = chain::load(tx, &done.resource_id, Some(done.revision))?;
    document::view(tx, version).map(Some)
}

fn reserve(tx: &Tx, records: &Records, place: &Place, file: &Incoming) -> Result<Reservation> {
    let tenant = tx.tenant()?;
    let held = tx.count(
        "SELECT count(*) FROM document_state WHERE tenant_id = ? AND case_id = ?",
        (tenant, &place.case_id),
    )?;
    if held >= CASE_LIMIT {
        return Err(Error::too_large(
            "CASE_DOCUMENT_LIMIT",
            "Este caso ya tiene 200 documentos, que es el máximo.",
        ));
    }
    plan::admit(tx, Measure::Files, file.bytes.len() as i64).map_err(|full| {
        // An outside company does not know nor care about the plan of whoever asks for files.
        match place.origin {
            Origin::Team => full,
            _ => Error::too_large(
                "PORTAL_WITHOUT_ROOM",
                "Quien te pidió este archivo no puede recibir más por ahora. Avísale.",
            ),
        }
    })?;
    let document_id = traza_cases::ident(&tx.id("document"))?;
    let key = format!(
        "tenant-documents/{}/{}/{}.bin",
        key_part(tenant),
        key_part(&document_id),
        sha256(&file.bytes)
    );
    let object = records.files.locate(key, &file.bytes)?;
    let upload_id = tx.id("upload");
    tx.run(
        "INSERT INTO document_upload (upload_id, tenant_id, document_id, object_json, media_type,
            created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (&upload_id, tenant, &document_id, canonical(&object), file.media, tx.now()),
    )?;
    Ok(Reservation { upload_id, document_id, object })
}

/// Creates the first version. `false` when the same command had already created it.
fn commit(
    tx: &Tx,
    place: &Place,
    reserved: &Reservation,
    file: &Incoming,
    key: &Key,
) -> Result<(DocumentView, bool)> {
    let request = place.command(file);
    if let Some(view) = known(tx, key, &request)? {
        return Ok((view, false));
    }
    let (tenant, actor) = (tx.tenant()?, tx.principal_id()?);
    let work: Option<i64> = tx.value(
        "SELECT max(revision) FROM work_revision WHERE tenant_id = ? AND case_id = ?
         HAVING max(revision) IS NOT NULL",
        (tenant, &place.case_id),
    )?;
    let case_revision = work.ok_or_else(|| {
        Error::missing("WORK_NOT_FOUND", "Este caso todavía no tiene un trabajo guardado.")
    })?;
    tx.run_one(
        "DELETE FROM document_upload WHERE upload_id = ? AND lease_token IS NULL",
        [&reserved.upload_id],
        || Error::conflict("UPLOAD_RESERVATION_NOT_FOUND", "El envío tardó demasiado. Repítelo."),
    )?;
    let (request_id, requirement_key) = place.request.clone().unzip();
    let document = Document {
        schema_version: SCHEMA.into(),
        tenant_id: traza_cases::ident(tenant)?,
        document_id: reserved.document_id.clone(),
        revision: 1,
        case_id: place.case_id.clone(),
        case_revision,
        origin: place.origin,
        provenance: place.provenance,
        request_id,
        requirement_key,
        display_name_sha256: traza_cases::digest_of(&file.name)?,
        media_type: file.media,
        object: reserved.object.clone(),
        uploaded_by: actor.into(),
        uploaded_at: tx.now(),
        quarantine: Quarantine::Received,
        scan: None,
        extraction: TextSummary::new(Reading::NotStarted, ""),
        deletion: None,
        updated_by: actor.into(),
        updated_at: tx.now(),
        previous_sha256: None,
        sha256: unsealed()?,
    };
    let saved = document::save(tx, &document)?;
    document::put_content(tx, &saved.document_id, "name", "name", &file.name)?;
    work::schedule(tx, &saved.document_id, Some(Step::Scan), None, true)?;
    let left = (Resource::Document, saved.document_id.as_str(), saved.revision);
    receipt::keep(tx, key, &request, "document.upload", left)?;
    tx.audit(
        event("document.received", "case:write", &saved)
            .meta("object_sha256", &saved.object.sha256)
            .meta("size_bytes", saved.object.size_bytes)
            .meta("media_type", saved.media_type)
            .meta("origin", saved.origin)
            .meta("provenance", saved.provenance)
            .meta("request_id", &saved.request_id)
            .meta("quarantine", saved.quarantine),
    )?;
    Ok((document::view(tx, saved)?, true))
}

/// An event about a file, in the history of its case.
pub(crate) fn event(kind: &str, verb: &str, document: &Document) -> Event {
    Event::new(kind, verb, "case", &document.case_id)
        .reason("tenant_document")
        .meta("document_id", &document.document_id)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Rescan {
    pub expected_revision: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Delete {
    pub expected_revision: i64,
    pub reason: Reason,
    pub confirm_document_id: Identifier,
}
unchecked!(Rescan, Delete);

pub(crate) fn changed() -> Error {
    Error::conflict(
        "DOCUMENT_VERSION_CONFLICT",
        "El documento cambió mientras lo mirabas. Ábrelo de nuevo.",
    )
}

/// Asks to check a file again after the check failed.
pub(crate) fn rescan(tx: &Tx, id: &str, body: &Rescan, key: &Key) -> Result<DocumentView> {
    tx.require("case:write")?;
    let request = request_hash(&format!("document.rescan:{id}"), body);
    if let Some(view) = known(tx, key, &request)? {
        return Ok(view);
    }
    let prior = document::open_for(tx, id, "case:write")?;
    if prior.revision != body.expected_revision {
        return Err(changed());
    }
    if prior.quarantine != Quarantine::ScanUnavailable {
        return Err(Error::conflict(
            "DOCUMENT_RESCAN_INVALID",
            "Solo se puede repetir la revisión de un archivo que quedó sin revisar.",
        ));
    }
    let mut next = chain::next(tx, &prior)?;
    next.quarantine = Quarantine::Received;
    next.scan = None;
    let saved = document::save(tx, &next)?;
    work::schedule(tx, id, Some(Step::Scan), None, true)?;
    receipt::keep(tx, key, &request, "document.rescan", (Resource::Document, id, saved.revision))?;
    tx.audit(
        event("document.rescan_requested", "case:write", &saved).meta("revision", saved.revision),
    )?;
    document::view(tx, saved)
}

/// The file someone is about to download. Opening it leaves a trace, whatever happens next.
pub(crate) fn access(tx: &Tx, id: &str, antivirus: bool) -> Result<Document> {
    let document = document::open(tx, id)?;
    document::usable(tx, &document)?;
    if antivirus && unscanned(&document) {
        return Err(Error::conflict(
            "DOCUMENT_NOT_RELEASED",
            "El antivirus todavía está revisando este archivo. Vuelve a intentarlo en un momento.",
        ));
    }
    tx.audit(
        event("document.content_accessed", "case:read", &document)
            .meta("object_sha256", &document.object.sha256),
    )?;
    Ok(document)
}

/// Whether a file was released before this installation had an antivirus.
pub(crate) fn unscanned(document: &Document) -> bool {
    document.quarantine == Quarantine::Clean
        && document.scan.as_ref().is_some_and(|scan| scan.engine == STRUCTURE_ONLY)
}

pub(crate) fn on_hold(tx: &Tx, case: &str) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM lifecycle_hold WHERE tenant_id = ? AND case_id = ? AND released_at IS NULL",
        (tx.tenant()?, case),
    )
}

/// Removes a file at the request of someone who may.
pub(crate) fn delete(tx: &Tx, id: &str, body: &Delete, key: &Key) -> Result<DocumentView> {
    tx.require("case:lifecycle")?;
    let request = request_hash(&format!("document.delete:{id}"), body);
    if receipt::find(tx, key.as_str(), &request)?.is_some() {
        return document::view(tx, chain::load(tx, id, None)?);
    }
    if *body.confirm_document_id != *id {
        return Err(Error::invalid(
            "DOCUMENT_DELETE_CONFIRMATION",
            "Confirma exactamente el documento que quieres eliminar.",
        ));
    }
    let prior = document::open_for(tx, id, "case:lifecycle")?;
    if prior.revision != body.expected_revision {
        return Err(changed());
    }
    removable(tx, &prior)?;
    let saved = withdraw(tx, &prior, body.reason.clone(), None)?;
    let left = (Resource::Document, id, saved.revision);
    receipt::keep(tx, key, &request, "document.delete", left)?;
    let rows = saved.deletion.as_ref().map_or(0, |deletion| deletion.content_rows_removed);
    tx.audit(
        event("document.deletion_requested", "case:lifecycle", &saved)
            .meta("object_sha256", &saved.object.sha256)
            .meta("reason", &body.reason)
            .meta("content_rows_removed", rows),
    )?;
    document::view(tx, saved)
}

/// Says why a file cannot be removed, if it cannot.
pub(crate) fn removable(tx: &Tx, document: &Document) -> Result<()> {
    if document.quarantine.removed() {
        return Err(Error::conflict("DOCUMENT_DELETED", "Este documento ya se eliminó."));
    }
    if on_hold(tx, &document.case_id)? {
        return Err(Error::conflict(
            "DOCUMENT_HOLD_ACTIVE",
            "Hay una orden de conservar este caso. Mientras siga activa, sus documentos no se pueden eliminar.",
        ));
    }
    if document::submitted(tx, document)? {
        return Err(Error::conflict(
            "DOCUMENT_SUBMITTED",
            "La otra empresa ya entregó este documento. Solo se elimina cuando vence el plazo de conservación del caso.",
        ));
    }
    Ok(())
}

/// Removes the words of a file now and leaves its bytes for the next step.
pub(crate) fn withdraw(
    tx: &Tx,
    prior: &Document,
    reason: Reason,
    retention: Option<RetentionBinding>,
) -> Result<Document> {
    if prior.quarantine.removed() {
        return Ok(prior.clone());
    }
    let rows = tx.run(
        "DELETE FROM document_content WHERE tenant_id = ? AND document_id = ?",
        (tx.tenant()?, &prior.document_id),
    )?;
    let mut next = chain::next(tx, prior)?;
    next.quarantine = Quarantine::DeletionPending;
    next.extraction = TextSummary::new(Reading::Withdrawn, "DOCUMENT_DELETED");
    next.deletion = Some(Deletion {
        requested_by: tx.principal_id()?.into(),
        requested_at: tx.now(),
        reason,
        object_sha256: prior.object.sha256.clone(),
        object_size_bytes: prior.object.size_bytes,
        content_rows_removed: rows as i64,
        object_deleted: false,
        object_deleted_at: None,
        retention,
    });
    let saved = document::save(tx, &next)?;
    work::schedule(tx, &saved.document_id, Some(Step::Purge), None, true)?;
    Ok(saved)
}

/// Removes a file of a request that was never handed in.
pub(crate) fn withdraw_unsent(tx: &Tx, id: &str, reason: &str) -> Result<Document> {
    let prior: Document = chain::load(tx, id, None)?;
    if document::ours(tx, &prior)? {
        return Err(Error::conflict("DOCUMENT_SUBMITTED", "Ese documento ya se entregó."));
    }
    if prior.quarantine.removed() {
        return Ok(prior);
    }
    let saved = withdraw(tx, &prior, Reason::clip(reason), None)?;
    tx.audit(
        event("document.withdrawn", "case:write", &saved)
            .meta("request_id", &saved.request_id)
            .meta("reason", reason),
    )?;
    Ok(saved)
}

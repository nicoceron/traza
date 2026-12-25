//! Public purchase records saved as the starting point of a case.

use serde_json::json;
use traza_db::{Event, Key, Tx};
use traza_kit::{At, Error, Result, Str, canonical, digest};

use crate::{
    buyer::{OpportunityEvidence, SaveOpportunity, Snapshot},
    folder::{self, AddNote, Classification, CreateCase, Proof, ProofKind},
    named,
    work::{Evidence, EvidenceKind},
};

const PURPOSE: &str = "public_procurement_research";
const MAX_BYTES: usize = 1_048_576;

fn key_hash(key: &Key) -> String {
    digest(&json!({"operation": "save_opportunity/1", "key": key.as_str()}))
}

fn operation_hash(tx: &Tx, request: &str) -> Result<String> {
    Ok(digest(&json!({
        "request_sha256": request,
        "principal_id": tx.principal_id()?,
        "purpose_code": PURPOSE,
    })))
}

fn conflict() -> Error {
    Error::conflict("OPPORTUNITY_OPERATION_CONFLICT", "Esa clave ya se usó para otra selección.")
}

struct Row {
    case: String,
    request: String,
    operation: String,
    envelope: String,
    payload: String,
}

fn find(tx: &Tx, clause: &str, value: &str) -> Result<Option<Row>> {
    tx.one(
        &format!(
            "SELECT case_id, request_sha256, operation_sha256, envelope_sha256, payload_json
             FROM cases_opportunity_evidence WHERE tenant_id = ? AND {clause} = ?"
        ),
        (tx.tenant()?, value),
        |row| {
            Ok(Row {
                case: row.get(0)?,
                request: row.get(1)?,
                operation: row.get(2)?,
                envelope: row.get(3)?,
                payload: row.get(4)?,
            })
        },
    )
}

/// Reads a saved selection and checks that nobody altered it.
fn read(tx: &Tx, row: &Row) -> Result<OpportunityEvidence> {
    let version = folder::visible(tx, &row.case)?;
    let saved: Option<OpportunityEvidence> = serde_json::from_str(&row.payload).ok();
    saved
        .filter(|saved| {
            traza_kit::sha256(&row.payload) == row.envelope
                && saved.case_id == row.case
                && saved.case_version <= version
                && digest(&saved.intent) == row.request
        })
        .ok_or_else(|| {
            Error::integrity(
                "OPPORTUNITY_EVIDENCE_INTEGRITY",
                "La evidencia guardada de esta oportunidad no es válida.",
            )
        })
}

/// The selection a case started from.
pub fn of_case(tx: &Tx, case: &str) -> Result<OpportunityEvidence> {
    tx.require("case:read")?;
    folder::visible(tx, case)?;
    let row = find(tx, "case_id", case)?.ok_or_else(|| {
        Error::missing("OPPORTUNITY_NOT_FOUND", "Este caso no empezó desde una compra pública.")
    })?;
    read(tx, &row)
}

/// The result of a save that already ran with this key.
pub fn operation(tx: &Tx, key: &Key, request: &str) -> Result<OpportunityEvidence> {
    tx.require("case:read")?;
    let row = find(tx, "operation_key_hash", &key_hash(key))?.ok_or_else(|| {
        Error::missing("OPPORTUNITY_OPERATION_NOT_FOUND", "Ese guardado no quedó registrado.")
    })?;
    let saved = read(tx, &row)?;
    if row.request == request { Ok(saved) } else { Err(conflict()) }
}

/// Keeps the exact records a person chose, with what they plan to offer.
pub fn save(
    tx: &Tx,
    body: &SaveOpportunity,
    snapshot: &Snapshot,
    key: &Key,
) -> Result<OpportunityEvidence> {
    for permission in ["case:create", "case:read", "case:write"] {
        tx.require(permission)?;
    }
    let request = digest(body);
    let operation = operation_hash(tx, &request)?;
    if let Some(row) = find(tx, "operation_key_hash", &key_hash(key))? {
        let saved = read(tx, &row)?;
        let same = row.operation == operation && saved.snapshot == *snapshot;
        return if same { Ok(saved) } else { Err(conflict()) };
    }
    let chosen: Option<Vec<_>> = body.observation_ids.iter().map(|id| snapshot.row(id)).collect();
    let chosen = chosen.filter(|_| body.snapshot_id == snapshot.snapshot_id).ok_or_else(|| {
        Error::invalid(
            "OPPORTUNITY_SELECTION_INVALID",
            "Esa selección no pertenece a la búsqueda que tenías abierta.",
        )
    })?;
    let content = json!({"snapshot": snapshot, "intent": body});
    let evidence_sha256 = digest(&content);
    let folder = CreateCase {
        title: Str::clip(&*body.title),
        description: Some(Str::clip("Registros de contratación pública elegidos por una persona.")),
        purpose_code: PURPOSE.into(),
        classification: Classification::Sensitive,
    };
    let case = folder::create(tx, &folder, key, Some("opportunity/1"))?.summary.case_id;
    let observed = At::parse(&snapshot.observed_at);
    let wrote = [
        ("Qué ofreces", body.offering_kind.label()),
        ("Especificación", &*body.specification),
        ("Nota", &*body.note),
    ];
    let lines = wrote.iter().filter(|(_, text)| !text.is_empty());
    let lines: Vec<String> = lines.map(|(label, text)| format!("{label}: {text}")).collect();
    let note = AddNote {
        body: Str::clip(lines.join("\n")),
        evidence: chosen
            .iter()
            .map(|row| Proof {
                evidence_id: Str::clip(&row.observation_id),
                evidence_type: ProofKind::Manifest,
                object_id: snapshot.snapshot_id.clone(),
                source_revision_id: None,
                label: format!(
                    "{} / {} / {}",
                    snapshot.dataset_id, row.source_row_id, snapshot.source_revision
                ),
                access_class: "PUBLIC".into(),
                as_of: observed,
                uri: row.source_url.clone().or_else(|| Some(snapshot.source_url.clone())),
            })
            .collect(),
    };
    let note = folder::add_note(tx, &case, &note, key, Some("opportunity/1"))?;
    let subjects = chosen
        .iter()
        .map(|row| {
            folder::add_subject(
                tx,
                &case,
                &row.observation_id,
                &row.buyer_name,
                "Entidad que aparece en el registro público elegido.",
            )
        })
        .collect::<Result<Vec<_>>>()?;
    let saved = OpportunityEvidence {
        case_id: case.to_string(),
        tenant_id: tx.tenant()?.into(),
        case_version: folder::visible(tx, &case)?,
        snapshot: snapshot.clone(),
        intent: body.clone(),
        saved_at: tx.now().to_string(),
        evidence_sha256: evidence_sha256.clone(),
    };
    let payload = canonical(&saved);
    if payload.len() > MAX_BYTES {
        return Err(Error::invalid(
            "OPPORTUNITY_EVIDENCE_TOO_LARGE",
            "La selección es demasiado grande para guardarla. Elige menos registros.",
        ));
    }
    let bindings = json!({
        "note_sha256": digest(&note),
        "subjects": subjects
            .iter()
            .map(|subject| json!({"id": subject.case_subject_id, "sha256": digest(subject)}))
            .collect::<Vec<_>>(),
    });
    let envelope = digest(&saved);
    let audit = tx.audit(
        Event::new("case.opportunity.saved", "case:write", "case", &case)
            .reason(PURPOSE)
            .meta("operation_key_hash", key_hash(key))
            .meta("request_sha256", &request)
            .meta("operation_sha256", &operation)
            .meta("evidence_sha256", &evidence_sha256)
            .meta("envelope_sha256", &envelope)
            .meta("bindings_sha256", digest(&bindings)),
    )?;
    tx.run(
        "INSERT INTO cases_opportunity_evidence (case_id, tenant_id, operation_key_hash,
            request_sha256, operation_sha256, evidence_sha256, envelope_sha256, case_version,
            principal_id, purpose_code, saved_at, note_id, audit_event_id, bindings_json,
            payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            case.as_str(),
            tx.tenant()?,
            key_hash(key),
            request,
            operation,
            evidence_sha256,
            envelope,
            saved.case_version,
            tx.principal_id()?,
            PURPOSE,
            &saved.saved_at,
            note.note_id,
            audit,
            bindings.to_string(),
            payload,
        ),
    )?;
    named::project_purchases(tx, &saved)?;
    Ok(saved)
}

/// The saved selection as case evidence.
pub(crate) fn evidence(tx: &Tx, case: &str) -> Result<Evidence> {
    let saved = of_case(tx, case)?;
    let observed = At::parse(&saved.snapshot.observed_at)
        .ok_or_else(|| Error::internal("snapshot without a readable instant"))?;
    Evidence::new(
        EvidenceKind::Procurement,
        &saved.snapshot.snapshot_id,
        &saved.snapshot.source_revision,
        &saved,
        !saved.snapshot.truncated,
        observed,
    )
}

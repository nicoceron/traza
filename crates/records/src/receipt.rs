//! What each command did, so that repeating it finds its result instead of doing it twice.

use serde::{Deserialize, Serialize};
use traza_db::{Key, Tx};
use traza_kit::{Digest, Error, Identifier, Result, choice, digest};

choice! {
    pub enum Resource {
        Document = "document" => "Documento",
        Extraction = "extraction" => "Dato",
        Template = "kyb_template" => "Formulario",
        Request = "kyb_request" => "Solicitud",
        Ownership = "ownership" => "Dueños",
    }
}

/// The record a command left, and which version of it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Receipt {
    pub action: String,
    pub resource_type: Resource,
    pub resource_id: Identifier,
    pub revision: i64,
}

/// The result of this exact command, if it already ran.
pub(crate) fn find(tx: &Tx, key: &str, request: &str) -> Result<Option<Receipt>> {
    let row = tx.one(
        "SELECT actor_id, request_sha256, action, resource_type, resource_id, revision
         FROM document_operation WHERE tenant_id = ? AND key_hash = ?",
        (tx.tenant()?, digest(&key)),
        |row| {
            let resource: String = row.get(4)?;
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get(2)?,
                row.get(3)?,
                resource,
                row.get(5)?,
            ))
        },
    )?;
    let Some((actor, stored, action, resource_type, resource, revision)) = row else {
        return Ok(None);
    };
    if actor != tx.principal_id()? || stored != request {
        return Err(Error::conflict(
            "DOCUMENT_OPERATION_MISMATCH",
            "Esa clave ya se usó para otra solicitud.",
        ));
    }
    let resource_id = traza_cases::ident(&resource)?;
    Ok(Some(Receipt { action, resource_type, resource_id, revision }))
}

pub(crate) fn keep(
    tx: &Tx,
    key: &Key,
    request: &str,
    action: &str,
    (resource, id, revision): (Resource, &str, i64),
) -> Result<()> {
    tx.run(
        "INSERT INTO document_operation VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tx.tenant()?,
            digest(&key.as_str()),
            tx.principal_id()?,
            request,
            action,
            resource,
            id,
            revision,
        ),
    )?;
    Ok(())
}

/// The receipt of a command whose answer got lost on the way.
pub(crate) fn lookup(tx: &Tx, key: &str, request: &Digest) -> Result<Receipt> {
    find(tx, key, request)?.ok_or_else(|| {
        Error::missing("DOCUMENT_OPERATION_NOT_FOUND", "Esa operación todavía no se ha guardado.")
    })
}

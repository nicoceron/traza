//! Hands many cases to one person at once, always the exact versions someone reviewed.

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Event, Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Result, Rule, canonical, digest, rule,
};

use crate::{Cases, Draft, work::UpdateWork};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selected {
    pub case_id: Identifier,
    pub revision: i64,
    pub sha256: Digest,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AssignmentInput {
    pub target_owner: Identifier,
    pub items: List<Selected, 50>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ConfirmAssignment {
    pub target_owner: Identifier,
    pub items: List<Selected, 50>,
    pub preview_sha256: Digest,
}

fn ordered(items: &[Selected]) -> std::result::Result<(), Rule> {
    rule!(!items.is_empty(), "ASSIGNMENT_SELECTION_REQUIRED", "items");
    rule!(
        items.windows(2).all(|pair| pair[0].case_id < pair[1].case_id),
        "ASSIGNMENT_SORTED_UNIQUE_REQUIRED",
        "items"
    );
    Ok(())
}

impl Check for AssignmentInput {
    fn check(&self) -> std::result::Result<(), Rule> {
        ordered(&self.items)
    }
}

impl Check for ConfirmAssignment {
    fn check(&self) -> std::result::Result<(), Rule> {
        ordered(&self.items)
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PreviewItem {
    pub case_id: Identifier,
    pub revision: i64,
    pub sha256: Digest,
    pub title: String,
    pub owner: Identifier,
    pub decision: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AssignmentPreview {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub principal_id: Identifier,
    pub target_owner: Identifier,
    pub target_membership_sha256: Digest,
    pub items: List<PreviewItem, 50>,
    pub effect: String,
    pub sha256: Digest,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Assigned {
    pub case_id: Identifier,
    pub revision: i64,
    pub sha256: Digest,
    pub previous_revision: i64,
    pub previous_sha256: Digest,
    pub previous_owner: Identifier,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AssignmentReceipt {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub principal_id: Identifier,
    pub target_owner: Identifier,
    pub target_membership_sha256: Digest,
    pub operation_key_sha256: Digest,
    pub request_sha256: Digest,
    pub preview_sha256: Digest,
    pub items: List<Assigned, 50>,
    pub recorded_at: At,
    pub sha256: Digest,
}

fn invalid_receipt() -> Error {
    Error::integrity("ASSIGNMENT_RECEIPT_INVALID", "El registro de esa asignación no es válido.")
}

impl Cases {
    pub fn preview_assignment(
        &self,
        tx: &Tx,
        target: &Identifier,
        items: &[Selected],
    ) -> Result<AssignmentPreview> {
        tx.require("case:write")?;
        let (person, membership) = crate::member(tx, target)?;
        if !(person.can("case:read") && person.can("case:write")) {
            return Err(Error::forbidden(
                "PERMISSION_DENIED",
                "Esa persona no puede trabajar casos con su rol actual.",
            ));
        }
        let mut chosen = Vec::with_capacity(items.len());
        for item in items {
            let work = self.get(tx, &item.case_id, None).map_err(|error| {
                if error.is("WORK_NOT_FOUND") {
                    Error::invalid(
                        "ASSIGNMENT_WORKFLOW_REQUIRED",
                        "Uno de los casos elegidos todavía no tiene trabajo guardado.",
                    )
                } else {
                    error
                }
            })?;
            if work.revision != item.revision || work.sha256 != item.sha256 {
                return Err(Error::conflict(
                    "ASSIGNMENT_CASE_CHANGED",
                    "Uno de los casos cambió. Revisa la selección de nuevo.",
                ));
            }
            let mut draft = Draft::from(&work);
            draft.content.owner = target.clone();
            self.validate(tx, Some(&work), &draft)?;
            chosen.push(json!({
                "case_id": item.case_id,
                "revision": item.revision,
                "sha256": item.sha256,
                "title": work.title,
                "owner": work.content.owner,
                "decision": work.content.decision.disposition,
            }));
        }
        crate::seal(&json!({
            "schema_version": "case-assignment-preview/1",
            "tenant_id": tx.tenant()?,
            "principal_id": tx.principal_id()?,
            "target_owner": target,
            "target_membership_sha256": membership,
            "items": chosen,
            "effect": "owner_only_preserve_tasks_and_decision",
        }))
    }

    /// The receipt of an assignment that already ran with this key.
    pub fn assignment(
        &self,
        tx: &Tx,
        key: &Key,
        request: &str,
    ) -> Result<Option<AssignmentReceipt>> {
        tx.require("case:write")?;
        let row = tx.one(
            "SELECT principal_id, request_sha256, payload_sha256, payload_json
             FROM case_owner_assignment WHERE tenant_id = ? AND operation_key_sha256 = ?",
            (tx.tenant()?, digest(&key.as_str())),
            |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, String>(3)?,
                ))
            },
        )?;
        let Some((person, stored, sha, payload)) = row else { return Ok(None) };
        if person != tx.principal_id()? || stored != request {
            return Err(Error::conflict(
                "ASSIGNMENT_OPERATION_MISMATCH",
                "Esa clave ya se usó para otra asignación.",
            ));
        }
        traza_kit::canon::verify_sealed(&payload, "sha256", &sha).map_err(|_| invalid_receipt())?;
        serde_json::from_str(&payload).map(Some).map_err(|_| invalid_receipt())
    }

    pub fn assign(
        &self,
        tx: &Tx,
        body: &ConfirmAssignment,
        key: &Key,
    ) -> Result<AssignmentReceipt> {
        let request = assignment_request(body);
        if let Some(done) = self.assignment(tx, key, &request)? {
            return Ok(done);
        }
        let preview = self.preview_assignment(tx, &body.target_owner, &body.items)?;
        if preview.sha256 != body.preview_sha256 {
            return Err(Error::conflict(
                "ASSIGNMENT_PREVIEW_CHANGED",
                "Algo cambió desde que revisaste la asignación. Mírala de nuevo.",
            ));
        }
        let mut items = Vec::with_capacity(preview.items.len());
        for item in &preview.items {
            let mut content = self.get(tx, &item.case_id, None)?.content;
            content.owner = body.target_owner.clone();
            let update = UpdateWork { expected_revision: item.revision, content };
            let key = Key::new(format!(
                "owner-assignment:{}",
                digest(&json!([key.as_str(), item.case_id]))
            ))?;
            let work = self.update_as(tx, &item.case_id, &update, &key)?;
            items.push(json!({
                "case_id": item.case_id,
                "revision": work.revision,
                "sha256": work.sha256,
                "previous_revision": item.revision,
                "previous_sha256": item.sha256,
                "previous_owner": item.owner,
            }));
        }
        let receipt: AssignmentReceipt = crate::seal(&json!({
            "schema_version": "case-assignment-receipt/1",
            "tenant_id": tx.tenant()?,
            "principal_id": tx.principal_id()?,
            "target_owner": body.target_owner,
            "target_membership_sha256": preview.target_membership_sha256,
            "operation_key_sha256": digest(&key.as_str()),
            "request_sha256": request,
            "preview_sha256": preview.sha256,
            "items": items,
            "recorded_at": tx.now(),
        }))?;
        tx.run(
            "INSERT INTO case_owner_assignment VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tx.tenant()?,
                receipt.operation_key_sha256.as_str(),
                tx.principal_id()?,
                body.target_owner.as_str(),
                &request,
                preview.sha256.as_str(),
                receipt.sha256.as_str(),
                canonical(&receipt),
                tx.now(),
            ),
        )?;
        let cases: Vec<_> = receipt.items.iter().map(|item| &item.case_id).collect();
        tx.audit(
            Event::new("case.owner_bulk_assigned", "case:write", "case_collection", tx.tenant()?)
                .reason("explicit_exact_revision_assignment")
                .meta("receipt_sha256", &receipt.sha256)
                .meta("request_sha256", &request)
                .meta("target_owner", &body.target_owner)
                .meta("case_ids", cases),
        )?;
        Ok(receipt)
    }
}

pub fn assignment_request(body: &ConfirmAssignment) -> String {
    crate::request_hash("case_owner_assignment", body)
}

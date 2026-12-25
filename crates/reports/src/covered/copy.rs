//! Writes the data of a copy from the parts that stay, and from nothing else.

use serde_json::{Value, json};
use traza_db::{HashRef, Tx};
use traza_kit::{Error, List, Result};
use traza_web::App;

use super::{Choice, Preview, Receipt, damaged, preview, receipt};
use crate::{
    issued::{self, COVERED, Claim, Entry, Input, Reference, Section, Source},
    paper,
};

/// A copy that was asked for, next to the finished report it comes from.
pub struct Order {
    pub receipt: Receipt,
    source: Source,
}

pub fn order(tx: &Tx, app: &App, report: &str) -> Result<Order> {
    let receipt = receipt(tx, report)?;
    let parent = &receipt.parent;
    let version = Some(parent.report_version);
    let source = issued::source(tx, app, &parent.case_id, &parent.report_id, version)?;
    Ok(Order { receipt, source })
}

/// The data file of the copy. It fails when the original no longer gives what was confirmed.
pub fn input(order: &Order) -> Result<Input> {
    let receipt = &order.receipt;
    let choice = Choice {
        parent_version: receipt.parent.report_version,
        parent_input_sha256: receipt.parent.input_sha256.clone(),
        field_ids: List::new(receipt.field_ids.clone()).map_err(|_| damaged())?,
    };
    let preview = preview(&order.source, &choice)?;
    if preview.sha256 != receipt.preview_sha256 {
        return Err(damaged());
    }
    write(&preview, &receipt.report_id, Some(receipt.sha256.as_str()), &receipt.created_by)
}

/// What a copy would say, before anyone asks for it.
pub fn draft(preview: &Preview, person: &str) -> Result<Input> {
    write(preview, "borrador", None, person)
}

fn write(preview: &Preview, report: &str, receipt: Option<&str>, author: &str) -> Result<Input> {
    let parent = &preview.parent;
    let Value::Object(generated_for) = json!({
        "case_id": parent.case_id,
        "revision": parent.case_revision,
        "sha256": parent.work_sha256,
        "derivative_sha256": receipt,
        "title": "Extracto de un informe",
        "parent_report_id": parent.report_id,
        "parent_input_sha256": parent.input_sha256,
        "policy_sha256": preview.policy_sha256,
        "omitted_fields": preview.omitted_fields,
    }) else {
        return Err(Error::internal("copy binding must be an object"));
    };
    let entries = preview.fields.iter().map(|field| {
        Ok(Entry {
            label: field.label.clone(),
            text: format!("{}\n{}", field.context, paper::words::text(&field.value)),
            record: serde_json::to_value(field)?,
        })
    });
    Ok(Input {
        contract_version: "1.0".into(),
        report_id: report.into(),
        template_code: COVERED.into(),
        template_version: 1,
        template_hash: HashRef::new(paper::style()),
        generated_for,
        claims: vec![Claim {
            claim_id: "retained-selected-fields".into(),
            claim_type: "source_fact".into(),
            text: "Las partes que salen son iguales a las del informe original.".into(),
            evidence: vec![Reference {
                evidence_id: format!("work-{}", parent.work_sha256),
                evidence_type: "source_manifest".into(),
                object_id: format!("{}:{}", parent.case_id, parent.case_revision),
                source_revision_id: None,
                label: "Versión guardada del caso".into(),
                access_class: "TENANT_PRIVATE".into(),
                as_of: Some(parent.cutoff),
                uri: None,
            }],
            query_execution_id: None,
            verified: true,
            verification_codes: vec!["VERIFIED".into()],
        }],
        sections: vec![Section {
            title: "Partes que salen en esta copia".into(),
            classification: "selected_private_case_fields".into(),
            entries: entries.collect::<Result<_>>()?,
        }],
        caveats: preview.mandatory_caveats.clone(),
        source_revision_ids: Vec::new(),
        author: author.into(),
        reviewer: None,
        generated_at: parent.cutoff,
    })
}

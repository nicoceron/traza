//! The companies and public buyers each case names, so a case is found by name or NIT.
//!
//! These rows come from the newest version of a case and change with it. Cases saved before they
//! existed are read in the background. Nothing is decided with them.

use traza_db::Tx;
use traza_kit::{Result, choice, nit};

use crate::{
    buyer::OpportunityEvidence,
    work::{Evidence, EvidenceKind, Revision},
};

choice! {
    pub enum Part {
        Company = "company" => "Empresa",
        Buyer = "buyer" => "Entidad compradora",
    }
}

struct Named {
    evidence: String,
    part: Part,
    identity: String,
    name: String,
    nit: Option<String>,
}

/// Names of payload fields that hold a complete NIT, in the order they are trusted.
const NIT_FIELDS: [&str; 4] = ["tax_id", "nit", "nit_base", "identifier"];

/// The complete NIT a directory record brings. Masked numbers are not one.
pub fn tax_id(item: &Evidence) -> Option<String> {
    let fields = NIT_FIELDS.iter().filter_map(|field| item.text(field));
    fields.filter_map(nit::parse).map(|nit| nit.base).next()
}

fn buyers(evidence: &str, saved: &OpportunityEvidence) -> Vec<Named> {
    let rows = saved.chosen().map(|row| Named {
        evidence: evidence.into(),
        part: Part::Buyer,
        identity: row.observation_id.clone(),
        name: row.buyer_name.clone(),
        nit: row.buyer_identifier.as_deref().and_then(nit::parse).map(|nit| nit.base),
    });
    rows.collect()
}

fn in_evidence(item: &Evidence) -> Vec<Named> {
    match item.kind {
        EvidenceKind::Directory => vec![Named {
            evidence: item.evidence_id.to_string(),
            part: Part::Company,
            identity: item.source_identity.to_string(),
            name: item.title(),
            nit: tax_id(item),
        }],
        EvidenceKind::Procurement => OpportunityEvidence::read(item)
            .map_or_else(|_| Vec::new(), |saved| buyers(&item.evidence_id, &saved)),
        _ => Vec::new(),
    }
}

fn replace(tx: &Tx, tenant: &str, case: &str, revision: i64, named: Vec<Named>) -> Result<()> {
    tx.run("DELETE FROM work_company WHERE tenant_id = ? AND case_id = ?", (tenant, case))?;
    for one in named {
        tx.run(
            "INSERT OR IGNORE INTO work_company VALUES (?, ?, ?, ?, ?, ?, ?)",
            (tenant, case, one.evidence, one.part, one.identity, one.name, one.nit),
        )?;
    }
    tx.run(
        "INSERT INTO work_company_version VALUES (?1, ?2, ?3)
         ON CONFLICT(tenant_id, case_id) DO UPDATE SET revision = ?3",
        (tenant, case, revision),
    )?;
    Ok(())
}

/// Reads a version that was just saved.
pub(crate) fn project(tx: &Tx, work: &Revision) -> Result<()> {
    let named = work.evidence.iter().flat_map(in_evidence).collect();
    replace(tx, &work.tenant_id, &work.case_id, work.revision, named)
}

/// Reads purchases saved in a case whose work has not started.
pub(crate) fn project_purchases(tx: &Tx, saved: &OpportunityEvidence) -> Result<()> {
    let named = buyers(&saved.snapshot.snapshot_id, saved);
    replace(tx, &saved.tenant_id, &saved.case_id, 0, named)
}

/// Reads up to `limit` cases that were saved before these rows existed. True when more remain.
pub(crate) fn backfill(tx: &Tx, limit: i64) -> Result<bool> {
    tx.require("internal:review_queue_backfill")?;
    let pending = tx.all(
        "SELECT w.tenant_id, w.case_id, w.revision, w.payload_json FROM work_revision w
         WHERE w.revision = (SELECT max(v.revision) FROM work_revision v
                WHERE v.tenant_id = w.tenant_id AND v.case_id = w.case_id)
           AND NOT EXISTS (SELECT 1 FROM work_company_version n WHERE n.tenant_id = w.tenant_id
                AND n.case_id = w.case_id AND n.revision = w.revision)
         UNION ALL
         SELECT e.tenant_id, e.case_id, 0, e.payload_json FROM cases_opportunity_evidence e
         WHERE NOT EXISTS (SELECT 1 FROM work_company_version n
                WHERE n.tenant_id = e.tenant_id AND n.case_id = e.case_id)
           AND NOT EXISTS (SELECT 1 FROM work_revision w
                WHERE w.tenant_id = e.tenant_id AND w.case_id = e.case_id)
         LIMIT ?",
        [limit],
        |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, i64>(2)?,
                row.get::<_, String>(3)?,
            ))
        },
    )?;
    let more = pending.len() as i64 == limit;
    for (tenant, case, revision, payload) in pending {
        let named = if revision == 0 {
            serde_json::from_str::<OpportunityEvidence>(&payload)
                .map(|saved| buyers(&saved.snapshot.snapshot_id, &saved))
        } else {
            serde_json::from_str::<Revision>(&payload)
                .map(|work| work.evidence.iter().flat_map(in_evidence).collect())
        };
        // A damaged version is reported where it is opened. Here it must not stop the others.
        let named = named.unwrap_or_else(|error| {
            tracing::warn!(%error, case, "version left out of the search by company");
            Vec::new()
        });
        replace(tx, &tenant, &case, revision, named)?;
    }
    Ok(more)
}

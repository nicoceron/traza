//! The companies and public buyers each case names, so a case is found by name or NIT.
//!
//! These rows come from the newest version of a case and change with it. Cases saved before they
//! existed are read in the background. Nothing is decided with them.

use traza_db::Tx;
use traza_kit::{
    Result, canonical, choice, nit,
    text::{fold, words},
};

use crate::{
    buyer::OpportunityEvidence,
    directory,
    folder::VISIBLE,
    resemblance::{ALIKE, core, likeness},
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
    ending: Option<String>,
}

fn buyers(evidence: &str, saved: &OpportunityEvidence) -> Vec<Named> {
    let rows = saved.chosen().map(|row| Named {
        evidence: evidence.into(),
        part: Part::Buyer,
        identity: row.observation_id.clone(),
        name: row.buyer_name.clone(),
        nit: row.buyer_identifier.as_deref().and_then(nit::parse).map(|nit| nit.base),
        ending: None,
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
            nit: directory::tax_id(item),
            ending: directory::ending(item),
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
            "INSERT OR IGNORE INTO work_company VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (tenant, case, one.evidence, one.part, one.identity, one.name, one.nit, one.ending),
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

/// Whether some case of the workspace has not been read yet.
pub(crate) fn pending(tx: &Tx) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM work_revision w WHERE w.tenant_id = ?1
           AND w.revision = (SELECT max(v.revision) FROM work_revision v
                WHERE v.tenant_id = w.tenant_id AND v.case_id = w.case_id)
           AND NOT EXISTS (SELECT 1 FROM work_company_version n WHERE n.tenant_id = w.tenant_id
                AND n.case_id = w.case_id AND n.revision = w.revision)",
        [tx.tenant()?],
    )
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

/// A company record kept in some case.
pub struct Mention {
    pub case: String,
    pub title: String,
    pub evidence: String,
    pub name: String,
    pub nit: Option<String>,
    pub ending: Option<String>,
}

/// Cases about companies with these numbers, as number and case. Cases saved without the whole
/// number are found by the identifier of the company, with [`crate::cases_about`].
pub fn cases_of(tx: &Tx, nits: &[String]) -> Result<Vec<(String, String)>> {
    tx.all(
        &format!(
            "SELECT DISTINCT n.nit, n.case_id FROM work_company n
             JOIN cases_case c ON c.tenant_id = n.tenant_id AND c.case_id = n.case_id
             WHERE n.tenant_id = ?1 AND n.part = 'company' AND {VISIBLE}
               AND n.nit IN (SELECT value FROM json_each(?2))"
        ),
        (tx.tenant()?, canonical(&nits)),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
}

/// Records looked at when searching for the same company.
const POOL: i64 = 5000;

/// Records of other companies that may be the one in `item`: the same NIT first and then the
/// names that look alike. With a query, the records that carry that NIT or those words.
pub(crate) fn others(tx: &Tx, item: &Evidence, query: &str) -> Result<Vec<Mention>> {
    tx.require("case:read")?;
    let sql = format!(
        "SELECT n.case_id, c.title, n.evidence_id, n.name, n.nit, n.ending, max(c.updated_at)
         FROM work_company n JOIN cases_case c ON c.case_id = n.case_id
         WHERE n.tenant_id = ?1 AND {VISIBLE} AND n.part = 'company' AND n.source_identity <> ?2
         GROUP BY n.source_identity ORDER BY 7 DESC LIMIT ?3"
    );
    let pool = tx.all(&sql, (tx.tenant()?, item.source_identity.as_str(), POOL), |row| {
        Ok(Mention {
            case: row.get(0)?,
            title: row.get(1)?,
            evidence: row.get(2)?,
            name: row.get(3)?,
            nit: row.get(4)?,
            ending: row.get(5)?,
        })
    })?;
    let (number, terms) = (nit::parse(query).map(|nit| nit.base), words(query));
    let (own, name) = (directory::tax_id(item), core(&item.title()));
    let score = |one: &Mention| {
        if query.trim().is_empty() {
            let same = own.is_some() && own == one.nit;
            return if same { 2.0 } else { likeness(&name, &core(&one.name)) };
        }
        let written = fold(&one.name);
        let named = !terms.is_empty() && terms.iter().all(|term| written.contains(term.as_str()));
        if named || number.is_some() && number == one.nit { 1.0 } else { 0.0 }
    };
    let mut found: Vec<(f64, Mention)> = pool.into_iter().map(|one| (score(&one), one)).collect();
    found.retain(|(score, _)| *score >= ALIKE);
    found.sort_by(|a, b| b.0.total_cmp(&a.0));
    Ok(found.into_iter().take(20).map(|(_, one)| one).collect())
}

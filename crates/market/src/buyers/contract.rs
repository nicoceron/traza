//! Reads one saved contract again to confirm that it is still published the same way.

use serde::Serialize;
use traza_cases::{
    buyer::Phase,
    renewal::{ContractIdentity, Revalidation, SourceAnswer},
};
use traza_kit::{At, Digest, Error, Result, digest};
use traza_net::{
    Evidence, Lake,
    lake::{Term, any, eq},
};
use traza_source::capability;
use traza_web::App;

use super::records;
use crate::portal::{self, Publication, publication};

const DATASET: &str = Phase::Contracts.dataset();

/// The contract as published now. Nothing stored counts: the point is to look again.
pub async fn revalidate(app: &App, identity: &ContractIdentity) -> Result<Revalidation> {
    capability::require(app, capability::BUYERS)?;
    let proof = read(app.get::<Lake>(), identity)
        .await
        .map_err(|error| portal::renamed(error, "BUYER_DISCOVERY_DISABLED", "BUYER"))?;
    capability::require(app, capability::BUYERS)?;
    Ok(proof)
}

async fn read(lake: &Lake, identity: &ContractIdentity) -> Result<Revalidation> {
    let looked = At::now();
    let before = publication(lake, DATASET, 0).await?;
    let fields = records::fields(Phase::Contracts);
    fields.verify(&before)?;
    let dated = before.has(":updated_at");
    let row_id = if before.has(":id") { ":id" } else { "id_contrato" };
    let mut select = fields.select(Phase::Contracts, &before);
    if dated {
        select = select.field(Term::Column(":updated_at".into()), "source_updated_at");
    }
    let select = select
        .filter(any([
            eq(row_id, identity.source_row_id.as_str()),
            eq("id_contrato", identity.record_id.as_str()),
        ]))
        .asc("source_row_id")
        .limit(2)
        .fresh(0);
    let answer = lake.select(&select).await?;
    let looked_again = At::now();
    let after = publication(lake, DATASET, 0).await?;
    if !after.same(&before) {
        return Err(Error::unavailable(
            "BUYER_SOURCE_CHANGED",
            "SECOP II cambió mientras se revisaba el contrato. Intenta de nuevo.",
        ));
    }
    let unresolved = || {
        Error::unavailable(
            "BUYER_CONTRACT_IDENTITY_UNRESOLVED",
            "El contrato ya no aparece publicado igual que cuando lo guardaste.",
        )
    };
    let [row] = &answer.rows[..] else { return Err(unresolved()) };
    let (row, _) = records::observation(DATASET, row)?;
    if ContractIdentity::of(&row).as_ref() != Some(identity) {
        return Err(unresolved());
    }
    let updated = answer.rows[0].text("source_updated_at").map(str::to_owned);
    let known = before.updated_at.map(|at| at.to_string());
    let metadata = |publication: &Publication, at: At| {
        let url = format!("https://{}/api/views/{DATASET}.json", traza_net::lake::PORTAL);
        source_answer(url, at, &(&publication.revision, &publication.columns))
    };
    Revalidation {
        schema_version: "contract-revalidation/1".into(),
        proof_id: String::new(),
        dataset_id: DATASET.into(),
        identity: identity.clone(),
        row_sha256: named(&digest(&row))?,
        row,
        source_updated_at: updated.or(known).unwrap_or_default(),
        source_revision: before.revision.clone(),
        schema_sha256: named(&fields.shape())?,
        query_sha256: named(&digest(&select.soql()))?,
        responses: vec![
            metadata(&before, looked)?,
            rows_answer(&answer.evidence, &answer.rows)?,
            metadata(&after, looked_again)?,
        ],
    }
    .seal()
}

fn named(text: &str) -> Result<Digest> {
    Digest::new(text).map_err(Error::internal)
}

fn rows_answer(evidence: &Evidence, rows: &[traza_net::Rec]) -> Result<SourceAnswer> {
    source_answer(evidence.url.clone(), evidence.fetched_at, &rows)
}

/// What was read and kept from one address: the digest and size of exactly that.
fn source_answer(url: String, at: At, body: &impl Serialize) -> Result<SourceAnswer> {
    let (sha256, size_bytes) = portal::kept(body);
    Ok(SourceAnswer {
        url,
        status: 200,
        retrieved_at: at.to_string(),
        body_sha256: named(&sha256)?,
        size_bytes,
    })
}

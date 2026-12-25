//! Comparing two records and recording what a person concluded.

use serde_json::json;
use traza_db::{Event, Key, Tx, sealed};
use traza_kit::{Error, Result, digest};

use super::{
    CreateMapping, Mapping, Observation, Pointer, Reason, ReplaceObservations, ReviewMapping,
    Status, Verdict, company, mapping_id,
};
use crate::{Cases, directory, drafts};

/// Largest stored version, both records included.
const MAX_BYTES: usize = 262_144;

fn changed() -> Error {
    Error::conflict(
        "IDENTITY_OBSERVATION_STALE",
        "Uno de los registros cambió o quedó incompleto. Compáralos de nuevo con lo que hay ahora.",
    )
}

/// What the next version says.
struct Next {
    subject: Observation,
    source: Observation,
    purpose: Reason,
    status: Status,
    rationale: Reason,
}

impl Cases {
    /// The record a pointer names, if it is exact, sourced and still current.
    fn observe(&self, tx: &Tx, pointer: &Pointer, subject: bool) -> Result<Observation> {
        let work = self.get(tx, &pointer.case_id, Some(pointer.work_revision))?;
        if work.sha256 != pointer.work_sha256 {
            return Err(Error::conflict(
                "IDENTITY_WORK_HASH_MISMATCH",
                "Esa versión del caso no es la que elegiste.",
            ));
        }
        let evidence = work
            .evidence(&pointer.evidence_id)
            .filter(|item| item.sha256 == pointer.evidence_sha256)
            .ok_or_else(|| {
                Error::conflict(
                    "IDENTITY_EVIDENCE_MISMATCH",
                    "Ese registro no es el que está guardado en el caso.",
                )
            })?;
        if subject && company(&work).is_none() {
            return Err(Error::invalid(
                "IDENTITY_SUBJECT_INVALID",
                "Compara desde el caso de una contraparte que tenga una sola empresa.",
            ));
        }
        directory::provenance(evidence)?;
        let seen = Observation { pointer: pointer.clone(), evidence: evidence.clone() };
        if self.still_there(tx, &seen)? { Ok(seen) } else { Err(changed()) }
    }

    fn pair(&self, tx: &Tx, subject: &Pointer, source: &Pointer) -> Result<[Observation; 2]> {
        let pair = [self.observe(tx, subject, true)?, self.observe(tx, source, false)?];
        if pair[0].evidence == pair[1].evidence {
            return Err(Error::invalid(
                "IDENTITY_DISTINCT_OBSERVATIONS_REQUIRED",
                "Los dos casos tienen el mismo registro del directorio. No hay nada que comparar.",
            ));
        }
        Ok(pair)
    }

    /// Leaves two records for someone to decide whether they are the same company.
    pub fn create_mapping(&self, tx: &Tx, body: &CreateMapping, key: &Key) -> Result<Mapping> {
        tx.require("case:write")?;
        let request = crate::request_hash("create", body);
        if let Some(done) = self.answered(tx, key.as_str(), &request)? {
            return Ok(done);
        }
        let [subject, source] = self.pair(tx, &body.subject, &body.source)?;
        let next = Next {
            subject,
            source,
            purpose: body.purpose.clone(),
            status: Status::Unresolved,
            rationale: body.rationale.clone(),
        };
        self.save_mapping(tx, None, next, key, &request)
    }

    /// Compares again with what the two cases hold now. The earlier conclusion stops counting.
    pub fn replace_observations(
        &self,
        tx: &Tx,
        id: &str,
        body: &ReplaceObservations,
        key: &Key,
    ) -> Result<Mapping> {
        tx.require("case:write")?;
        let request = crate::request_hash(&format!("replace:{id}"), body);
        if let Some(done) = self.answered(tx, key.as_str(), &request)? {
            return Ok(done);
        }
        let prior = self.expected(tx, id, body.expected_revision, &body.expected_sha256)?;
        let [subject, source] = self.pair(tx, &body.subject, &body.source)?;
        let same = subject.pointer.case_id == prior.subject.pointer.case_id
            && subject.evidence.source_identity == prior.subject.evidence.source_identity
            && source.evidence.source_identity == prior.source.evidence.source_identity;
        if !same {
            return Err(Error::invalid(
                "IDENTITY_MAPPING_SCOPE_INVALID",
                "Son otros registros. Compáralos aparte.",
            ));
        }
        let next = Next {
            subject,
            source,
            purpose: body.purpose.clone(),
            status: Status::Unresolved,
            rationale: body.rationale.clone(),
        };
        self.save_mapping(tx, Some(&prior), next, key, &request)
    }

    /// Records what a reviewer concluded.
    pub fn review_mapping(
        &self,
        tx: &Tx,
        id: &str,
        body: &ReviewMapping,
        key: &Key,
    ) -> Result<Mapping> {
        tx.require("identity:review")?;
        let request = crate::request_hash(&format!("review:{id}"), body);
        if let Some(done) = self.answered(tx, key.as_str(), &request)? {
            return Ok(done);
        }
        let prior = self.expected(tx, id, body.expected_revision, &body.expected_sha256)?;
        let whole = prior.subject.evidence.complete && prior.source.evidence.complete;
        if body.decision == Verdict::Accepted
            && !(whole
                && self.still_there(tx, &prior.subject)?
                && self.still_there(tx, &prior.source)?)
        {
            return Err(changed());
        }
        let next = Next {
            subject: prior.subject.clone(),
            source: prior.source.clone(),
            purpose: prior.purpose.clone(),
            status: body.decision.into(),
            rationale: body.rationale.clone(),
        };
        self.save_mapping(tx, Some(&prior), next, key, &request)
    }

    fn expected(&self, tx: &Tx, id: &str, revision: i64, sha: &str) -> Result<Mapping> {
        let prior = self.mapping(tx, id, None)?;
        if prior.revision == revision && *prior.sha256 == *sha {
            return Ok(prior);
        }
        Err(Error::conflict(
            "IDENTITY_VERSION_CONFLICT",
            "Otra persona cambió esta comparación mientras la mirabas. Ábrela de nuevo.",
        ))
    }

    fn save_mapping(
        &self,
        tx: &Tx,
        prior: Option<&Mapping>,
        next: Next,
        key: &Key,
        request: &str,
    ) -> Result<Mapping> {
        let (tenant, person) = (tx.tenant()?, tx.principal_id()?);
        let id = mapping_id(
            tenant,
            &next.subject.pointer.case_id,
            &next.subject.evidence.source_identity,
            &next.source.evidence.source_identity,
        );
        let known =
            "SELECT 1 FROM identity_mapping_revision WHERE tenant_id = ? AND mapping_id = ?";
        if prior.is_none() && tx.exists(known, (tenant, &id))? {
            return Err(Error::conflict(
                "IDENTITY_MAPPING_EXISTS",
                "Alguien ya comparó estos dos registros. Abre esa comparación.",
            )
            .with("mapping_id", id));
        }
        let revision = prior.map_or(1, |prior| prior.revision + 1);
        let (payload, sha) = sealed(
            &json!({
                "schema_version": "identity-mapping/1",
                "mapping_id": id,
                "tenant_id": tenant,
                "revision": revision,
                "subject": next.subject,
                "source": next.source,
                "purpose": next.purpose,
                "status": next.status,
                "rationale": next.rationale,
                "classification": "tenant_reviewed_assertion",
                "canonical_merge": false,
                "official_verification": false,
                "updated_by": person,
                "updated_at": tx.now(),
                "previous_sha256": prior.map(|prior| &prior.sha256),
            }),
            "sha256",
        )?;
        if payload.len() > MAX_BYTES {
            return Err(Error::invalid(
                "IDENTITY_MAPPING_TOO_LARGE",
                "Los dos registros juntos superan el tamaño que Traza guarda.",
            ));
        }
        let record: Mapping = serde_json::from_str(&payload)?;
        tx.run(
            "INSERT INTO identity_mapping_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tenant,
                &id,
                revision,
                record.subject.pointer.case_id.as_str(),
                record.subject.evidence.source_identity.as_str(),
                record.source.pointer.case_id.as_str(),
                record.source.evidence.source_identity.as_str(),
                record.status,
                person,
                &sha,
                payload,
            ),
        )?;
        tx.run(
            "INSERT INTO identity_mapping_operation VALUES (?, ?, ?, ?, ?, ?)",
            (tenant, digest(&key.as_str()), person, request, &id, revision),
        )?;
        let verb =
            if record.status == Status::Unresolved { "case:write" } else { "identity:review" };
        let kind = format!("identity_mapping.{}", record.status);
        tx.audit(
            Event::new(&kind, verb, "identity_mapping", &id)
                .reason("versioned_identity_assertion")
                .meta("revision", revision)
                .meta("sha256", &record.sha256)
                .meta("previous_sha256", &record.previous_sha256),
        )?;
        drafts::settle(tx, key)?;
        Ok(record)
    }
}

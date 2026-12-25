//! What was in the workspace before: the people who share it and an approval that has lapsed.

use chrono::TimeDelta;
use serde_json::json;
use traza_access::local::add_person;
use traza_cases::{
    Cases, ident,
    work::{Content, CreateWork, Decision, Disposition, Kind, Scope},
};
use traza_db::{Actor, Db, Key, sealed};
use traza_kit::{Error, List, Note, Result, Str, Text, time};

use crate::market::COMPANIES;

const PEOPLE: [(&str, &str, &str); 3] = [
    ("usr_ana", "Ana Cárdenas", "analyst"),
    ("usr_ramiro", "Ramiro Soto", "reviewer"),
    ("usr_vera", "Vera Quintana", "viewer"),
];

pub fn people(db: &Db) -> Result<()> {
    db.write(&Actor::system("sample"), |tx| {
        for (id, name, role) in PEOPLE {
            if !tx.exists("SELECT 1 FROM identity_principal WHERE principal_id = ?", [id])? {
                add_person(tx, id, name, role)?;
            }
        }
        Ok(())
    })
}

/// An approval that was valid until yesterday, saved as if Traza had been closed since then: the
/// review queue has not seen it and nobody has marked it as expired.
pub fn lapsed_approval(db: &Db, cases: &Cases) -> Result<()> {
    let key = Key::new("muestra-aprobacion-vencida")?;
    let mut scope = Scope::new(
        Text::clip("¿Seguimos comprando el café de la sede a este proveedor?"),
        Str::clip("Colombia"),
        time::today() - TimeDelta::days(90),
    );
    scope.relationship = Str::clip("Proveedor");
    scope.activity = Str::clip("Suministro de café");
    let body = CreateWork {
        kind: Kind::Relationship,
        title: Str::clip("Proveedor de café para la sede"),
        content: Content::new(ident("usr_local")?, scope),
        opportunity_case_id: None,
        candidate_ids: List::new(vec![ident(&COMPANIES[4].id())?]).map_err(Error::internal)?,
        market_query: Str::default(),
        market_family: Str::default(),
    };
    let person = |id: &str| Actor::person(id, Some("cpdi-default"), "sample");
    let known = "SELECT 1 FROM work_revision WHERE json_extract(payload_json, '$.title') = ?";
    if db.read(&person("usr_local"), |tx| tx.exists(known, [body.title.as_str()]))? {
        return Ok(());
    }
    let first = db.write(&person("usr_local"), |tx| {
        cases.create(tx, &body, vec![COMPANIES[4].evidence()?], &key)
    })?;
    db.write(&person("usr_marta"), |tx| {
        let mut content = first.content.clone();
        content.decision = Decision {
            disposition: Disposition::Approved,
            rationale: Note::clip("Entregas a tiempo durante el último año."),
            expires_on: Some(time::today() - TimeDelta::days(1)),
            ..Decision::default()
        };
        let (payload, sha) = sealed(
            &json!({
                "case_id": first.case_id, "tenant_id": first.tenant_id, "kind": first.kind,
                "revision": 2, "title": first.title, "content": content,
                "evidence": first.evidence, "updated_by": "usr_marta", "updated_at": tx.now(),
                "decision_by": "usr_marta", "decision_at": tx.now(),
                "previous_sha256": first.sha256, "reopened_reason": null,
            }),
            "sha256",
        )?;
        tx.run(
            "INSERT INTO work_revision VALUES (?, ?, 2, ?, ?, ?, 'usr_marta', ?, ?)",
            (
                tx.tenant()?,
                first.case_id.as_str(),
                first.kind,
                first.content.owner.as_str(),
                tx.now(),
                sha,
                payload,
            ),
        )?;
        Ok(())
    })
}

//! What was in the workspace before: people with other roles and what two earlier months used.

use chrono::TimeDelta;
use serde_json::json;
use traza_access::local::{OWNER, TENANT, add_person};
use traza_db::{Actor, Db, Tx, sealed};
use traza_kit::{At, Result, digest};
use traza_source::month::Month;

const PEOPLE: [(&str, &str, &str); 3] = [
    ("usr_ana", "Ana Cárdenas", "analyst"),
    ("usr_julia", "Julia Prada", "data_steward"),
    ("usr_vera", "Vera Quintana", "viewer"),
];

pub fn load(db: &Db) -> Result<()> {
    db.write(&Actor::person(OWNER, Some(TENANT), "sample"), |tx| {
        if tx.exists("SELECT 1 FROM identity_principal WHERE principal_id = ?", [PEOPLE[0].0])? {
            return Ok(());
        }
        for (id, name, role) in PEOPLE {
            add_person(tx, id, name, role)?;
        }
        let last = Month::of(tx.now()).previous();
        spend(tx, last, 12)?;
        spend(tx, last.previous().previous(), 5)
    })
}

/// Complete runs of a month that is over, one a day, as they were saved at the time.
fn spend(tx: &Tx, month: Month, runs: i64) -> Result<()> {
    for day in 0..runs {
        let at = month.starts() + TimeDelta::hours(24 * day + 10);
        let key = digest(&(month, day));
        let id = format!("attempt-{}", &key[..40]);
        // Each run was about another company, and its sources say which.
        let company = format!("company-candidate-{key}");
        let attempt = json!({
            "schema_version": "usage-attempt/1",
            "attempt_id": id,
            "tenant_id": TENANT,
            "logical_key": key,
            "attempt_number": 1,
            "workflow": "watch_refresh",
            "resource_id": "watch-muestra",
            "case_id": "case-muestra-anterior",
            "case_revision": 1,
            "outcome": "completed",
            "units": 1,
            "already_billed": false,
            "source_calls": 2,
            "sources": [format!("{company}:OFAC_SDN"), format!("{company}:UN_SECURITY_COUNCIL")],
            "principal_id": OWNER,
            "initiator": "scheduler",
            "credential_id": null,
            "trace_id": "sample",
            "error_code": null,
            "refusal": null,
            "period": month,
            "occurred_at": at,
        });
        let (payload, sha256) = sealed(&attempt, "sha256")?;
        save(tx, (&id, &key, month, at), &sha256, &payload)?;
    }
    Ok(())
}

fn save(
    tx: &Tx,
    (id, key, month, at): (&str, &str, Month, At),
    sha256: &str,
    payload: &str,
) -> Result<()> {
    tx.run(
        "INSERT INTO usage_attempt VALUES
            (?, ?, ?, 1, 'watch_refresh', 'completed', 1, ?, NULL, 'scheduler', ?, ?, 'sample', ?, ?)",
        (TENANT, id, key, OWNER, month.to_string(), at, sha256, payload),
    )?;
    Ok(())
}

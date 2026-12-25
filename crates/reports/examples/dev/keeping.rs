//! Deciding how long a case is kept belongs to `cases`. These three operations answer like the
//! real ones, so that removing reports can be tried here without them.

use http::Method;
use serde::Deserialize;
use traza_cases::lifecycle::{self, Access, Hold, Lifecycle};
use traza_db::Tx;
use traza_kit::{At, Error, Result, canonical, unchecked};
use traza_web::{Body, Caller, Json, Key, Out, Path, Routes};

const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new()
        .api(POST, "/v1/lifecycle/cases/{case_id}", "lifecycle.update", update)
        .api(POST, "/v1/lifecycle/cases/{case_id}/holds", "lifecycle.hold", hold)
        .api(
            POST,
            "/v1/lifecycle/cases/{case_id}/holds/{hold_id}/release",
            "lifecycle.hold_release",
            release,
        )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Change {
    expected_version: i64,
    access: Access,
    retain_until: Option<At>,
    reason: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Order {
    expected_version: i64,
    reason: String,
}
unchecked!(Change, Order);

async fn update(
    caller: Caller,
    Path(case): Path<String>,
    Key(_): Key,
    Body(body): Body<Change>,
) -> Out<Json<Lifecycle>> {
    let changed = caller.write(|tx| {
        let mut value = current(tx, &case, body.expected_version)?;
        value.access = body.access;
        value.retain_until = body.retain_until;
        value.reason = body.reason;
        save(tx, value)
    })?;
    Ok(Json(changed))
}

async fn hold(
    caller: Caller,
    Path(case): Path<String>,
    Key(_): Key,
    Body(body): Body<Order>,
) -> Out<Json<Lifecycle>> {
    let held = caller.write(|tx| {
        let value = current(tx, &case, body.expected_version)?;
        let entry = Hold {
            hold_id: tx.id("hold"),
            reason: body.reason,
            created_by: tx.principal_id()?.into(),
            created_at: tx.now(),
            released_by: None,
            released_at: None,
            release_reason: None,
        };
        tx.run(
            "INSERT INTO lifecycle_hold VALUES (?, ?, ?, NULL, ?)",
            (&entry.hold_id, tx.tenant()?, &case, canonical(&entry)),
        )?;
        save(tx, value)
    })?;
    Ok(Json(held))
}

async fn release(
    caller: Caller,
    Path((case, hold)): Path<(String, String)>,
    Key(_): Key,
    Body(body): Body<Order>,
) -> Out<Json<Lifecycle>> {
    let released = caller.write(|tx| {
        let value = current(tx, &case, body.expected_version)?;
        let entry = value.held().find(|entry| entry.hold_id == hold).cloned();
        let mut entry = entry.ok_or_else(|| Error::missing("HOLD_NOT_FOUND", "No existe."))?;
        entry.released_at = Some(tx.now());
        entry.released_by = Some(tx.principal_id()?.into());
        entry.release_reason = Some(body.reason);
        tx.run(
            "UPDATE lifecycle_hold SET released_at = ?, payload_json = ? WHERE hold_id = ?",
            (tx.now(), canonical(&entry), hold),
        )?;
        save(tx, value)
    })?;
    Ok(Json(released))
}

fn current(tx: &Tx, case: &str, expected: i64) -> Result<Lifecycle> {
    let value = lifecycle::get(tx, case)?;
    if value.version == expected {
        return Ok(value);
    }
    Err(Error::conflict("LIFECYCLE_VERSION_CONFLICT", "Otra persona lo cambió."))
}

fn save(tx: &Tx, mut value: Lifecycle) -> Result<Lifecycle> {
    let case = value.case_id.clone();
    value.version += 1;
    value.updated_by = Some(tx.principal_id()?.into());
    value.updated_at = Some(tx.now());
    value.holds.clear();
    tx.run(
        "INSERT INTO lifecycle_case VALUES (?, ?, ?, ?, ?, ?)
         ON CONFLICT(tenant_id, case_id) DO UPDATE SET version = excluded.version,
            access = excluded.access, retain_until = excluded.retain_until,
            payload_json = excluded.payload_json",
        (
            &value.tenant_id,
            &case,
            value.version,
            value.access,
            value.retain_until,
            canonical(&value),
        ),
    )?;
    lifecycle::get(tx, &case)
}

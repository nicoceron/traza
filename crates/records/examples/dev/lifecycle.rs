//! Stands in for closing and holding a case, which the slice of cases owns. Addresses, bodies
//! and stored rows are the real ones, so the removal of documents can be tried here.

use serde::Deserialize;
use traza_cases::lifecycle::{self, Access, Hold, Lifecycle};
use traza_db::Tx;
use traza_kit::{At, Error, Result, Str, canonical, unchecked};
use traza_web::{Body, Caller, Json, Out, Path, Routes, axum::http::Method};

/// Adds the operations unless the slice of cases already brings its own.
pub fn beside(routes: Routes) -> Routes {
    let (_, known) = traza_cases::routes().into_parts();
    if known.iter().any(|operation| operation.id == "lifecycle.update") {
        return routes;
    }
    let case = "/v1/lifecycle/cases/{case}";
    routes
        .api(Method::POST, case, "lifecycle.update", update)
        .api(Method::POST, &format!("{case}/holds"), "lifecycle.hold", hold)
        .api(
            Method::POST,
            &format!("{case}/holds/{{hold}}/release"),
            "lifecycle.hold_release",
            release,
        )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Closing {
    expected_version: i64,
    access: Access,
    retain_until: Option<At>,
    reason: Str<10, 2000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Holding {
    expected_version: i64,
    reason: Str<10, 2000>,
}
unchecked!(Closing, Holding);

fn open(tx: &Tx, case: &str, version: i64) -> Result<Lifecycle> {
    let value = lifecycle::get(tx, case)?;
    if value.version != version {
        return Err(Error::conflict(
            "LIFECYCLE_VERSION_CONFLICT",
            "El caso cambió. Ábrelo de nuevo.",
        ));
    }
    Ok(value)
}

fn save(tx: &Tx, mut value: Lifecycle) -> Result<Lifecycle> {
    value.version += 1;
    value.updated_by = Some(tx.principal_id()?.into());
    value.updated_at = Some(tx.now());
    let stored = Lifecycle { holds: Vec::new(), ..value.clone() };
    tx.run(
        "INSERT INTO lifecycle_case VALUES (?, ?, ?, ?, ?, ?)
         ON CONFLICT (tenant_id, case_id) DO UPDATE SET version = excluded.version,
             access = excluded.access, retain_until = excluded.retain_until,
             payload_json = excluded.payload_json",
        (
            &value.tenant_id,
            &value.case_id,
            value.version,
            value.access,
            value.retain_until,
            canonical(&stored),
        ),
    )?;
    Ok(value)
}

async fn update(
    caller: Caller,
    Path(case): Path<String>,
    Body(body): Body<Closing>,
) -> Out<Json<Lifecycle>> {
    Ok(Json(caller.write(|tx| {
        let value = open(tx, &case, body.expected_version)?;
        let reason = body.reason.to_string();
        save(
            tx,
            Lifecycle { access: body.access, retain_until: body.retain_until, reason, ..value },
        )
    })?))
}

async fn hold(
    caller: Caller,
    Path(case): Path<String>,
    Body(body): Body<Holding>,
) -> Out<Json<Lifecycle>> {
    Ok(Json(caller.write(|tx| {
        let mut value = open(tx, &case, body.expected_version)?;
        let entry = Hold {
            hold_id: tx.id("hold"),
            reason: body.reason.to_string(),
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
        value.holds.push(entry);
        save(tx, value)
    })?))
}

async fn release(
    caller: Caller,
    Path((case, hold)): Path<(String, String)>,
    Body(body): Body<Holding>,
) -> Out<Json<Lifecycle>> {
    Ok(Json(caller.write(|tx| {
        let mut value = open(tx, &case, body.expected_version)?;
        let entry = value.holds.iter_mut().find(|entry| entry.hold_id == hold);
        let entry = entry.ok_or_else(|| Error::missing("HOLD_NOT_FOUND", "No hay nada que levantar."))?;
        entry.released_at = Some(tx.now());
        entry.released_by = Some(tx.principal_id()?.into());
        entry.release_reason = Some(body.reason.to_string());
        tx.run(
            "UPDATE lifecycle_hold SET released_at = ?, payload_json = ? WHERE tenant_id = ? AND hold_id = ?",
            (entry.released_at, canonical(entry), tx.tenant()?, &entry.hold_id),
        )?;
        save(tx, value)
    })?))
}

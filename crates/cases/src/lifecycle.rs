//! How long a case is kept, who may still open it and what must not be deleted.
//!
//! Restricting a case or reaching its date hides it from everyone, but deletes nothing. Every
//! change has a reason, an expected version and a stored answer that repeats for the same key.

use chrono::TimeDelta;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use traza_db::{Event, Key, Tx, named_params};
use traza_kit::{
    At, Error, Page, Result, Str, canonical, choice, cursor_decode, digest, sha256, unchecked,
};

use crate::quarantine;

/// Holds that may be active at once in a case.
const HOLDS: usize = 50;

choice! {
    pub enum Access {
        Active = "active" => "Abierto",
        Restricted = "restricted" => "Restringido",
    }
}

/// A reason to keep everything about a case, even past its retention date.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Hold {
    pub hold_id: String,
    pub reason: String,
    pub created_by: String,
    pub created_at: At,
    #[serde(default)]
    pub released_by: Option<String>,
    #[serde(default)]
    pub released_at: Option<At>,
    #[serde(default)]
    pub release_reason: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Lifecycle {
    pub case_id: String,
    pub tenant_id: String,
    pub version: i64,
    #[serde(default = "active")]
    pub access: Access,
    #[serde(default)]
    pub retain_until: Option<At>,
    #[serde(default)]
    pub reason: String,
    #[serde(default)]
    pub holds: Vec<Hold>,
    #[serde(default)]
    pub holds_history_truncated: bool,
    #[serde(default)]
    pub updated_by: Option<String>,
    #[serde(default)]
    pub updated_at: Option<At>,
}

fn active() -> Access {
    Access::Active
}

/// Why someone changed how a case is kept.
pub type Reason = Str<10, 2000>;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChangeLifecycle {
    pub expected_version: i64,
    pub access: Access,
    /// Always present, because leaving it out would remove the date without saying so.
    #[serde(deserialize_with = "Option::deserialize")]
    pub retain_until: Option<At>,
    pub reason: Reason,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChangeHold {
    pub expected_version: i64,
    pub reason: Reason,
}
unchecked!(ChangeLifecycle, ChangeHold);

impl Lifecycle {
    /// Holds that nobody released.
    pub fn held(&self) -> impl Iterator<Item = &Hold> {
        self.holds.iter().filter(|hold| hold.released_at.is_none())
    }
}

/// The lifecycle of a case, also when the case is already restricted. Needs `case:lifecycle`.
pub fn get(tx: &Tx, case: &str) -> Result<Lifecycle> {
    tx.require("case:lifecycle")?;
    let tenant = tx.tenant()?;
    if !tx.exists("SELECT 1 FROM cases_case WHERE tenant_id = ? AND case_id = ?", (tenant, case))? {
        return Err(Error::missing("CASE_NOT_FOUND", "Ese caso no existe en tu espacio."));
    }
    let saved: Option<Lifecycle> = tx.doc(
        "SELECT payload_json FROM lifecycle_case WHERE tenant_id = ? AND case_id = ?",
        (tenant, case),
    )?;
    let mut value = saved.unwrap_or_else(|| Lifecycle {
        case_id: case.into(),
        tenant_id: tenant.into(),
        version: 0,
        access: Access::Active,
        retain_until: None,
        reason: String::new(),
        holds: Vec::new(),
        holds_history_truncated: false,
        updated_by: None,
        updated_at: None,
    });
    value.holds = tx.docs(
        "SELECT payload_json FROM lifecycle_hold WHERE tenant_id = ? AND case_id = ?
         ORDER BY released_at IS NOT NULL, hold_id DESC LIMIT 201",
        (tenant, case),
    )?;
    value.holds_history_truncated = value.holds.len() > 200;
    value.holds.truncate(200);
    Ok(value)
}

choice! {
    /// What someone looks for among the cases of the workspace.
    pub enum Standing {
        Restricted = "restringidos" => "Restringidos",
        Held = "con_orden" => "Con orden de conservar",
        Soon = "por_vencer" => "Vencen en 30 días",
        Past = "vencidos" => "Ya pasó su fecha",
        Undated = "sin_fecha" => "Sin fecha",
        Hidden = "ocultos" => "Ocultos",
    }
}

/// How one case is kept, for whoever manages all of them.
#[derive(Debug, Clone, PartialEq)]
pub struct Kept {
    pub case_id: String,
    pub title: String,
    pub access: Access,
    pub retain_until: Option<At>,
    pub holds: i64,
    /// Hidden by the operator. Nobody else gets these.
    pub hidden: bool,
}

/// Every case, also the ones nobody may open, starting with the date that comes first.
///
/// Restricting a case takes it out of all other lists, so this is where someone finds it to
/// open it again. Needs `case:lifecycle`.
pub fn list(
    tx: &Tx,
    query: &str,
    standing: Option<Standing>,
    cursor: Option<&str>,
    limit: usize,
) -> Result<Page<Kept>> {
    tx.require("case:lifecycle")?;
    let tenant = tx.tenant()?;
    let filter = digest(&json!([query, standing]));
    let scope = format!("lifecycle:{tenant}:{}", &filter[..16]);
    let anchor = cursor_decode(cursor, &scope)?.unwrap_or_default();
    let rows = tx.all(
        "WITH kept AS (
            SELECT c.case_id, c.title, coalesce(l.access, 'active') AS access, l.retain_until,
                coalesce(cpdi_utc_deadline(l.retain_until), '9999') AS deadline,
                fold(c.title) AS name,
                (SELECT count(*) FROM lifecycle_hold h WHERE h.tenant_id = c.tenant_id
                    AND h.case_id = c.case_id AND h.released_at IS NULL) AS holds,
                EXISTS (SELECT 1 FROM cases_active_quarantine q
                    WHERE q.tenant_id = c.tenant_id AND q.case_id = c.case_id) AS hidden
            FROM cases_case c LEFT JOIN lifecycle_case l
                ON l.tenant_id = c.tenant_id AND l.case_id = c.case_id
            WHERE c.tenant_id = :tenant)
         SELECT case_id, title, access, retain_until, holds, hidden, deadline, name FROM kept
         WHERE instr(name, fold(:query)) > 0 AND (:operator OR NOT hidden)
           AND CASE :standing
                WHEN 'restringidos' THEN access = 'restricted'
                WHEN 'con_orden' THEN holds > 0
                WHEN 'por_vencer' THEN deadline > :now AND deadline <= :soon
                WHEN 'vencidos' THEN deadline <= :now
                WHEN 'sin_fecha' THEN retain_until IS NULL
                WHEN 'ocultos' THEN hidden
                ELSE 1 END
           AND (:deadline IS NULL OR (deadline, name, case_id) > (:deadline, :name, :case))
         ORDER BY deadline, name, case_id LIMIT :limit",
        named_params! {
            ":tenant": tenant, ":query": query, ":operator": quarantine::operator(tx)?,
            ":standing": standing, ":now": tx.now(), ":soon": tx.now() + TimeDelta::days(30),
            ":deadline": anchor.first(), ":name": anchor.get(1), ":case": anchor.get(2),
            ":limit": limit as i64 + 1,
        },
        |row| {
            let kept = Kept {
                case_id: row.get(0)?,
                title: row.get(1)?,
                access: row.get(2)?,
                retain_until: row.get(3)?,
                holds: row.get(4)?,
                hidden: row.get(5)?,
            };
            Ok((kept, row.get::<_, String>(6)?, row.get::<_, String>(7)?))
        },
    )?;
    Ok(Page::from_rows(rows, limit, &scope, |(kept, deadline, name)| {
        vec![deadline.clone(), name.clone(), kept.case_id.clone()]
    })
    .map(|(kept, _, _)| kept))
}

/// Changes who may open a case and until when it is kept.
pub fn update(tx: &Tx, case: &str, body: &ChangeLifecycle, key: &Key) -> Result<Lifecycle> {
    let mut value = get(tx, case)?;
    let request = json!({
        "case_id": case,
        "expected_version": body.expected_version,
        "access": body.access,
        "retain_until": body.retain_until,
        "reason": body.reason,
    });
    once(tx, key, "lifecycle.update", &request, || {
        current(&value, body.expected_version)?;
        value.access = body.access;
        value.retain_until = body.retain_until;
        value.reason = body.reason.to_string();
        let version = save(tx, value)?;
        record(tx, "case_lifecycle_updated", case, |event| {
            event.meta("version", version).meta("reason", &body.reason)
        })?;
        get(tx, case)
    })
}

/// Orders that nothing about a case is deleted, whatever its date says.
pub fn hold(tx: &Tx, case: &str, body: &ChangeHold, key: &Key) -> Result<Lifecycle> {
    let value = get(tx, case)?;
    once(tx, key, "lifecycle.hold", &hold_request(case, None, body), || {
        current(&value, body.expected_version)?;
        if value.held().count() >= HOLDS {
            return Err(Error::invalid(
                "HOLD_LIMIT",
                "El caso ya tiene 50 órdenes de conservar. Levanta alguna antes de agregar otra.",
            ));
        }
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
            (&entry.hold_id, tx.tenant()?, case, canonical(&entry)),
        )?;
        let version = save(tx, value)?;
        record_hold(tx, "case_hold_created", case, &entry.hold_id, version, &body.reason)
    })
}

/// Ends one hold. The others stay.
pub fn release(tx: &Tx, case: &str, hold: &str, body: &ChangeHold, key: &Key) -> Result<Lifecycle> {
    let value = get(tx, case)?;
    once(tx, key, "lifecycle.hold", &hold_request(case, Some(hold), body), || {
        current(&value, body.expected_version)?;
        let tenant = tx.tenant()?;
        let mut entry: Hold = tx
            .doc(
                "SELECT payload_json FROM lifecycle_hold
                 WHERE tenant_id = ? AND case_id = ? AND hold_id = ?",
                (tenant, case, hold),
            )?
            .ok_or_else(|| {
                Error::missing("HOLD_NOT_FOUND", "Esa orden de conservar no existe en este caso.")
            })?;
        if entry.released_at.is_some() {
            return Err(Error::conflict(
                "HOLD_ALREADY_RELEASED",
                "Otra persona ya levantó esa orden de conservar.",
            ));
        }
        entry.released_at = Some(tx.now());
        entry.released_by = Some(tx.principal_id()?.into());
        entry.release_reason = Some(body.reason.to_string());
        tx.run(
            "UPDATE lifecycle_hold SET released_at = ?, payload_json = ?
             WHERE tenant_id = ? AND hold_id = ?",
            (tx.now(), canonical(&entry), tenant, hold),
        )?;
        let version = save(tx, value)?;
        record_hold(tx, "case_hold_released", case, hold, version, &body.reason)
    })
}

/// The stored answer of a change whose reply was lost, for the person who made it.
pub fn operation(tx: &Tx, key: &str) -> Result<Value> {
    let found: Option<Value> = tx.doc(
        "SELECT payload_json FROM lifecycle_operation
         WHERE tenant_id = ? AND key_hash = ? AND principal_id = ?",
        (tx.tenant()?, sha256(key), tx.principal_id()?),
    )?;
    let answer = found.ok_or_else(|| {
        Error::missing("LIFECYCLE_OPERATION_NOT_FOUND", "Ese cambio no quedó registrado.")
    })?;
    tx.require(if answer.get("share_id").is_some() {
        "report:share"
    } else if answer["status"] == "offboarded" {
        "membership:manage"
    } else {
        "case:lifecycle"
    })?;
    Ok(answer)
}

/// Runs a change once per key and keeps its whole answer in the table these changes always used.
pub(crate) fn once<T: Serialize + DeserializeOwned>(
    tx: &Tx,
    key: &Key,
    action: &str,
    request: &Value,
    work: impl FnOnce() -> Result<T>,
) -> Result<T> {
    let (tenant, person) = (tx.tenant()?, tx.principal_id()?);
    let hash = sha256(key.as_str());
    let request = digest(&json!({"action": action, "body": request}));
    let done: Option<(String, String, String)> = tx.one(
        "SELECT principal_id, request_hash, payload_json FROM lifecycle_operation
         WHERE tenant_id = ? AND key_hash = ?",
        (tenant, &hash),
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )?;
    if let Some((who, stored, answer)) = done {
        if who != person || stored != request {
            return Err(Error::conflict(
                "LIFECYCLE_KEY_CONFLICT",
                "Esa clave ya se usó para una solicitud distinta.",
            ));
        }
        return Ok(serde_json::from_str(&answer)?);
    }
    let answer = work()?;
    tx.run(
        "INSERT INTO lifecycle_operation VALUES (?, ?, ?, ?, ?)",
        (tenant, hash, person, request, canonical(&answer)),
    )?;
    Ok(answer)
}

/// Remembers a lifecycle change in the history of the workspace.
pub(crate) fn record(
    tx: &Tx,
    kind: &str,
    subject: &str,
    details: impl FnOnce(Event) -> Event,
) -> Result<()> {
    let event = Event::new(kind, "case:lifecycle", "case_lifecycle", subject);
    tx.audit(details(event.reason("private_lifecycle"))).map(|_| ())
}

fn record_hold(
    tx: &Tx,
    kind: &str,
    case: &str,
    hold: &str,
    version: i64,
    reason: &Reason,
) -> Result<Lifecycle> {
    record(tx, kind, case, |event| {
        event.meta("hold_id", hold).meta("version", version).meta("reason", reason)
    })?;
    get(tx, case)
}

fn hold_request(case: &str, release: Option<&str>, body: &ChangeHold) -> Value {
    json!({
        "case_id": case,
        "release_id": release,
        "expected_version": body.expected_version,
        "reason": body.reason,
    })
}

fn current(value: &Lifecycle, expected: i64) -> Result<()> {
    if value.version == expected {
        return Ok(());
    }
    Err(Error::conflict(
        "LIFECYCLE_VERSION_CONFLICT",
        "Otra persona cambió la conservación de este caso. Mira cómo quedó antes de cambiarla.",
    )
    .with("current", value.version)
    .with("expected", expected))
}

/// Writes the next version. Holds live in their own table.
fn save(tx: &Tx, mut value: Lifecycle) -> Result<i64> {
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
            &value.case_id,
            value.version,
            value.access,
            value.retain_until,
            canonical(&value),
        ),
    )?;
    Ok(value.version)
}

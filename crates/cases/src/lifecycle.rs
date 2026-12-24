//! How long a case is kept, who may still open it and what must not be deleted.

use serde::{Deserialize, Serialize};
use traza_db::Tx;
use traza_kit::{At, Error, Result, choice};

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
        return Err(Error::missing("CASE_NOT_FOUND", "Este caso no existe en tu espacio."));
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

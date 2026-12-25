//! Closing a workspace. Everyone's access ends at once and no case is deleted.

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Key, Tx};
use traza_kit::{Error, Result, Str, unchecked};
use traza_web::Caller;

use crate::lifecycle::{Reason, once, record};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CloseWorkspace {
    pub confirm_tenant_id: Str<1, 128>,
    pub reason: Reason,
}
unchecked!(CloseWorkspace);

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Closed {
    pub tenant_id: String,
    pub status: String,
    pub physical_deletion: bool,
    pub retained_evidence: String,
}

/// What stops working when the workspace closes.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Impact {
    pub people: i64,
    pub sessions: i64,
    pub clients: i64,
    pub invitations: i64,
    pub links: i64,
    /// Texts people never saved, the only thing that is deleted.
    pub drafts: i64,
}

/// Whether the workspace is closed, which hides every case in it.
pub fn closed(tx: &Tx) -> Result<bool> {
    let open = "SELECT 1 FROM identity_tenant WHERE tenant_id = ? AND status = 'active'";
    Ok(!tx.exists(open, [tx.tenant()?])?)
}

/// Counts what closing would end, to say it before it happens.
pub fn impact(tx: &Tx) -> Result<Impact> {
    tx.require("membership:manage")?;
    let (tenant, now) = (tx.tenant()?, tx.now());
    let count = |sql: &str| tx.count(sql, (tenant, now));
    Ok(Impact {
        people: tx.people()?.iter().filter(|person| person.human()).count() as i64,
        sessions: count(
            "SELECT count(*) FROM identity_customer_session
             WHERE tenant_id = ? AND revoked_at IS NULL AND expires_at > ?",
        )?,
        clients: count(
            "SELECT count(*) FROM identity_api_client WHERE tenant_id = ? AND active = 1
             AND revoked_at IS NULL AND coalesce(expires_at, '9999') > ?",
        )?,
        invitations: count(
            "SELECT count(*) FROM identity_invite WHERE tenant_id = ? AND accepted_at IS NULL
             AND revoked_at IS NULL AND expires_at > ?",
        )?,
        links: count(
            "SELECT count(*) FROM lifecycle_report_share
             WHERE tenant_id = ? AND revoked_at IS NULL AND expires_at > ?",
        )?,
        drafts: count(
            "SELECT count(*) FROM workspace_draft WHERE tenant_id = ?
             AND cpdi_utc_deadline(expires_at) > cpdi_utc_deadline(?)",
        )?,
    })
}

/// Refuses to close a workspace whose subscription still renews.
pub async fn settled(caller: &Caller) -> Result<()> {
    caller.require("membership:manage")?;
    let tenant = caller.read(|tx| Ok(tx.tenant()?.to_owned()))?;
    match traza_access::renewing(caller, &tenant, true).await? {
        Some(why) => Err(Error::conflict("WORKSPACE_NOT_READY", why.text)),
        None => Ok(()),
    }
}

/// Ends every session, key, invitation and shared link, and hides every case.
pub fn close(tx: &Tx, body: &CloseWorkspace, key: &Key) -> Result<Closed> {
    tx.require("membership:manage")?;
    let tenant = tx.tenant()?;
    if body.confirm_tenant_id != *tenant {
        return Err(Error::invalid(
            "OFFBOARD_CONFIRMATION_REQUIRED",
            "Lo que escribiste no corresponde a este espacio. No se cerró nada.",
        ));
    }
    once(tx, key, "workspace.offboard", &json!(body), || {
        let now = tx.now();
        tx.run("UPDATE identity_tenant SET status = 'offboarded' WHERE tenant_id = ?", [tenant])?;
        for revoke in [
            "UPDATE identity_customer_session SET revoked_at = ?
             WHERE tenant_id = ? AND revoked_at IS NULL",
            "UPDATE identity_api_client SET active = 0, revoked_at = ?
             WHERE tenant_id = ? AND revoked_at IS NULL",
            "UPDATE identity_invite SET revoked_at = ?
             WHERE tenant_id = ? AND accepted_at IS NULL AND revoked_at IS NULL",
            "UPDATE lifecycle_report_share SET revoked_at = ?
             WHERE tenant_id = ? AND revoked_at IS NULL",
        ] {
            tx.run(revoke, (now, tenant))?;
        }
        // Request links of the external portal already stop with the workspace.
        tx.run("DELETE FROM kyb_portal_session WHERE tenant_id = ?", [tenant])?;
        record(tx, "workspace_offboarded", tenant, |event| {
            event.meta("reason", &body.reason).meta("physical_deletion", false)
        })?;
        Ok(Closed {
            tenant_id: tenant.into(),
            status: "offboarded".into(),
            physical_deletion: false,
            retained_evidence: "Preserved under retention policy and holds; purge requires a \
                                separate verified plan."
                .into(),
        })
    })
}

/// Opens again a workspace of this computer. What was revoked stays revoked.
///
/// A hosted workspace has no one left inside to ask for it, so only the local mode offers it.
pub fn reopen(tx: &Tx, reason: &Reason, key: &Key) -> Result<()> {
    tx.require("membership:manage")?;
    let tenant = tx.tenant()?;
    tx.once(key, "workspace.reopen", reason, || {
        let reopened = tx.run(
            "UPDATE identity_tenant SET status = 'active'
             WHERE tenant_id = ? AND status = 'offboarded'",
            [tenant],
        )?;
        if reopened == 0 {
            return Err(Error::conflict("WORKSPACE_NOT_CLOSED", "El espacio ya está abierto."));
        }
        record(tx, "workspace_reopened", tenant, |event| event.meta("reason", reason))
    })
}

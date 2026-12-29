//! Keys for other systems. A key does only what its scopes say, expires, and stops working as
//! soon as the person who created it, or renewed it, could no longer grant those scopes.

use rusqlite::Params;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Event, Key, Pepper, Tx, rusqlite};
use traza_kit::{
    At, Check, Error, List, Result, Rule, Str, canonical, choice, digest, rule, sha256, unchecked,
};
use traza_web::Caller;

use crate::plan;

/// Keys a workspace may have working at the same time.
const LIMIT: i64 = 50;
/// Days that a renewed key goes on working as it was, so its program can change it without a stop.
const OVERLAP: i64 = 7;

choice! {
    /// One thing a key may do.
    pub enum Scope {
        CatalogRead = "catalog:read" => "Consultar el atlas de fuentes",
        EntityRead = "entity:read" => "Consultar empresas y entidades",
        GeographyRead = "geography:read" => "Consultar municipios y mapas",
        SearchRead = "search:read" => "Usar la búsqueda",
        CaseRead = "case:read" => "Leer los casos",
        CaseCreate = "case:create" => "Crear casos",
        CaseWrite = "case:write" => "Cambiar los casos",
        ReportRead = "report:read" => "Leer los informes",
        ReportCreate = "report:create" => "Crear informes",
    }
}

choice! {
    /// Why a key does not work.
    pub enum Blocked {
        Revoked = "revoked" => "Revocada",
        Expired = "expired" => "Vencida",
        TenantInactive = "tenant_inactive" => "El espacio está cerrado",
        ScopeDrift = "scope_drift" => "Sus permisos no coinciden con los que se aprobaron",
        IssuerAuthority = "issuer_authority" => "Quien la creó ya no puede dar estos permisos",
    }
}

choice! {
    pub enum Action {
        Create = "create" => "Creación",
        Renew = "renew" => "Renovación",
        Revoke = "revoke" => "Revocación",
    }
}

impl Scope {
    /// What this scope is useless without.
    pub const fn needs(self) -> &'static [Self] {
        match self {
            Self::CaseCreate | Self::CaseWrite | Self::ReportRead => &[Self::CaseRead],
            Self::ReportCreate => &[Self::CaseRead, Self::ReportRead],
            _ => &[],
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreateAccount {
    pub display_name: Str<3, 160>,
    pub scopes: List<Scope, 9>,
    #[serde(default = "month")]
    pub expires_in_days: u8,
    pub reason: Str<10, 1000>,
}

const fn month() -> u8 {
    30
}

/// Days that a key may last.
fn lasts(days: u8) -> std::result::Result<(), Rule> {
    rule!((1..=90).contains(&days), "SERVICE_EXPIRY_INVALID", "expires_in_days");
    Ok(())
}

impl Check for CreateAccount {
    fn check(&self) -> std::result::Result<(), Rule> {
        rule!(!self.scopes.is_empty(), "SERVICE_SCOPE_REQUIRED", "scopes");
        lasts(self.expires_in_days)?;
        let sorted = self.sorted();
        rule!(
            sorted.windows(2).all(|pair| pair[0] != pair[1]),
            "SERVICE_SCOPE_DUPLICATE",
            "scopes"
        );
        for scope in &sorted {
            for needed in scope.needs() {
                let code = match needed {
                    Scope::ReportRead => "SERVICE_REPORT_READ_REQUIRED",
                    _ => "SERVICE_CASE_READ_REQUIRED",
                };
                rule!(sorted.contains(needed), code, "scopes");
            }
        }
        Ok(())
    }
}

impl CreateAccount {
    fn sorted(&self) -> Vec<Scope> {
        let mut scopes = self.scopes.to_vec();
        scopes.sort_by_key(|scope| scope.as_str());
        scopes
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RenewAccount {
    #[serde(default = "month")]
    pub expires_in_days: u8,
    pub reason: Str<10, 1000>,
}

impl Check for RenewAccount {
    fn check(&self) -> std::result::Result<(), Rule> {
        lasts(self.expires_in_days)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RevokeAccount {
    pub reason: Str<10, 1000>,
}
unchecked!(RevokeAccount);

#[derive(Debug, Clone, Serialize)]
pub struct ServiceAccount {
    pub api_client_id: String,
    pub tenant_id: String,
    pub display_name: String,
    pub scopes: Vec<Scope>,
    pub created_by: String,
    pub created_at: At,
    pub expires_at: At,
    pub revoked_at: Option<At>,
    pub active: bool,
    pub usable: bool,
    pub blocked_reason: Option<Blocked>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Receipt {
    pub action: Action,
    pub account: ServiceAccount,
    pub replayed: bool,
}

/// A new key. Its token exists only in this answer: the database keeps a verifier.
#[derive(Serialize)]
pub struct Issued {
    pub receipt: Receipt,
    pub bearer_token: Option<String>,
}

/// The key behind this transaction, with its scopes, or `None` when a person or the system is
/// acting. Budgets that only apply to other systems use it.
pub fn behind(tx: &Tx) -> Result<Option<ServiceAccount>> {
    let (Ok(client), Ok(tenant)) = (tx.principal_id(), tx.tenant()) else { return Ok(None) };
    one(tx, tenant, client)
}

pub fn create(caller: &Caller, body: &CreateAccount, key: &Key) -> Result<Issued> {
    caller.require("service_account:manage")?;
    // The verifier is slow to compute on purpose, so it is ready before the database is locked.
    let id = format!("client_{}", uuid::Uuid::new_v4());
    let token = format!("{id}.{}", Pepper::token());
    let verifier = tokio::task::block_in_place(|| caller.pepper.verifier(&token))?;
    let receipt = caller.write(|tx| insert(tx, body, key, &id, &verifier))?;
    Ok(Issued { bearer_token: (!receipt.replayed).then_some(token), receipt })
}

fn insert(tx: &Tx, body: &CreateAccount, key: &Key, id: &str, verifier: &str) -> Result<Receipt> {
    let tenant = manager(tx)?;
    let scopes = body.sorted();
    let request = json!({"display_name": body.display_name, "scopes": scopes,
        "expires_in_days": body.expires_in_days, "reason": body.reason});
    if let Some(done) = replay(tx, tenant, key, Action::Create, &request)? {
        return Ok(done);
    }
    tx.require("api_client:create")?;
    plan::programs(tx)?;
    held(tx, &scopes)?;
    let working = tx.count(
        "SELECT count(*) FROM identity_service_account s
         JOIN identity_api_client c ON c.api_client_id = s.api_client_id
         WHERE s.tenant_id = ? AND c.active = 1
           AND cpdi_utc_deadline(c.expires_at) > cpdi_utc_deadline(?)",
        (tenant, tx.now()),
    )?;
    if working >= LIMIT {
        return Err(Error::invalid(
            "SERVICE_ACCOUNT_LIMIT",
            format!("El espacio ya tiene {LIMIT} claves activas. Revoca las que no uses."),
        ));
    }
    let expires = tx.now() + chrono::TimeDelta::days(body.expires_in_days.into());
    let record = json!({"api_client_id": id, "tenant_id": tenant, "roles": [],
        "display_name": body.display_name, "active": true, "created_at": tx.now(),
        "expires_at": expires, "revoked_at": null});
    tx.run(
        "INSERT INTO identity_principal
         (principal_id, principal_type, tenant_id, roles_json, permissions_json, active, created_at)
         VALUES (?, 'api_client', ?, '[]', ?, 1, ?)",
        (id, tenant, canonical(&scopes), tx.now()),
    )?;
    tx.run(
        "INSERT INTO identity_api_client
         (api_client_id, tenant_id, display_name, roles_json, token_verifier, active, created_at,
          expires_at, revoked_at, payload_json)
         VALUES (?, ?, ?, '[]', ?, 1, ?, ?, NULL, ?)",
        (id, tenant, &body.display_name, verifier, tx.now(), expires, canonical(&record)),
    )?;
    tx.run(
        "INSERT INTO identity_service_account VALUES (?, ?, ?, ?, ?, ?)",
        (id, tenant, tx.principal_id()?, canonical(&scopes), &body.reason, tx.now()),
    )?;
    remember(tx, tenant, key, Action::Create, &request, id, &body.reason)
}

/// Fails when somebody gives a permission that they do not have.
fn held(tx: &Tx, scopes: &[Scope]) -> Result<()> {
    let Some(scope) = scopes.iter().find(|scope| !tx.can(scope.as_str())) else { return Ok(()) };
    Err(Error::forbidden(
        "SERVICE_SCOPE_DENIED",
        "No puedes dar a una clave un permiso que tú no tienes.",
    )
    .on("scopes")
    .with("scope", scope.as_str()))
}

/// Gives a key another secret and more days. The earlier one goes on working for a week, so the
/// program that uses it never stops. Whoever renews it answers for it from then on.
pub fn renew(caller: &Caller, id: &str, body: &RenewAccount, key: &Key) -> Result<Issued> {
    caller.require("service_account:manage")?;
    let token = format!("{id}.{}", Pepper::token());
    let verifier = tokio::task::block_in_place(|| caller.pepper.verifier(&token))?;
    let receipt = caller.write(|tx| replace(tx, id, body, key, &verifier))?;
    Ok(Issued { bearer_token: (!receipt.replayed).then_some(token), receipt })
}

fn replace(tx: &Tx, id: &str, body: &RenewAccount, key: &Key, verifier: &str) -> Result<Receipt> {
    let tenant = manager(tx)?;
    let request = json!({"api_client_id": id, "expires_in_days": body.expires_in_days,
        "reason": body.reason});
    if let Some(done) = replay(tx, tenant, key, Action::Renew, &request)? {
        return Ok(done);
    }
    tx.require("api_client:create")?;
    plan::programs(tx)?;
    let account = get(tx, id)?;
    if account.revoked_at.is_some() || !account.active {
        return Err(Error::conflict(
            "SERVICE_ACCOUNT_REVOKED",
            "Esta clave se revocó y no se puede renovar. Crea otra.",
        ));
    }
    held(tx, &account.scopes)?;
    let (now, week) = (tx.now(), tx.now() + chrono::TimeDelta::days(OVERLAP));
    tx.run(
        "INSERT OR REPLACE INTO identity_api_client_earlier
         SELECT api_client_id, token_verifier, ?2 FROM identity_api_client WHERE api_client_id = ?1",
        (id, account.expires_at.min(week)),
    )?;
    let expires = now + chrono::TimeDelta::days(body.expires_in_days.into());
    let mut record: serde_json::Value = tx
        .doc("SELECT payload_json FROM identity_api_client WHERE api_client_id = ?", [id])?
        .ok_or_else(missing)?;
    record["expires_at"] = json!(expires);
    tx.run(
        "UPDATE identity_api_client SET token_verifier = ?, expires_at = ?, payload_json = ?
         WHERE tenant_id = ? AND api_client_id = ?",
        (verifier, expires, canonical(&record), tenant, id),
    )?;
    tx.run(
        "UPDATE identity_service_account SET created_by = ?, reason = ? WHERE api_client_id = ?",
        (tx.principal_id()?, &body.reason, id),
    )?;
    remember(tx, tenant, key, Action::Renew, &request, id, &body.reason)
}

/// Until when the earlier secret of a renewed key works.
pub(crate) fn earlier(tx: &Tx, id: &str) -> Result<Option<At>> {
    let sql = "SELECT until FROM identity_api_client_earlier WHERE api_client_id = ? AND until > ?";
    tx.value(sql, (id, tx.now()))
}

pub fn revoke(tx: &Tx, id: &str, body: &RevokeAccount, key: &Key) -> Result<Receipt> {
    let tenant = manager(tx)?;
    let request = json!({"api_client_id": id, "reason": body.reason});
    if let Some(done) = replay(tx, tenant, key, Action::Revoke, &request)? {
        return Ok(done);
    }
    tx.require("api_client:revoke")?;
    let account = get(tx, id)?;
    if account.revoked_at.is_none() {
        let mut record: serde_json::Value = tx
            .doc("SELECT payload_json FROM identity_api_client WHERE api_client_id = ?", [id])?
            .ok_or_else(missing)?;
        record["active"] = json!(false);
        record["revoked_at"] = json!(tx.now());
        tx.run(
            "UPDATE identity_api_client SET active = 0, revoked_at = ?, payload_json = ?
             WHERE tenant_id = ? AND api_client_id = ?",
            (tx.now(), canonical(&record), tenant, id),
        )?;
        tx.run(
            "UPDATE identity_principal SET active = 0 WHERE tenant_id = ? AND principal_id = ?",
            (tenant, id),
        )?;
    }
    remember(tx, tenant, key, Action::Revoke, &request, id, &body.reason)
}

pub fn get(tx: &Tx, id: &str) -> Result<ServiceAccount> {
    one(tx, manager(tx)?, id)?.ok_or_else(missing)
}

pub fn list(tx: &Tx, limit: usize, offset: usize) -> Result<Vec<ServiceAccount>> {
    let tenant = manager(tx)?;
    let tail = "s.tenant_id = ? ORDER BY s.api_client_id DESC LIMIT ? OFFSET ?";
    select(tx, tail, (tenant, limit as i64, offset as i64))
}

/// Keys that nobody revoked or, with `revoked`, the last ones that someone did.
pub(crate) fn recent(tx: &Tx, revoked: bool) -> Result<Vec<ServiceAccount>> {
    let tenant = manager(tx)?;
    let tail = "s.tenant_id = ? AND (c.revoked_at IS NOT NULL) = ?
                ORDER BY c.revoked_at DESC, c.created_at DESC, c.api_client_id LIMIT 200";
    select(tx, tail, (tenant, revoked))
}

/// What the command with this key did, for a program that lost its answer.
pub fn operation(tx: &Tx, key: &str) -> Result<Receipt> {
    let tenant = manager(tx)?;
    let (action, _, id) = stored(tx, tenant, key)?.ok_or_else(unknown)?;
    Ok(Receipt { action, account: one(tx, tenant, &id)?.ok_or_else(missing)?, replayed: true })
}

fn missing() -> Error {
    Error::missing("NOT_FOUND", "Esa clave no existe en este espacio.")
}

/// The workspace whose keys the caller may manage. A key can never manage others.
fn manager<'t>(tx: &'t Tx) -> Result<&'t str> {
    tx.require("service_account:manage")?;
    let tenant = tx.tenant()?;
    if one(tx, tenant, tx.principal_id()?)?.is_some() {
        return Err(Error::forbidden("FORBIDDEN", "Una clave no puede administrar otras claves."));
    }
    if !open(tx, tenant)? {
        return Err(Error::forbidden("FORBIDDEN", "Este espacio de trabajo está cerrado."));
    }
    Ok(tenant)
}

fn open(tx: &Tx, tenant: &str) -> Result<bool> {
    let sql = "SELECT 1 FROM identity_tenant WHERE tenant_id = ? AND status = 'active'";
    tx.exists(sql, [tenant])
}

fn unknown() -> Error {
    Error::missing("NOT_FOUND", "Ninguna solicitud tuya con esa clave terminó.")
}

fn stored(tx: &Tx, tenant: &str, key: &str) -> Result<Option<(Action, String, String)>> {
    let found = tx.one(
        "SELECT principal_id, action, request_hash, api_client_id
         FROM identity_service_account_operation WHERE tenant_id = ? AND key_hash = ?",
        (tenant, sha256(key)),
        |row| Ok((row.get::<_, String>(0)?, (row.get(1)?, row.get(2)?, row.get(3)?))),
    )?;
    match found {
        Some((person, _)) if person != tx.principal_id()? => Err(unknown()),
        found => Ok(found.map(|(_, operation)| operation)),
    }
}

fn replay(
    tx: &Tx,
    tenant: &str,
    key: &Key,
    action: Action,
    request: &serde_json::Value,
) -> Result<Option<Receipt>> {
    let Some((done, hash, id)) = stored(tx, tenant, key.as_str())? else { return Ok(None) };
    if done != action || hash != digest(request) {
        return Err(Error::conflict(
            "SERVICE_ACCOUNT_KEY_CONFLICT",
            "Esa clave de solicitud ya se usó para otra cosa.",
        ));
    }
    Ok(Some(Receipt { action, account: get(tx, &id)?, replayed: true }))
}

fn remember(
    tx: &Tx,
    tenant: &str,
    key: &Key,
    action: Action,
    request: &serde_json::Value,
    id: &str,
    reason: &str,
) -> Result<Receipt> {
    tx.run(
        "INSERT INTO identity_service_account_operation
         (tenant_id, key_hash, principal_id, request_hash, action, api_client_id)
         VALUES (?, ?, ?, ?, ?, ?)",
        (tenant, sha256(key.as_str()), tx.principal_id()?, digest(request), action, id),
    )?;
    let account = get(tx, id)?;
    let kind = format!("service_account_{action}");
    tx.audit(
        Event::new(&kind, "service_account:manage", "service_account", id)
            .reason("scoped_service_account")
            .meta("scopes", &account.scopes)
            .meta("expires_at", account.expires_at)
            .meta("reason", reason),
    )?;
    Ok(Receipt { action, account, replayed: false })
}

/// A key as stored, before deciding whether it works.
struct Stored {
    account: ServiceAccount,
    /// Scopes, permissions and roles are three copies of one decision and must agree.
    consistent: bool,
}

fn one(tx: &Tx, tenant: &str, id: &str) -> Result<Option<ServiceAccount>> {
    let found = select(tx, "s.tenant_id = ? AND s.api_client_id = ?", (tenant, id))?;
    Ok(found.into_iter().next())
}

fn select(tx: &Tx, tail: &str, params: impl Params) -> Result<Vec<ServiceAccount>> {
    let rows = tx.all(
        &format!(
            "SELECT c.api_client_id, s.tenant_id, c.display_name, s.scopes_json, s.created_by,
                c.created_at, c.expires_at, c.revoked_at, c.active AND p.active,
                p.permissions_json, p.principal_type = 'api_client' AND p.tenant_id = s.tenant_id
                    AND c.tenant_id = s.tenant_id AND p.roles_json = '[]' AND c.roles_json = '[]'
             FROM identity_service_account s
             JOIN identity_api_client c ON c.api_client_id = s.api_client_id
             JOIN identity_principal p ON p.principal_id = s.api_client_id WHERE {tail}"
        ),
        params,
        |row| {
            let scopes: String = row.get(3)?;
            let approved: Vec<Scope> = serde_json::from_str(&scopes).unwrap_or_default();
            let held: String = row.get(9)?;
            let mut held: Vec<Scope> = serde_json::from_str(&held).unwrap_or_default();
            held.sort_by_key(|scope| scope.as_str());
            let mut sorted = approved.clone();
            sorted.sort_by_key(|scope| scope.as_str());
            Ok(Stored {
                consistent: row.get(10)? && !approved.is_empty() && sorted == held,
                account: ServiceAccount {
                    api_client_id: row.get(0)?,
                    tenant_id: row.get(1)?,
                    display_name: row.get(2)?,
                    scopes: approved,
                    created_by: row.get(4)?,
                    created_at: row.get(5)?,
                    expires_at: row.get(6)?,
                    revoked_at: row.get(7)?,
                    active: row.get(8)?,
                    usable: false,
                    blocked_reason: None,
                },
            })
        },
    )?;
    rows.into_iter().map(|stored| judge(tx, stored)).collect()
}

fn judge(tx: &Tx, stored: Stored) -> Result<ServiceAccount> {
    let mut account = stored.account;
    account.blocked_reason = if !account.active || account.revoked_at.is_some() {
        Some(Blocked::Revoked)
    } else if account.expires_at <= tx.now() {
        Some(Blocked::Expired)
    } else if !open(tx, &account.tenant_id)? {
        Some(Blocked::TenantInactive)
    } else if !stored.consistent {
        Some(Blocked::ScopeDrift)
    } else if !grants(tx, &account)? {
        Some(Blocked::IssuerAuthority)
    } else {
        None
    };
    account.usable = account.blocked_reason.is_none();
    Ok(account)
}

/// Whether the person who created a key could still create it today.
fn grants(tx: &Tx, account: &ServiceAccount) -> Result<bool> {
    let permissions: Option<Vec<String>> = tx.doc(
        "SELECT permissions_json FROM identity_principal p
         WHERE principal_id = ?1 AND tenant_id = ?2 AND active = 1
           AND NOT EXISTS (SELECT 1 FROM identity_service_account s
                           WHERE s.api_client_id = p.principal_id)
           AND (principal_type <> 'api_client' OR EXISTS (
                SELECT 1 FROM identity_api_client c
                WHERE c.api_client_id = p.principal_id AND c.active = 1 AND c.revoked_at IS NULL
                  AND (c.expires_at IS NULL
                       OR cpdi_utc_deadline(c.expires_at) > cpdi_utc_deadline(?3))))",
        (&account.created_by, &account.tenant_id, tx.now()),
    )?;
    let Some(held) = permissions else { return Ok(false) };
    let holds = |needed: &str| held.iter().any(|one| one == "*" || one == needed);
    Ok(holds("service_account:manage") && account.scopes.iter().all(|scope| holds(scope.as_str())))
}

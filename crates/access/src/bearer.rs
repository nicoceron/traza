//! Programs that call the API with `Authorization: Bearer`.

use http::{header, request::Parts};
use tokio::sync::Semaphore;
use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result};
use traza_web::{App, Req, Via, Viewer};

use crate::{accounts, workspace};

/// Checking a key is slow on purpose. This many run at once, so wrong keys sent in bulk cannot
/// take every processor.
static CHECKS: Semaphore = Semaphore::const_new(16);

/// The key a request carries. It works for the API and nothing else. A page says so instead of
/// ignoring it, because on this computer whoever brings no key counts as the owner.
pub(crate) fn sent(request: &Parts) -> Result<Option<&str>> {
    let Some(value) = request.headers.get(header::AUTHORIZATION) else { return Ok(None) };
    let text = value.to_str().unwrap_or_default().trim();
    let (scheme, token) = text.split_once(' ').unwrap_or((text, ""));
    if !scheme.eq_ignore_ascii_case("bearer") {
        return Ok(None);
    }
    let token = token.trim();
    if token.is_empty() {
        return Err(Error::unauthorized("BEARER_REQUIRED", "La solicitud no trae ninguna clave."));
    }
    if !Req::is_api(request.uri.path()) {
        return Err(Error::forbidden(
            "BEARER_FOR_API_ONLY",
            "Una clave sirve en las direcciones que empiezan por /v1/ y no en las páginas.",
        ));
    }
    Ok(Some(token))
}

fn invalid() -> Error {
    Error::unauthorized("UNAUTHORIZED", "La clave no existe, venció o fue revocada.")
}

/// Who a key belongs to. Nothing in the answer says which part of a wrong key was wrong.
pub(crate) fn identify(app: &App, token: &str, trace: &str) -> Result<Viewer> {
    let (client, secret) = token.split_once('.').ok_or_else(invalid)?;
    if client.is_empty() || client.len() > 160 || !(16..=256).contains(&secret.len()) {
        return Err(invalid());
    }
    let nobody = Actor::public(trace);
    let verifier = app.db.read(&nobody, |tx| verifier(tx, client))?;
    {
        let _slot = CHECKS.try_acquire().map_err(|_| {
            Error::unavailable(
                "BEARER_VERIFICATION_BUSY",
                "Hay muchas claves por comprobar. Intenta de nuevo en un momento.",
            )
        })?;
        if !tokio::task::block_in_place(|| app.pepper.matches(client, token, &verifier)) {
            return Err(invalid());
        }
    }
    // The check took a moment, and someone may have revoked the key meanwhile.
    app.db.read(&nobody, |tx| {
        if self::verifier(tx, client)? != verifier {
            return Err(invalid());
        }
        viewer(tx, client)
    })
}

/// What to compare a key with, while the key and its owner are still active.
fn verifier(tx: &Tx, client: &str) -> Result<String> {
    let (verifier, expires) = tx
        .one(
            "SELECT c.token_verifier, c.expires_at FROM identity_api_client c
             JOIN identity_principal p ON p.principal_id = c.api_client_id
             WHERE c.api_client_id = ? AND c.active = 1 AND c.revoked_at IS NULL AND p.active = 1",
            [client],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, Option<At>>(1)?)),
        )?
        .ok_or_else(invalid)?;
    if expires.is_some_and(|end| end <= tx.now()) { Err(invalid()) } else { Ok(verifier) }
}

fn viewer(tx: &Tx, client: &str) -> Result<Viewer> {
    let tenant: Option<String> =
        tx.value("SELECT tenant_id FROM identity_api_client WHERE api_client_id = ?", [client])?;
    let tenant = tenant.ok_or_else(invalid)?;
    let own = tx.as_person(client, &tenant)?;
    if accounts::behind(&own)?.is_some_and(|account| !account.usable) {
        return Err(Error::unauthorized(
            "SERVICE_ACCOUNT_INACTIVE",
            "Esta clave dejó de funcionar. Pide otra a quien administra el espacio.",
        ));
    }
    let principal = own.principal()?;
    Ok(Viewer {
        principal: principal.principal_id.clone(),
        name: own.name_of(client)?,
        email: None,
        workspace: workspace::name(&own, &tenant)?,
        roles: principal.roles.clone(),
        permissions: principal.permissions.clone(),
        tenant: Some(tenant),
        via: Via::Bearer,
        csrf: None,
        suspended: false,
        news: None,
    })
}

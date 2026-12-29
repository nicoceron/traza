//! Who is calling, in the installations that people reach from other computers.

use http::request::Parts;
use traza_db::{Actor, Tx};
use traza_kit::Result;
use traza_web::{App, Gate, Req, Via, Viewer};

use crate::{
    bearer,
    billing::Billing,
    connect, leaving, plan,
    session::{self, Jar, Session},
    workspace,
};

/// An installation behind a public address: people enter with their account of a provider,
/// programs with a key, and workspaces that pay need a subscription to change anything.
pub struct HostedGate;

/// An installation that a team shares on its own network. People enter with a one-time link,
/// see [`crate::link::issue`], and nobody pays.
pub struct LinkGate;

impl Gate for HostedGate {
    fn identify(&self, app: &App, request: &Parts, trace: &str) -> Result<Option<Viewer>> {
        let viewer = identify(app, request, trace)?;
        Ok(viewer.map(|viewer| leaving::tell(app, Billing::look(app, viewer))))
    }

    fn admits(&self, app: &App, viewer: &Viewer, path: &str) -> Result<()> {
        connect::by_hand(app, viewer, path)?;
        Billing::admits(app, viewer, path)
    }

    fn counts(&self, app: &App, viewer: &Viewer, path: &str) -> Result<()> {
        plan::count_call(app, viewer, path)
    }

    fn hears(&self, app: &App, viewer: &Viewer, did: &str, status: u16) {
        connect::hears(app, viewer, did, status);
    }

    fn works(&self, app: &App, tenant: &str) -> bool {
        open(app, tenant) && Billing::works(app, tenant)
    }
}

impl Gate for LinkGate {
    fn identify(&self, app: &App, request: &Parts, trace: &str) -> Result<Option<Viewer>> {
        Ok(identify(app, request, trace)?.map(|viewer| leaving::tell(app, viewer)))
    }

    fn admits(&self, app: &App, viewer: &Viewer, path: &str) -> Result<()> {
        connect::by_hand(app, viewer, path)
    }

    fn hears(&self, app: &App, viewer: &Viewer, did: &str, status: u16) {
        connect::hears(app, viewer, did, status);
    }

    fn works(&self, app: &App, tenant: &str) -> bool {
        open(app, tenant)
    }
}

/// Whether people can enter a workspace. Nothing new is written in one that closed.
fn open(app: &App, tenant: &str) -> bool {
    let sql = "SELECT 1 FROM identity_tenant WHERE tenant_id = ? AND status = 'active'";
    app.db.read(&Actor::system("gate"), |tx| tx.exists(sql, [tenant])).unwrap_or(false)
}

fn identify(app: &App, request: &Parts, trace: &str) -> Result<Option<Viewer>> {
    if let Some(token) = bearer::sent(request)? {
        return bearer::identify(app, token, trace).map(Some);
    }
    let Some(token) = Jar::Session.read(&app.cfg.origin, &request.headers) else {
        return Ok(None);
    };
    let found = app.db.read(&Actor::public(trace), |tx| {
        let Some(session) = session::find(tx, &token)? else { return Ok(None) };
        let viewer = viewer(tx, &session)?;
        Ok(Some((session, viewer)))
    })?;
    // An old cookie means that nobody has signed in, and not that something is wrong.
    let Some((session, viewer)) = found else { return Ok(None) };
    if !request.method.is_safe() && needs_token(request.uri.path()) {
        session::check_csrf(&session, &request.headers)?;
    }
    Ok(Some(viewer))
}

/// Whether a change must carry the token of the session. The forms of the pages are protected
/// by the origin check of every request. These operations do not act for the session: signing
/// in starts another one, a payment notice is signed, and shared reports and files requested
/// from third parties bring their own credential.
fn needs_token(path: &str) -> bool {
    Req::is_api(path)
        && !matches!(path, "/v1/auth/login" | "/v1/billing/webhook")
        && !path.starts_with("/v1/shared/")
        && !path.starts_with("/v1/submissions/")
}

fn viewer(tx: &Tx, session: &Session) -> Result<Viewer> {
    let own = tx.as_person(&session.principal, &session.tenant)?;
    let principal = own.principal()?;
    let email = tx.value(
        "SELECT email FROM identity_membership WHERE principal_id = ?",
        [&session.principal],
    )?;
    Ok(Viewer {
        principal: principal.principal_id.clone(),
        tenant: Some(session.tenant.clone()),
        name: own.name_of(&session.principal)?,
        email,
        workspace: workspace::name(&own, &session.tenant)?,
        roles: principal.roles.clone(),
        permissions: principal.permissions.clone(),
        via: Via::Session,
        csrf: Some(session.csrf.clone()),
        suspended: false,
        news: None,
        through: None,
    })
}

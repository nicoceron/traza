//! The JSON contract of sign-in, people, keys, payments and health.

use axum::{body::Bytes, extract::State};
use http::{HeaderMap, Method, StatusCode, header};
use serde::Deserialize;
use serde_json::{Value, json};
use traza_kit::{At, Check, Error, Limit, Result, Rule, rule};
use traza_web::{
    Body, Caller, Created, Fault, Json, Key, Out, Path, Query, Req, Response, Routes, Shared,
    axum::{self, response::IntoResponse, routing},
    redirect, redirect_with,
};

use crate::{
    accounts::{self, CreateAccount, Issued, Receipt, RenewAccount, RevokeAccount, ServiceAccount},
    billing::{self, Billing},
    checkout::{self, Wanted},
    connect,
    health::Health,
    invites::{self, Invite, InviteMember, Invited},
    login::{self, Answer, Arrival, Motive, Start},
    members::{self, Member, UpdateMember},
    oidc::Provider,
    plan::plans,
    session::{self, Jar},
    ui,
    workspace::{self, Onboard},
};

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/auth/config", "identity.configuration", configuration)
        .api(POST, "/v1/auth/login", "identity.login", sign_in)
        .api(GET, "/v1/auth/callback", "identity.callback", callback)
        .api(GET, "/v1/auth/session", "identity.session", session)
        .api(POST, "/v1/auth/logout", "identity.logout", sign_out)
        .api(GET, "/v1/me", "identity.me", me)
        .api(GET, "/v1/identity/invites", "identity.invites", list_invites)
        .api(POST, "/v1/identity/invites", "identity.invite", invite)
        .api(
            POST,
            "/v1/identity/invites/{invite_id}/revoke",
            "identity.invite_revoke",
            revoke_invite,
        )
        .api(GET, "/v1/identity/members", "identity.members", list_members)
        .api(POST, "/v1/identity/members/{principal_id}", "identity.member_update", update_member)
        .api(POST, "/v1/identity/organizations", "identity.organization", onboard)
        .api(GET, "/v1/service-accounts", "service_accounts.list", list_accounts)
        .api(POST, "/v1/service-accounts", "service_accounts.create", create_account)
        .api(GET, "/v1/service-accounts/{client_id}", "service_accounts.get", account)
        .api(
            POST,
            "/v1/service-accounts/{client_id}/renew",
            "service_accounts.renew",
            renew_account,
        )
        .api(
            POST,
            "/v1/service-accounts/{client_id}/revoke",
            "service_accounts.revoke",
            revoke_account,
        )
        .api(
            GET,
            "/v1/service-account-operations/{key}",
            "service_accounts.operation",
            account_operation,
        )
        .api(GET, "/v1/auth/plan", "billing.plan", plan)
        .api(GET, "/v1/billing/status", "billing.status", billing_status)
        .api(POST, "/v1/billing/checkout", "billing.checkout", pay)
        .api(POST, "/v1/billing/portal", "billing.portal", portal)
        .api(POST, "/v1/billing/webhook", "billing.webhook", notice)
        // Address registered with Polar by the installations that already exist.
        .route("/api/polar/webhook", routing::post(notice))
        .api(GET, "/health/live", "health.live", live)
        .api(GET, "/health/ready", "health.ready", ready)
        .api(GET, "/health/startup", "health.startup", startup)
        .merge(connect::routes())
        .merge(ui::routes())
}

async fn configuration(State(app): State<Shared>) -> Json<Value> {
    Json(json!({"enabled": app.find::<Provider>().is_some()}))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct StartLogin {
    invite_token: Option<String>,
    #[serde(default)]
    signup: bool,
    tenant_id: Option<String>,
}

impl Check for StartLogin {
    fn check(&self) -> std::result::Result<(), Rule> {
        let shape = |token: &String| ui::is_token(token);
        rule!(
            self.invite_token.as_ref().is_none_or(shape),
            "INVITATION_TOKEN_INVALID",
            "invite_token"
        );
        let short = |tenant: &String| tenant.chars().count() <= 128;
        rule!(self.tenant_id.as_ref().is_none_or(short), "TEXT_TOO_LONG", "tenant_id");
        Ok(())
    }
}

async fn sign_in(
    State(app): State<Shared>,
    headers: HeaderMap,
    Body(body): Body<StartLogin>,
) -> Out<Response> {
    // Only a browser can use the cookie of the answer, and a browser always says where it is.
    if !headers.contains_key(header::ORIGIN) && !headers.contains_key("sec-fetch-site") {
        return Err(Error::forbidden(
            "SESSION_ORIGIN_DENIED",
            "Para entrar, abre Traza en el navegador.",
        )
        .into());
    }
    let start = Start {
        invite: body.invite_token,
        tenant: body.tenant_id,
        signup: body.signup,
        back: None,
    };
    let (address, cookie) = login::start(&app, start, &trace()).await?;
    let mut answer = Json(json!({"authorization_url": address})).into_response();
    answer.headers_mut().append(header::SET_COOKIE, cookie);
    Ok(answer)
}

pub(crate) fn trace() -> String {
    Req::current().map(|req| req.trace.clone()).unwrap_or_default()
}

/// Where the provider sends people back. It always answers with another page: what the provider
/// sent stays out of the history of the browser.
async fn callback(State(app): State<Shared>, headers: HeaderMap) -> Response {
    let query = Req::current().map(|req| req.query.clone()).unwrap_or_default();
    let mut answer = Answer::default();
    for (name, value) in url::form_urlencoded::parse(query.as_bytes()) {
        let slot = match name.as_ref() {
            "code" => &mut answer.code,
            "state" => &mut answer.state,
            "iss" => &mut answer.issuer,
            "error" => &mut answer.error,
            _ => continue,
        };
        *slot = Some(value.into_owned());
    }
    match login::finish(&app, &headers, answer, &trace()).await {
        Ok(arrival) => arrive(&app, arrival),
        Err(error) => {
            let motive = Motive::of(&error);
            match motive {
                Motive::Failed => tracing::error!(%error, "sign-in failed"),
                _ => tracing::warn!(code = error.code(), "sign-in refused"),
            }
            let mut response = redirect(format!("/entrar?motivo={motive}"));
            // An answer to an attempt that is not this one leaves the real one alone.
            if motive != Motive::Again {
                let old = Jar::SignIn.clear(&app.cfg.origin);
                response.headers_mut().append(header::SET_COOKIE, old);
            }
            response
        }
    }
}

/// Leaves someone inside, or in front of the choice that is missing.
pub(crate) fn arrive(app: &Shared, arrival: Arrival) -> Response {
    let origin = &app.cfg.origin;
    let mut response = match &arrival {
        Arrival::Inside { back, .. } => redirect(back),
        Arrival::Opened { back, trial: true, .. } => {
            let (plan, days) = plans().trial();
            redirect_with(
                back,
                format!("Listo. Tienes {days} días del plan {} para probar.", plan.name),
            )
        }
        Arrival::Opened { .. } => redirect("/suscripcion"),
        Arrival::Choosing(_) => redirect("/empezar"),
    };
    let cookies = match arrival {
        Arrival::Inside { token, .. } | Arrival::Opened { token, .. } => {
            vec![Jar::Session.keep(origin, &token, session::SECONDS), Jar::SignIn.clear(origin)]
        }
        Arrival::Choosing(secret) => {
            vec![Jar::SignIn.keep(origin, &secret, login::CHOOSING * 60)]
        }
    };
    for cookie in cookies {
        response.headers_mut().append(header::SET_COOKIE, cookie);
    }
    response
}

/// The identity behind a request, as the contract writes it.
fn principal(caller: &Caller) -> Result<Value> {
    caller.read(|tx| {
        let principal = tx.principal()?;
        Ok(json!({
            "principal_id": principal.principal_id,
            "principal_type": principal.principal_type,
            "tenant_id": principal.tenant_id,
            "roles": principal.roles,
            "permissions": principal.permissions,
            "active": true,
            "authenticated_at": At::now(),
        }))
    })
}

async fn me(caller: Caller) -> Out<Json<Value>> {
    Ok(Json(principal(&caller)?))
}

fn no_session() -> Error {
    Error::unauthorized("SESSION_INVALID", "Tu sesión terminó. Entra de nuevo.")
}

async fn session(
    caller: std::result::Result<Caller, Fault>,
    headers: HeaderMap,
) -> Out<Json<Value>> {
    let caller = caller.map_err(|_| no_session())?;
    let token = Jar::Session.read(&caller.cfg.origin, &headers).ok_or_else(no_session)?;
    let session = caller.read(|tx| session::find(tx, &token))?.ok_or_else(no_session)?;
    Ok(Json(json!({
        "principal": principal(&caller)?,
        "csrf_token": session.csrf,
        "expires_at": session.expires_at,
    })))
}

async fn sign_out(State(app): State<Shared>, headers: HeaderMap) -> Out<Response> {
    let mut answer = Json(json!({"signed_out": true})).into_response();
    answer.headers_mut().append(header::SET_COOKIE, leave(&app, &headers)?);
    Ok(answer)
}

/// Ends the session of this browser and answers with the cookie that erases it. Leaving twice,
/// or after the session expired, is not a mistake.
pub(crate) fn leave(app: &Shared, headers: &HeaderMap) -> Result<http::HeaderValue> {
    let origin = &app.cfg.origin;
    if let Some(token) = Jar::Session.read(origin, headers) {
        let nobody = traza_db::Actor::public(&trace());
        app.db.write(&nobody, |tx| session::end(tx, &token))?;
    }
    Ok(Jar::Session.clear(origin))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Part {
    #[serde(default)]
    limit: Limit<50, 100>,
    #[serde(default)]
    offset: usize,
}

impl Check for Part {
    fn check(&self) -> std::result::Result<(), Rule> {
        rule!(self.offset <= 100_000, "LIMIT_INVALID", "offset");
        Ok(())
    }
}

async fn list_invites(caller: Caller, Query(part): Query<Part>) -> Out<Json<Vec<Invite>>> {
    Ok(Json(caller.read(|tx| invites::list(tx, *part.limit, part.offset))?))
}

async fn invite(caller: Caller, _: Key, Body(body): Body<InviteMember>) -> Out<Created<Invited>> {
    Ok(Created(caller.write(|tx| invites::create(tx, &body))?))
}

async fn revoke_invite(caller: Caller, Path(id): Path<String>, _: Key) -> Out<Json<Invite>> {
    Ok(Json(caller.write(|tx| invites::revoke(tx, &id))?))
}

async fn list_members(caller: Caller, Query(part): Query<Part>) -> Out<Json<Vec<Member>>> {
    Ok(Json(caller.read(|tx| members::list(tx, *part.limit, part.offset))?))
}

async fn update_member(
    caller: Caller,
    Path(id): Path<String>,
    _: Key,
    Body(body): Body<UpdateMember>,
) -> Out<Json<Member>> {
    Ok(Json(caller.write(|tx| members::update(tx, &id, &body))?))
}

async fn onboard(caller: Caller, _: Key, Body(body): Body<Onboard>) -> Out<Created<Invited>> {
    Ok(Created(caller.write(|tx| workspace::onboard(tx, &body))?))
}

async fn list_accounts(caller: Caller, Query(part): Query<Part>) -> Out<Json<Vec<ServiceAccount>>> {
    Ok(Json(caller.read(|tx| accounts::list(tx, *part.limit, part.offset))?))
}

async fn create_account(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<CreateAccount>,
) -> Out<Response> {
    let issued = accounts::create(&caller, &body, &key)?;
    let status = if issued.receipt.replayed { StatusCode::OK } else { StatusCode::CREATED };
    Ok((status, Json(issued)).into_response())
}

async fn account(caller: Caller, Path(id): Path<String>) -> Out<Json<ServiceAccount>> {
    Ok(Json(caller.read(|tx| accounts::get(tx, &id))?))
}

async fn renew_account(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<RenewAccount>,
) -> Out<Json<Issued>> {
    Ok(Json(accounts::renew(&caller, &id, &body, &key)?))
}

async fn revoke_account(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<RevokeAccount>,
) -> Out<Json<Receipt>> {
    Ok(Json(caller.write(|tx| accounts::revoke(tx, &id, &body, &key))?))
}

async fn account_operation(caller: Caller, Path(key): Path<String>) -> Out<Json<Receipt>> {
    Ok(Json(caller.read(|tx| accounts::operation(tx, &key))?))
}

async fn plan(State(app): State<Shared>) -> Json<Value> {
    Json(billing::offer(&app).await)
}

async fn billing_status(caller: Caller) -> Out<Json<Value>> {
    let billing = checkout::configured(&caller)?;
    let Some(account) = checkout::own_account(&caller)? else {
        return Ok(Json(json!({"status": "managed", "access": true, "owner": false})));
    };
    let mut answer = billing.standing(&account, false).await?.json();
    answer["owner"] = json!(checkout::manages(&caller, &account));
    Ok(Json(answer))
}

async fn pay(caller: Caller, _: Key, Query(wanted): Query<Wanted>) -> Out<Json<Value>> {
    Ok(Json(json!({"url": checkout::checkout(&caller, wanted.choice()).await?})))
}

async fn portal(caller: Caller, _: Key) -> Out<Json<Value>> {
    Ok(Json(json!({"url": checkout::portal(&caller).await?})))
}

async fn notice(State(app): State<Shared>, headers: HeaderMap, body: Bytes) -> Out<Json<Value>> {
    app.find::<Billing>().ok_or_else(billing::unavailable)?.notice(&headers, &body)?;
    Ok(Json(json!({"received": true})))
}

async fn live(State(app): State<Shared>) -> Json<Value> {
    Json(Health::live(&app))
}

async fn ready(State(app): State<Shared>) -> Response {
    state(Health::ready(&app).await)
}

async fn startup(State(app): State<Shared>) -> Response {
    state(Health::startup(&app).await)
}

fn state((good, body): (bool, Value)) -> Response {
    let status = if good { StatusCode::OK } else { StatusCode::SERVICE_UNAVAILABLE };
    (status, Json(body)).into_response()
}

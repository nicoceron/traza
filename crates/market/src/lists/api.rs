use http::Method;
use serde::Deserialize;
use serde_json::Value;
use traza_cases::{
    Cases,
    work::{AtRevision, Revision},
};
use traza_kit::{Digest, Str, choice, unchecked};
use traza_source::capability;
use traza_web::{Body, Caller, Json, Key, Out, Path, Query, Routes};

use super::{
    execution::Operation,
    published,
    run::{self, Reach, check_case},
};

pub fn routes() -> Routes {
    const OPERATION: &str = "/v1/screening-operations/{operation_key}";
    Routes::new()
        .api(Method::GET, "/v1/organizations/screening", "organizations.screening", organizations)
        .api(Method::POST, "/v1/workflows/{case_id}/screening", "workflows.screening", screening)
        .api(Method::GET, OPERATION, "workflows.screening.operation", operation)
        .api(
            Method::POST,
            &format!("{OPERATION}/reconcile"),
            "workflows.screening.reconcile",
            reconcile,
        )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Named {
    name: Str<3, 160>,
}
unchecked!(Named);

async fn organizations(caller: Caller, Query(query): Query<Named>) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    capability::require(&caller.app, capability::SCREENING)?;
    let answer = published::organizations(&caller.app, &query.name).await?;
    capability::require(&caller.app, capability::SCREENING)?;
    Ok(Json(answer))
}

async fn screening(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<AtRevision>,
) -> Out<Json<Revision>> {
    let done = check_case(&caller, &case, body.expected_revision, &key, Reach::Published).await?;
    Ok(Json(done))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    request_sha256: Digest,
}
unchecked!(Asked);

async fn operation(
    caller: Caller,
    Path(key): Path<String>,
    Query(query): Query<Asked>,
) -> Out<Json<Operation>> {
    let key = traza_db::Key::new(key)?;
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| run::operation(tx, cases, &key, &query.request_sha256))?))
}

choice! {
    enum Action {
        Reconcile = "reconcile" => "Revisar",
        Cancel = "cancel" => "Cancelar",
    }
}

fn review() -> Action {
    Action::Reconcile
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Closing {
    #[serde(default = "review")]
    action: Action,
    request_sha256: Digest,
}
unchecked!(Closing);

async fn reconcile(
    caller: Caller,
    Path(key): Path<String>,
    Body(body): Body<Closing>,
) -> Out<Json<Operation>> {
    let key = traza_db::Key::new(key)?;
    let cases = caller.get::<Cases>();
    let cancel = body.action == Action::Cancel;
    Ok(Json(caller.write(|tx| run::reconcile(tx, cases, &key, &body.request_sha256, cancel))?))
}

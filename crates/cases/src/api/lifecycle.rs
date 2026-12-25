//! How long cases are kept, holds, and closing the workspace.

use serde_json::Value;
use traza_web::{Body, Caller, Json, Key, Out, Path, Routes};

use super::{GET, POST};
use crate::{
    lifecycle::{self, ChangeHold, ChangeLifecycle, Lifecycle},
    offboard::{self, CloseWorkspace, Closed},
    retention::{self, RetentionPlan},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/lifecycle/cases/{case_id}", "lifecycle.get", get)
        .api(POST, "/v1/lifecycle/cases/{case_id}", "lifecycle.update", update)
        .api(POST, "/v1/lifecycle/cases/{case_id}/holds", "lifecycle.hold", hold)
        .api(
            POST,
            "/v1/lifecycle/cases/{case_id}/holds/{hold_id}/release",
            "lifecycle.hold_release",
            release,
        )
        .api(
            GET,
            "/v1/lifecycle/cases/{case_id}/retention-plan",
            "lifecycle.retention_plan",
            retention_plan,
        )
        .api(POST, "/v1/lifecycle/workspace/offboard", "lifecycle.offboard", offboard)
        .api(GET, "/v1/lifecycle/operations/{key}", "lifecycle.operation", operation)
}

async fn get(caller: Caller, Path(case): Path<String>) -> Out<Json<Lifecycle>> {
    Ok(Json(caller.read(|tx| lifecycle::get(tx, &case))?))
}

async fn update(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<ChangeLifecycle>,
) -> Out<Json<Lifecycle>> {
    Ok(Json(caller.write(|tx| lifecycle::update(tx, &case, &body, &key))?))
}

async fn hold(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<ChangeHold>,
) -> Out<Json<Lifecycle>> {
    Ok(Json(caller.write(|tx| lifecycle::hold(tx, &case, &body, &key))?))
}

async fn release(
    caller: Caller,
    Path((case, hold)): Path<(String, String)>,
    Key(key): Key,
    Body(body): Body<ChangeHold>,
) -> Out<Json<Lifecycle>> {
    Ok(Json(caller.write(|tx| lifecycle::release(tx, &case, &hold, &body, &key))?))
}

async fn retention_plan(caller: Caller, Path(case): Path<String>) -> Out<Json<RetentionPlan>> {
    Ok(Json(caller.read(|tx| retention::plan(tx, &case))?))
}

async fn offboard(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<CloseWorkspace>,
) -> Out<Json<Closed>> {
    offboard::settled(&caller).await?;
    Ok(Json(caller.write(|tx| offboard::close(tx, &body, &key))?))
}

async fn operation(caller: Caller, Path(key): Path<String>) -> Out<Json<Value>> {
    Ok(Json(caller.read(|tx| lifecycle::operation(tx, &key))?))
}

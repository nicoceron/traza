//! Operations of scenarios.

use http::Method;
use traza_cases::{Cases, work::Revision};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Routes};

use super::{
    Evaluation, Scenario, evaluate,
    work::{self, CompareKept, Comparison, EditPreview, Revise, SaveScenario},
};
use crate::api::no_parameters;

const PARAMETERS: &str = "QUERY_PARAMETER_INVALID";

pub fn routes() -> Routes {
    let post = || Method::POST;
    Routes::new()
        .api(post(), "/v1/scenarios/evaluate", "scenarios.evaluate", calculate)
        .api(post(), "/v1/scenarios", "scenarios.save", save)
        .api(
            post(),
            "/v1/workflows/{case_id}/scenario-preview",
            "scenarios.edit_preview",
            edit_preview,
        )
        .api(
            post(),
            "/v1/workflows/{case_id}/scenario-comparison",
            "scenarios.compare_retained",
            compare,
        )
        .api(post(), "/v1/workflows/{case_id}/scenario", "scenarios.revise", revise)
}

async fn calculate(caller: Caller, Body(body): Body<Scenario>) -> Out<Json<Evaluation>> {
    no_parameters(PARAMETERS)?;
    caller.require("case:read")?;
    Ok(Json(evaluate(&body)?))
}

async fn save(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<SaveScenario>,
) -> Out<Created<Revision>> {
    no_parameters(PARAMETERS)?;
    caller.require("case:create")?;
    Ok(Created(work::save(&caller, &body, &key)?))
}

async fn edit_preview(
    caller: Caller,
    Path(case): Path<String>,
    Body(body): Body<EditPreview>,
) -> Out<Json<Comparison>> {
    no_parameters(PARAMETERS)?;
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| work::preview(tx, cases, &case, &body))?))
}

async fn compare(
    caller: Caller,
    Path(case): Path<String>,
    Body(body): Body<CompareKept>,
) -> Out<Json<Comparison>> {
    no_parameters(PARAMETERS)?;
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| work::compare(tx, cases, &case, &body))?))
}

async fn revise(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<Revise>,
) -> Out<Json<Revision>> {
    no_parameters(PARAMETERS)?;
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| work::revise(tx, cases, &case, &body, &key))?))
}

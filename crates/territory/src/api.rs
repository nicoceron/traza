//! The JSON contract of places, sector questions and surveys.

use chrono::NaiveDate;
use http::Method;
use serde::Deserialize;
use serde_json::Value;
use traza_kit::{Error, Page, Result, unchecked};
use traza_source::capability;
use traza_web::{Caller, Fault, Json, Out, Path, Query, Req, Routes};

use crate::{
    brief,
    places::{self, Search, Unit},
    profile::{self, Profile},
    recipes::{self, Answer},
    scenario,
    surveys::{self, Figures, StudyDetail, StudyPage, Within},
};

pub fn routes() -> Routes {
    let get = || Method::GET;
    Routes::new()
        .api(get(), "/v1/geographies", "geographies.search", search_places)
        .api(get(), "/v1/geographies/{geography_id}/profile", "geographies.profile", place_profile)
        .api(get(), "/v1/decisions", "decisions.list", sector_questions)
        .api(get(), "/v1/decisions/{recipe_id}", "decisions.read", sector_answer)
        .api(get(), "/v1/surveys", "surveys.search", search_surveys)
        .api(get(), "/v1/surveys/{study_id}", "surveys.get", open_survey)
        .api(get(), "/v1/surveys/{study_id}/indicators", "surveys.indicators", survey_figures)
        .merge(brief::api::routes())
        .merge(scenario::api::routes())
}

/// Query parameters that answer with the code of their operation when one is unknown or
/// repeated.
pub fn parameters<T>(query: Result<Query<T>, Fault>, code: &'static str) -> Result<T> {
    match query {
        Ok(Query(query)) => Ok(query),
        Err(Fault(error)) if error.is("PARAMETERS_INVALID") => Err(unexpected(code)),
        Err(Fault(error)) => Err(error),
    }
}

/// Refuses an address with parameters in an operation that takes none.
pub fn no_parameters(code: &'static str) -> Result<()> {
    if Req::current().is_none_or(|req| req.query.is_empty()) {
        Ok(())
    } else {
        Err(unexpected(code))
    }
}

fn unexpected(code: &'static str) -> Error {
    Error::invalid(code, "La dirección trae parámetros que esta consulta no acepta.")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AsOf {
    as_of: Option<NaiveDate>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    department: String,
    year: i32,
}
unchecked!(AsOf, Asked);

async fn search_places(caller: Caller, Query(q): Query<Search>) -> Out<Json<Page<Unit>>> {
    caller.require("geography:read")?;
    Ok(Json(places::search(&q)?))
}

async fn place_profile(
    caller: Caller,
    Path(geography_id): Path<String>,
    Query(q): Query<AsOf>,
) -> Out<Json<Profile>> {
    caller.require("geography:read")?;
    Ok(Json(profile::find(&geography_id, q.as_of)?))
}

async fn sector_questions(caller: Caller) -> Out<Json<Value>> {
    caller.require("geography:read")?;
    Ok(Json(recipes::catalog()))
}

async fn sector_answer(
    caller: Caller,
    Path(recipe_id): Path<String>,
    query: Result<Query<Asked>, Fault>,
) -> Out<Json<Answer>> {
    let asked = parameters(query, "DECISION_PARAMETERS_INVALID")?;
    Ok(Json(ask(&caller, &recipe_id, &asked.department, asked.year).await?))
}

/// Answers a sector question while its source is in service.
pub async fn ask(caller: &Caller, recipe: &str, department: &str, year: i32) -> Result<Answer> {
    caller.require("geography:read")?;
    capability::require(&caller.app, capability::DECISIONS)?;
    let answer = recipes::read(&caller.app, recipe, department, year).await?;
    capability::require(&caller.app, capability::DECISIONS)?;
    Ok(answer)
}

fn may_read_surveys(caller: &Caller) -> Result<()> {
    caller.require("entity:read")?;
    capability::require(&caller.app, capability::SURVEYS)
}

async fn search_surveys(caller: Caller, Query(q): Query<surveys::Search>) -> Out<Json<StudyPage>> {
    may_read_surveys(&caller)?;
    Ok(Json(surveys::search(&caller.app, &q).await?.0))
}

async fn open_survey(
    caller: Caller,
    Path(study_id): Path<String>,
    Query(q): Query<Within>,
) -> Out<Json<StudyDetail>> {
    may_read_surveys(&caller)?;
    Ok(Json(surveys::open(&caller.app, &study_id, &q).await?.0))
}

async fn survey_figures(
    caller: Caller,
    Path(study_id): Path<String>,
    Query(q): Query<Within>,
) -> Out<Json<Figures>> {
    may_read_surveys(&caller)?;
    Ok(Json(surveys::figures(&caller.app, &study_id, &q).await?))
}

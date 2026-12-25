//! Previews and saves of every kind of brief.

use chrono::NaiveDate;
use http::Method;
use serde::Deserialize;
use serde_json::Value;
use traza_cases::work::Revision;
use traza_kit::{Error, Identifier, Limit, Result, Str, unchecked};
use traza_source::capability;
use traza_web::{Body, Caller, Created, Fault, Json, Key, Out, Query, Routes, Viewer};

use super::{
    OPEN, Terms,
    care::{self, CareBrief, SaveCare},
    department::{self, DepartmentBrief, SaveDepartments},
    digital::{self, DigitalBrief},
    places::{self, Catalog, PlacesBrief, SavePlaces},
    published::{self, PublishedBrief, SavePublished},
    save,
};
use crate::api::{no_parameters, parameters};

const PARAMETERS: &str = "QUERY_PARAMETER_INVALID";

pub fn routes() -> Routes {
    let get = Method::GET;
    let post = || Method::POST;
    Routes::new()
        .api(get.clone(), "/v1/profile-briefs/catalog", "profile_briefs.catalog", places_catalog)
        .api(post(), "/v1/profile-briefs/preview", "profile_briefs.preview", preview_places)
        .api(post(), "/v1/profile-briefs", "profile_briefs.save", save_places)
        .api(
            post(),
            "/v1/territory-briefs/preview",
            "territory_briefs.preview",
            preview_departments,
        )
        .api(post(), "/v1/territory-briefs", "territory_briefs.save", save_departments)
        .api(post(), "/v1/consumer-briefs/preview", "consumer_briefs.preview", preview_care)
        .api(post(), "/v1/consumer-briefs", "consumer_briefs.save", save_care)
        .api(
            post(),
            "/v1/published-consumer-briefs/catalog",
            "published_consumer.catalog",
            published_catalog,
        )
        .api(
            post(),
            "/v1/published-consumer-briefs/preview",
            "published_consumer.preview",
            preview_published,
        )
        .api(post(), "/v1/published-consumer-briefs", "published_consumer.save", save_published)
        .api(get, "/v1/survey-briefs", "surveys.brief", survey_brief)
}

/// Reads a brief for review. The person and the source are checked again once it was read.
async fn preview<T>(
    caller: &Caller,
    terms: &Terms,
    read: impl Future<Output = Result<T>>,
) -> Result<T> {
    terms.check(caller, OPEN)?;
    let brief = read.await?;
    terms.check(caller, OPEN)?;
    Ok(brief)
}

/// The workspace that signs a brief.
pub fn tenant(viewer: &Viewer) -> Result<&str> {
    viewer.tenant.as_deref().ok_or_else(|| {
        Error::forbidden("WORKSPACE_REQUIRED", "Entra a un espacio de trabajo para guardar.")
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CatalogQuery {
    geography_id: Identifier,
    as_of: Option<NaiveDate>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SurveyBriefQuery {
    #[serde(default)]
    query: Str<0, 120>,
    #[serde(default)]
    family: Str<0, 80>,
    #[serde(default)]
    limit: Limit<20, 20>,
}
unchecked!(CatalogQuery, SurveyBriefQuery);

async fn places_catalog(
    caller: Caller,
    query: Result<Query<CatalogQuery>, Fault>,
) -> Out<Json<Catalog>> {
    let query = parameters(query, PARAMETERS)?;
    caller.require("geography:read")?;
    capability::require(&caller.app, capability::PROFILES)?;
    Ok(Json(places::catalog(places::chosen(&query.geography_id)?, query.as_of)?))
}

async fn preview_places(
    caller: Caller,
    Body(body): Body<places::Request>,
) -> Out<Json<PlacesBrief>> {
    no_parameters(PARAMETERS)?;
    Ok(Json(preview(&caller, &places::TERMS, async { places::build(&caller, &body) }).await?))
}

async fn save_places(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<SavePlaces>,
) -> Out<Created<Revision>> {
    no_parameters(PARAMETERS)?;
    let read = async { places::build(&caller, &body.profile_brief)?.ready() };
    Ok(Created(save(&caller, &places::TERMS, &body, &key, read).await?))
}

async fn preview_departments(
    caller: Caller,
    Body(body): Body<department::Request>,
) -> Out<Json<DepartmentBrief>> {
    no_parameters(PARAMETERS)?;
    let read = async { department::build(&caller, &body) };
    Ok(Json(preview(&caller, &department::TERMS, read).await?))
}

async fn save_departments(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<SaveDepartments>,
) -> Out<Created<Revision>> {
    no_parameters(PARAMETERS)?;
    let read = async { department::build(&caller, &body.department_brief)?.ready() };
    Ok(Created(save(&caller, &department::TERMS, &body, &key, read).await?))
}

async fn preview_care(caller: Caller, Body(body): Body<care::Request>) -> Out<Json<CareBrief>> {
    no_parameters(PARAMETERS)?;
    Ok(Json(preview(&caller, &care::TERMS, async { care::build(&caller, &body) }).await?))
}

async fn save_care(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<SaveCare>,
) -> Out<Created<Revision>> {
    no_parameters(PARAMETERS)?;
    let read = async { care::build(&caller, &body.consumer_brief)?.ready() };
    Ok(Created(save(&caller, &care::TERMS, &body, &key, read).await?))
}

async fn published_catalog(
    caller: Caller,
    Body(body): Body<published::CatalogQuery>,
) -> Out<Json<Value>> {
    no_parameters(PARAMETERS)?;
    let read = async { published::catalog(&body) };
    Ok(Json(preview(&caller, &published::TERMS, read).await?))
}

async fn preview_published(
    caller: Caller,
    Body(body): Body<published::Request>,
) -> Out<Json<PublishedBrief>> {
    no_parameters(PARAMETERS)?;
    let read = async { published::build(&caller.viewer, &body) };
    Ok(Json(preview(&caller, &published::TERMS, read).await?))
}

async fn save_published(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<SavePublished>,
) -> Out<Created<Revision>> {
    no_parameters(PARAMETERS)?;
    let read = async { published::build(&caller.viewer, &body.published_brief)?.ready() };
    Ok(Created(save(&caller, &published::TERMS, &body, &key, read).await?))
}

async fn survey_brief(
    caller: Caller,
    Query(q): Query<SurveyBriefQuery>,
) -> Out<Json<DigitalBrief>> {
    caller.require("entity:read")?;
    capability::require(&caller.app, capability::SURVEYS)?;
    Ok(Json(digital::build(&q.query, &q.family, *q.limit)?))
}

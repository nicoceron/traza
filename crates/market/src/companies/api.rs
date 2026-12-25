use http::Method;
use serde::Deserialize;
use serde_json::Value;
use traza_cases::work::{AtRevision, Revision};
use traza_kit::{Error, Limit, Result, Str, choice, unchecked};
use traza_net::Lake;
use traza_source::capability;
use traza_web::{Body, Caller, Json, Key, Out, Path, Query, Routes};

use super::{
    known,
    largest::{Wanted, largest},
    procurement::{Period, of_company},
    published,
    refresh::refresh as read_again,
    search::Asked,
};
use crate::portal::{refused, renamed, switched_off};

pub fn routes() -> Routes {
    const CANDIDATE: &str = "/v1/organizations/candidates/{candidate_id}";
    Routes::new()
        .api(Method::GET, "/v1/organizations/discover", "organizations.discover", discover)
        .api(Method::GET, "/v1/organizations/lookup", "organizations.lookup", lookup)
        .api(
            Method::GET,
            &format!("{CANDIDATE}/lookup"),
            "organizations.candidate.lookup",
            candidate_lookup,
        )
        .api(
            Method::GET,
            &format!("{CANDIDATE}/procurement"),
            "organizations.candidate.procurement",
            procurement,
        )
        .api(Method::POST, "/v1/workflows/{case_id}/directory", "workflows.directory", refresh)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Discover {
    query: Str<3, 120>,
    #[serde(default)]
    limit: Limit<20, 20>,
}
unchecked!(Discover);

async fn discover(caller: Caller, Query(query): Query<Discover>) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    let asked = Asked::parse(&query.query)?;
    capability::require(&caller.app, capability::DIRECTORY)?;
    let answer = known::look(&caller.app, &asked).await.map_err(unavailable)?;
    capability::require(&caller.app, capability::DIRECTORY)?;
    Ok(Json(published::discovery(&answer, *query.limit)))
}

/// No directory answered at all, which is never the same as finding nothing.
fn unavailable(error: Error) -> Error {
    let code = if switched_off(&error) {
        "COMPANY_DIRECTORY_DISABLED"
    } else {
        "DIRECTORY_ALL_SOURCES_UNAVAILABLE"
    };
    Error::unavailable(code, error.message().to_owned())
}

choice! {
    enum By {
        Nit = "nit" => "NIT",
        Name = "name" => "Nombre",
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Lookup {
    kind: By,
    value: Str<3, 120>,
}
unchecked!(Lookup);

async fn lookup(caller: Caller, Query(query): Query<Lookup>) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    let wanted = match query.kind {
        By::Nit => Wanted::nit(&query.value)?,
        By::Name => Wanted::name(&query.value)?,
    };
    Ok(Json(read_largest(&caller, &wanted).await?))
}

async fn candidate_lookup(caller: Caller, Path(id): Path<String>) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    let company = known::recognise(&caller.app, &id).await?;
    Ok(Json(read_largest(&caller, &Wanted::nit(&company.nit)?).await?))
}

async fn read_largest(caller: &Caller, wanted: &Wanted) -> Result<Value> {
    capability::require(&caller.app, capability::LOOKUP)?;
    let found = largest(caller.get::<Lake>(), wanted).await?;
    capability::require(&caller.app, capability::LOOKUP)?;
    Ok(found)
}

/// Years of signature that the published operation answers.
const YEARS: std::ops::RangeInclusive<i32> = 2022..=2026;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Year {
    year: i32,
}
unchecked!(Year);

async fn procurement(
    caller: Caller,
    Path(id): Path<String>,
    Query(query): Query<Year>,
) -> Out<Json<Value>> {
    caller.require("entity:read")?;
    if !YEARS.contains(&query.year) {
        return Err(refused("COMPANY_PROCUREMENT_YEAR_UNSUPPORTED", "year").into());
    }
    capability::require(&caller.app, capability::LOOKUP)?;
    let company = known::recognise(&caller.app, &id).await?;
    let period = Period::year(query.year);
    let found = of_company(caller.get::<Lake>(), &company.nit, period)
        .await
        .map_err(|error| renamed(error, "ORGANIZATION_READS_DISABLED", "COMPANY_PROCUREMENT"))?;
    capability::require(&caller.app, capability::LOOKUP)?;
    if !found.steady {
        return Err(Error::unavailable(
            "COMPANY_PROCUREMENT_PARTITION_UNVERIFIED",
            "SECOP II cambió mientras Traza lo leía. Repite la consulta en unos minutos.",
        )
        .into());
    }
    Ok(Json(published::procurement(&company, &found)))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Nothing);

async fn refresh(
    caller: Caller,
    Path(case): Path<String>,
    Query(Nothing {}): Query<Nothing>,
    Key(key): Key,
    Body(body): Body<AtRevision>,
) -> Out<Json<Revision>> {
    Ok(Json(read_again(&caller, &case, &body, &key).await?))
}

//! The library with every case of the workspace.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_kit::{Identifier, Limit, Str, unchecked};
use traza_web::{Caller, Json, Out, Query, Routes};

use super::GET;
use crate::{
    Cases,
    library::{self, Checks, LibraryFilters, LibraryPage, Shelf, State},
    queue::Freshness,
    work::Disposition,
};

pub(super) fn routes() -> Routes {
    Routes::new().api(GET, "/v1/case-library", "workspace.case_library", case_library)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    #[serde(default)]
    query: Str<0, 120>,
    kind: Option<Shelf>,
    owner: Option<Identifier>,
    assignee: Option<Identifier>,
    reviewer: Option<Identifier>,
    review: Option<Checks>,
    disposition: Option<Disposition>,
    freshness: Option<Freshness>,
    updated_from: Option<NaiveDate>,
    updated_to: Option<NaiveDate>,
    #[serde(default)]
    limit: Limit<20, 50>,
    #[serde(default)]
    cursor: Str<0, 2000>,
}
unchecked!(Asked);

async fn case_library(caller: Caller, Query(asked): Query<Asked>) -> Out<Json<LibraryPage>> {
    let defaults = LibraryFilters::default();
    let filters = LibraryFilters {
        query: asked.query,
        kind: asked.kind,
        owner: asked.owner,
        assignee: asked.assignee,
        reviewer: asked.reviewer,
        checks: asked.review,
        state: asked.disposition.map(State::Decision),
        freshness: asked.freshness.unwrap_or(defaults.freshness),
        updated_from: asked.updated_from,
        updated_to: asked.updated_to,
        ..defaults
    };
    let cases = caller.get::<Cases>();
    let page =
        caller.read(|tx| library::list(tx, cases, &filters, Some(&asked.cursor), *asked.limit))?;
    Ok(Json(page))
}

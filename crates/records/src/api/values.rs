//! Values that people noted from the documents of a case.

use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Error, Identifier, Limit, Page, Str, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use super::{AtVersion, GET, POST, Versions};
use crate::{
    extraction::{self, Correct, ExtractionView, Of, Record},
    judgement::Judgement,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/extractions", "extractions.list", list)
        .api(POST, "/v1/extractions", "extractions.record", record)
        .api(GET, "/v1/extractions/{extraction_id}", "extractions.get", get)
        .api(GET, "/v1/extractions/{extraction_id}/history", "extractions.history", history)
        .api(POST, "/v1/extractions/{extraction_id}/correct", "extractions.correct", correct)
        .api(POST, "/v1/extractions/{extraction_id}/review", "extractions.review", review)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Filter {
    #[serde(default)]
    case_id: Option<Identifier>,
    #[serde(default)]
    document_id: Option<Identifier>,
    #[serde(default)]
    cursor: Str<0, 160>,
    #[serde(default)]
    limit: Limit<20, 50>,
}
unchecked!(Filter);

async fn list(caller: Caller, Query(q): Query<Filter>) -> Out<Json<Page<ExtractionView>>> {
    let of = match (&q.case_id, &q.document_id) {
        (Some(case), None) => Of::Case(case),
        (None, Some(document)) => Of::Document(document),
        _ => {
            return Err(Error::invalid(
                "EXTRACTION_QUERY_INVALID",
                "Pide los datos de un caso o los de un documento, no los dos.",
            )
            .into());
        }
    };
    Ok(Json(caller.read(|tx| extraction::list(tx, of, &q.cursor, *q.limit))?))
}

async fn record(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<Record>,
) -> Out<Created<ExtractionView>> {
    Ok(Created(caller.write(|tx| extraction::record(tx, &body, &key))?))
}

async fn get(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<AtVersion>,
) -> Out<Json<ExtractionView>> {
    Ok(Json(caller.read(|tx| extraction::get(tx, &id, q.revision))?))
}

async fn history(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<Versions>,
) -> Out<Json<Page<ExtractionView>>> {
    Ok(Json(caller.read(|tx| extraction::history(tx, &id, q.before, *q.limit))?))
}

async fn correct(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Correct>,
) -> Out<Json<ExtractionView>> {
    Ok(Json(caller.write(|tx| extraction::correct(tx, &id, &body, &key))?))
}

async fn review(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Judgement>,
) -> Out<Json<ExtractionView>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| extraction::review(tx, cases, &id, &body, &key))?))
}

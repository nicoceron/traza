//! The JSON contract of report views and covered copies.

use http::Method;
use serde::Deserialize;
use traza_kit::{Check, Digest, Rule, rule, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use super::{Choice, Confirmed, Preview, Receipt, View};
use crate::issued;

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new()
        .api(
            GET,
            "/v1/workflows/{case_id}/reports/{report_id}/view",
            "workflows.reports.view",
            view,
        )
        .api(
            POST,
            "/v1/workflows/{case_id}/reports/{report_id}/redaction-preview",
            "workflows.reports.redaction_preview",
            preview,
        )
        .api(
            POST,
            "/v1/workflows/{case_id}/reports/{report_id}/derivatives",
            "workflows.reports.derivative_create",
            create,
        )
        .api(GET, "/v1/report-derivatives/{report_id}", "reports.derivative_get", get)
        .api(
            GET,
            "/v1/report-derivative-operations/{key}",
            "reports.derivative_reconcile",
            reconcile,
        )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Version {
    version: i64,
}
impl Check for Version {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.version >= 0, "REPORT_VERSION_INVALID", "version");
        Ok(())
    }
}

type Report = (String, String);

async fn view(
    caller: Caller,
    Path((case, report)): Path<Report>,
    Query(query): Query<Version>,
) -> Out<Json<View>> {
    Ok(Json(caller.read(|tx| {
        let source = issued::source(tx, &caller, &case, &report, Some(query.version))?;
        super::view(tx, &source)
    })?))
}

async fn preview(
    caller: Caller,
    Path((case, report)): Path<Report>,
    Body(body): Body<Choice>,
) -> Out<Json<Preview>> {
    Ok(Json(caller.read(|tx| {
        let source = issued::source(tx, &caller, &case, &report, Some(body.parent_version))?;
        super::preview(&source, &body)
    })?))
}

async fn create(
    caller: Caller,
    Path((case, report)): Path<Report>,
    Key(key): Key,
    Body(body): Body<Confirmed>,
) -> Out<Created<Receipt>> {
    let app = &caller.app;
    Ok(Created(caller.write(|tx| super::create(tx, app, &case, &report, &body, &key))?))
}

async fn get(caller: Caller, Path(report): Path<String>) -> Out<Json<Receipt>> {
    Ok(Json(caller.read(|tx| {
        issued::state(tx, caller.get(), &report)?;
        super::receipt(tx, &report)
    })?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reconcile {
    request_sha256: Digest,
}
unchecked!(Reconcile);

async fn reconcile(
    caller: Caller,
    Path(key): Path<String>,
    Query(query): Query<Reconcile>,
) -> Out<Json<Receipt>> {
    Ok(Json(caller.read(|tx| {
        let known = super::asked(tx, &key, &query.request_sha256)?.ok_or_else(|| {
            traza_kit::Error::missing(
                "REPORT_DERIVATIVE_OPERATION_NOT_FOUND",
                "Con esa clave no se pidió ninguna copia.",
            )
        })?;
        // Whoever lost access to the case does not learn about its copies either.
        issued::state(tx, caller.get(), &known.report_id)?;
        Ok(known)
    })?))
}

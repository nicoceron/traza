//! The JSON contract of sources, their versions, their meaning and what they cost.

use http::Method;
use serde::{Deserialize, Serialize};
use traza_cases::Cases;
use traza_kit::{CheckRef, Digest, Error, Limit, Page, Result, Str, unchecked};
use traza_net::Lake;
use traza_web::{Body, Caller, Json, Key, Out, Path, Query, Routes};

use crate::{
    adoption::{self, Action, Preview, Promote, Receipt},
    budget::{self, Admission, Budget, SetBudget},
    capability, catalog,
    decision::{self, Decide, Decision},
    impact::{self, Assessment},
    ledger::{self, Entry},
    meaning::{self, Review},
    month::Month,
    operations::{self, Detail, MeaningDetail, Overviews, ReviewedPage},
    probe::{self, Probe},
    record,
    summary::{self, Shown, Summary},
    usage::Attempt,
    version::{self, Generation, Listing},
};

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new().merge(sources()).merge(versions()).merge(usage())
}

fn sources() -> Routes {
    const GROUP: &str = "/v1/source-operations/capabilities/{capability_id}";
    const PROBES: &str = "/v1/source-operations/company-directory/schema-probes";
    let decisions = format!("{GROUP}/decisions");
    Routes::new()
        .api(
            GET,
            "/v1/source-operations/capabilities",
            "source_operations.capabilities",
            capabilities,
        )
        .api(GET, GROUP, "source_operations.capability", capability)
        .api(GET, &decisions, "source_operations.decisions", decisions_of)
        .api(POST, &decisions, "source_operations.decide", decide)
        .api(POST, PROBES, "source_operations.directory_schema_probe", ask)
        .api(
            GET,
            &format!("{PROBES}/{{key}}"),
            "source_operations.directory_schema_probe_receipt",
            asked,
        )
        .api(
            POST,
            &format!("{PROBES}/{{operation_key}}/reconcile"),
            "source_operations.directory_schema_probe_reconcile",
            close_question,
        )
        .api(GET, "/v1/source-operations/meaning", "source_operations.meaning", meanings)
        .api(
            GET,
            "/v1/source-operations/meaning/contract",
            "source_operations.meaning_contract",
            meaning_of,
        )
        .api(
            POST,
            "/v1/source-operations/meaning/decisions",
            "source_operations.meaning_decide",
            review,
        )
        .api(GET, "/v1/source-operation-receipts/{key}", "source_operations.operation", decided)
        .api(GET, "/v1/workflows/{case_id}/source-impact", "workflows.source_impact", of_case)
}

fn versions() -> Routes {
    const ALL: &str = "/v1/source-generations";
    const DONE: &str = "/v1/source-generation-operations/{operation_key}";
    Routes::new()
        .api(GET, ALL, "source_generations.list", list_versions)
        .api(POST, &format!("{ALL}/stage-retained"), "source_generations.stage", stage)
        .api(
            GET,
            &format!("{ALL}/{{generation_id}}/preview"),
            "source_generations.preview",
            preview,
        )
        .api(POST, &format!("{ALL}/promotions"), "source_generations.promote", promote)
        .api(GET, DONE, "source_generations.operation", promoted)
        .api(POST, &format!("{DONE}/reconcile"), "source_generations.reconcile", reconcile)
}

fn usage() -> Routes {
    Routes::new()
        .api(GET, "/v1/usage", "usage.list", entries)
        .api(GET, "/v1/usage/summary", "usage.summary", summary_of)
        .api(GET, "/v1/usage/attempts", "usage.attempts", attempts)
        .api(GET, "/v1/usage/admission", "usage.admission", admission)
        .api(GET, "/v1/usage/budgets", "usage.budgets", budgets)
        .api(POST, "/v1/usage/budgets", "usage.budgets.set", set_budget)
        .api(GET, "/v1/usage/budgets/{budget_id}/history", "usage.budgets.history", budget_history)
        .api(GET, "/v1/usage-operations/{key}", "usage.operation", budget_done)
}

/// Digest of the request a caller wants to reconcile.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    request_sha256: Digest,
}

/// A command that says nothing beyond its address.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Empty {}

/// Versions of one record, newest first.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Before {
    #[serde(default)]
    before: Option<i64>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct OfMapping {
    mapping_id: CheckRef,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AtRevision {
    revision: i64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct VersionQuery {
    #[serde(default)]
    before: Option<Str<75, 75>>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

fn promoting() -> Action {
    Action::Promote
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PreviewQuery {
    #[serde(default = "promoting")]
    action: Action,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct EntryQuery {
    #[serde(default)]
    cursor: Option<String>,
    #[serde(default)]
    limit: Limit<50, 100>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SummaryQuery {
    #[serde(default)]
    period: Option<Month>,
}

fn everything() -> Shown {
    Shown::All
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AttemptQuery {
    #[serde(default)]
    period: Option<Month>,
    #[serde(default = "everything")]
    outcome: Shown,
    #[serde(default)]
    cursor: Option<Str<1, 400>>,
    #[serde(default)]
    limit: Limit<50, 100>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AdmissionQuery {
    #[serde(default)]
    units: Limit<1, 100>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BudgetQuery {
    #[serde(default)]
    cursor: Str<0, 200>,
    #[serde(default)]
    limit: Limit<50, 50>,
}
unchecked!(
    Request,
    Empty,
    Before,
    OfMapping,
    AtRevision,
    VersionQuery,
    PreviewQuery,
    EntryQuery,
    SummaryQuery,
    AttemptQuery,
    AdmissionQuery,
    BudgetQuery,
);

/// A place in a list of versions, which start at one.
fn position(before: Option<i64>, code: &'static str) -> Result<Option<i64>> {
    if before.is_some_and(|before| before < 1) {
        return Err(Error::invalid(code, "Esa página de la lista no existe."));
    }
    Ok(before)
}

async fn capabilities(caller: Caller) -> Out<Json<Overviews>> {
    Ok(Json(caller.read(|tx| operations::all(tx, caller.get::<Lake>()))?))
}

async fn capability(caller: Caller, Path(id): Path<String>) -> Out<Json<Detail>> {
    let mut detail = caller.read(|tx| operations::detail(tx, caller.get::<Lake>(), &id))?;
    // The contract has words for a damaged file only in the city layers. For the others, the
    // state of the source says it, and the digest still covers everything that is open.
    let layer = catalog::layer_of(&id).is_some();
    detail.schema_incidents.retain(|open| layer || !open.incident.first_observation.is_damage());
    Ok(Json(detail))
}

async fn decisions_of(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<Before>,
) -> Out<Json<Page<Decision>>> {
    let before = position(q.before, "SOURCE_PAGE_INVALID")?;
    Ok(Json(caller.read(|tx| {
        catalog::find(&id).ok_or_else(capability::unknown)?;
        decision::history(tx, &id, before, *q.limit)
    })?))
}

async fn decide(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<Decide>,
) -> Out<Json<Decision>> {
    Ok(Json(operations::decide(&caller, &id, &body, &key).await?))
}

async fn ask(caller: Caller, Key(key): Key, Body(Empty {}): Body<Empty>) -> Out<Json<Probe>> {
    caller.require("source:operate")?;
    Ok(Json(probe::ask(&caller.app, &caller.actor, &key).await?))
}

async fn asked(caller: Caller, Path(key): Path<String>) -> Out<Json<Probe>> {
    Ok(Json(caller.read(|tx| probe::find(tx, &key))?))
}

async fn close_question(
    caller: Caller,
    Path(asked): Path<String>,
    Key(key): Key,
    Body(Empty {}): Body<Empty>,
) -> Out<Json<Probe>> {
    if key.as_str() != asked {
        return Err(Error::invalid(
            "SOURCE_PROBE_KEY_MISMATCH",
            "La clave no es la de la comprobación que quieres cerrar.",
        )
        .into());
    }
    Ok(Json(caller.write(|tx| probe::reconcile(tx, &asked))?))
}

async fn meanings(caller: Caller) -> Out<Json<ReviewedPage>> {
    Ok(Json(caller.read(operations::meanings)?))
}

async fn meaning_of(caller: Caller, Query(q): Query<OfMapping>) -> Out<Json<MeaningDetail>> {
    Ok(Json(caller.read(|tx| operations::meaning(tx, &q.mapping_id))?))
}

async fn review(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<meaning::Decide>,
) -> Out<Json<Review>> {
    caller.require("semantics:review")?;
    let contract = operations::description(&body.mapping_id)?;
    Ok(Json(caller.write(|tx| meaning::decide(tx, &body, contract, &key))?))
}

/// What a repeated command produced the first time.
#[derive(Serialize)]
#[serde(untagged)]
enum Decided {
    Group(Decision),
    Meaning(Review),
}

async fn decided(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Request>,
) -> Out<Json<Decided>> {
    let done = caller.read(|tx| {
        let found = record::receipt(
            tx,
            "source_operation_receipt",
            &key,
            &q.request_sha256,
            decision::differs,
        )?;
        let Some((action, subject, revision)) = found else { return Ok(None) };
        if action == "capability" {
            tx.require("source:operate")?;
            return Ok(decision::latest(tx, &subject, Some(revision))?.map(Decided::Group));
        }
        tx.require("semantics:review")?;
        Ok(meaning::latest(tx, &subject, Some(revision))?.map(Decided::Meaning))
    })?;
    Ok(Json(done.ok_or_else(|| {
        Error::missing("SOURCE_OPERATION_NOT_FOUND", "Esa decisión no se llegó a guardar.")
    })?))
}

async fn of_case(
    caller: Caller,
    Path(case): Path<String>,
    Query(q): Query<AtRevision>,
) -> Out<Json<Assessment>> {
    let revision = impact::exact(q.revision)?;
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| impact::assess(tx, &cases.get(tx, &case, Some(revision))?))?))
}

async fn list_versions(caller: Caller, Query(q): Query<VersionQuery>) -> Out<Json<Listing>> {
    Ok(Json(caller.read(|tx| version::list(tx, q.before.as_deref(), *q.limit))?))
}

async fn stage(
    caller: Caller,
    Key(key): Key,
    Body(Empty {}): Body<Empty>,
) -> Out<Json<Generation>> {
    Ok(Json(caller.write(|tx| version::stage(tx, caller.get::<Lake>(), &key))?))
}

async fn preview(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<PreviewQuery>,
) -> Out<Json<Preview>> {
    Ok(Json(caller.read(|tx| adoption::preview(tx, caller.get::<Lake>(), &id, q.action))?))
}

/// A decision about a version. The history of the workspace tells it in the same transaction.
#[derive(Serialize)]
struct Promoted {
    receipt: Receipt,
    audit_projection: &'static str,
}

impl Promoted {
    fn recorded(receipt: Receipt) -> Json<Self> {
        Json(Self { receipt, audit_projection: "recorded" })
    }
}

async fn promote(caller: Caller, Key(key): Key, Body(body): Body<Promote>) -> Out<Json<Promoted>> {
    let lake = caller.get::<Lake>();
    Ok(Promoted::recorded(caller.write(|tx| adoption::promote(tx, lake, &body, &key))?))
}

async fn promoted(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Request>,
) -> Out<Json<Receipt>> {
    Ok(Json(caller.read(|tx| adoption::operation(tx, &key, &q.request_sha256))?))
}

async fn reconcile(
    caller: Caller,
    Path(asked): Path<String>,
    Key(_): Key,
    Body(body): Body<Request>,
) -> Out<Json<Promoted>> {
    let done = caller.write(|tx| adoption::reconcile(tx, &asked, &body.request_sha256))?;
    Ok(Promoted::recorded(done))
}

/// Entries of the ledger and how to read them.
#[derive(Serialize)]
struct Entries {
    #[serde(flatten)]
    page: Page<Entry>,
    policy: &'static str,
}

async fn entries(caller: Caller, Query(q): Query<EntryQuery>) -> Out<Json<Entries>> {
    let page = caller.read(|tx| ledger::list(tx, q.cursor.as_deref(), *q.limit))?;
    Ok(Json(Entries { page, policy: ledger::POLICY }))
}

async fn summary_of(caller: Caller, Query(q): Query<SummaryQuery>) -> Out<Json<Summary>> {
    Ok(Json(caller.read(|tx| summary::summary(tx, q.period))?))
}

async fn attempts(caller: Caller, Query(q): Query<AttemptQuery>) -> Out<Json<Page<Attempt>>> {
    let cursor = q.cursor.as_deref();
    Ok(Json(caller.read(|tx| summary::attempts(tx, q.period, q.outcome, cursor, *q.limit))?))
}

async fn admission(caller: Caller, Query(q): Query<AdmissionQuery>) -> Out<Json<Admission>> {
    Ok(Json(caller.read(|tx| budget::admission(tx, *q.units as i64))?))
}

async fn budgets(caller: Caller, Query(q): Query<BudgetQuery>) -> Out<Json<Page<Budget>>> {
    Ok(Json(caller.read(|tx| budget::list(tx, Some(&q.cursor), *q.limit))?))
}

async fn set_budget(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<SetBudget>,
) -> Out<Json<Budget>> {
    Ok(Json(caller.write(|tx| budget::set(tx, &body, &key))?))
}

async fn budget_history(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<Before>,
) -> Out<Json<Page<Budget>>> {
    let before = position(q.before, "USAGE_PAGE_INVALID")?;
    Ok(Json(caller.read(|tx| budget::history(tx, &id, before, *q.limit))?))
}

async fn budget_done(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Request>,
) -> Out<Json<Budget>> {
    let done = caller.read(|tx| budget::operation(tx, &key, &q.request_sha256))?;
    Ok(Json(done.ok_or_else(|| {
        Error::missing("USAGE_OPERATION_NOT_FOUND", "Ese límite no se llegó a guardar.")
    })?))
}

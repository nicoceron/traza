//! The JSON contract of cases, policies and the review queue.

mod drafts;
mod identity;
mod lifecycle;
mod workspace;

use http::Method;
use serde::Deserialize;
use serde_json::{Value, json};
use traza_kit::{Error, Limit, Page, Result, Str, unchecked};
use traza_web::{Body, Caller, Created, Json, Key, Out, Path, Query, Routes};

use crate::{
    Cases, Readiness, WorkFilter,
    assessment::{AssessmentView, RecordAssessment},
    assign::{AssignmentInput, AssignmentPreview, AssignmentReceipt, ConfirmAssignment},
    buyer::OpportunityEvidence,
    escalation::{ChangeEscalation, RequestEscalation},
    folder::{self, AddNote, CaseFilters, CaseNote, CaseStatus, CaseSummary, CreateCase, Folder},
    opportunity,
    policy::{self, ApplyPolicy, DraftPolicy, Policy, PolicyContent, PolicyPreview, PublishPolicy},
    queue::{
        self, Acknowledge, Acknowledgement, Assignment, Freshness, QueueFilters, QueuePage, Seen,
    },
    relationship::{
        RecordRelationship, RelationshipView, ReviewRelationship, WithdrawRelationship,
    },
    renewal::{Preview, RenewalRequest, SaveRenewal},
    ui,
    work::{CreateWork, Disposition, HistoryItem, Kind, Revision, Summary, UpdateWork},
};

const GET: Method = Method::GET;
const POST: Method = Method::POST;

pub fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/cases", "cases.list", list_folders)
        .api(POST, "/v1/cases", "cases.create", create_folder)
        .api(GET, "/v1/cases/{case_id}", "cases.get", open_folder)
        .api(POST, "/v1/cases/{case_id}/notes", "cases.notes.create", add_note)
        .api(GET, "/v1/cases/{case_id}/opportunity", "cases.opportunity.get", opportunity_of)
        .api(GET, "/v1/case-operations/{key}", "cases.opportunity.operation", opportunity_done)
        .api(GET, "/v1/workflows", "workflows.list", list)
        .api(POST, "/v1/workflows", "workflows.create", create)
        .api(GET, "/v1/workflows/{case_id}", "workflows.get", get)
        .api(POST, "/v1/workflows/{case_id}", "workflows.update", update)
        .api(GET, "/v1/workflows/{case_id}/history", "workflows.history", history)
        .api(GET, "/v1/workflows/{case_id}/readiness", "workflows.readiness", readiness)
        .api(POST, "/v1/workflows/{case_id}/policy", "workflows.apply_policy", apply_policy)
        .api(
            GET,
            "/v1/workflows/{case_id}/commercial-assessments",
            "workflows.commercial_assessments",
            assessments,
        )
        .api(
            POST,
            "/v1/workflows/{case_id}/commercial-assessments",
            "workflows.assess_commercial",
            assess,
        )
        .api(GET, "/v1/workflows/{case_id}/relationships", "workflows.relationships", relationships)
        .api(
            POST,
            "/v1/workflows/{case_id}/relationships",
            "workflows.relationship_record",
            record_relationship,
        )
        .api(
            POST,
            "/v1/workflows/{case_id}/relationships/{assertion_id}/review",
            "workflows.relationship_review",
            review_relationship,
        )
        .api(
            POST,
            "/v1/workflows/{case_id}/relationships/{assertion_id}/withdraw",
            "workflows.relationship_withdraw",
            withdraw_relationship,
        )
        .api(
            POST,
            "/v1/workflows/{case_id}/review-escalations",
            "workflows.escalation_request",
            escalate,
        )
        .api(
            POST,
            "/v1/workflows/{case_id}/review-escalations/{task_id}",
            "workflows.escalation_change",
            change_escalation,
        )
        .api(
            POST,
            "/v1/workflows/{case_id}/renewal-review/preview",
            "workflows.renewal_preview",
            preview_renewal,
        )
        .api(
            POST,
            "/v1/workflows/{case_id}/renewal-review",
            "workflows.review_renewal",
            save_renewal,
        )
        .api(GET, "/v1/workflow-operations/{key}", "workflows.operation", done)
        .api(GET, "/v1/workspace/members", "workflows.members", members)
        .api(GET, "/v1/review-queue", "review_queue.list", queue)
        .api(
            POST,
            "/v1/review-queue/{case_id}/acknowledge",
            "review_queue.acknowledge",
            acknowledge,
        )
        .api(GET, "/v1/policies", "policies.list", policies)
        .api(POST, "/v1/policies", "policies.create", create_policy)
        .api(POST, "/v1/policies/test", "policies.test", test_policy)
        .api(GET, "/v1/policies/{policy_id}", "policies.get", policy)
        .api(POST, "/v1/policies/{policy_id}/draft", "policies.draft", draft_policy)
        .api(GET, "/v1/policies/{policy_id}/history", "policies.history", policy_history)
        .api(POST, "/v1/policies/{policy_id}/publish", "policies.publish", publish_policy)
        .api(GET, "/v1/policy-operations/{key}", "policies.operation", policy_done)
        .api(POST, "/v1/case-assignments/preview", "case_assignments.preview", preview_assignment)
        .api(POST, "/v1/case-assignments", "case_assignments.assign", assign)
        .api(
            GET,
            "/v1/case-assignment-operations/{key}",
            "case_assignments.operation",
            assignment_done,
        )
        .merge(drafts::routes())
        .merge(identity::routes())
        .merge(lifecycle::routes())
        .merge(workspace::routes())
        .merge(ui::routes())
}

/// Digest of the request a caller wants to reconcile.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    request_sha256: traza_kit::Digest,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AtVersion {
    #[serde(default)]
    revision: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FolderQuery {
    #[serde(default)]
    statuses: Vec<CaseStatus>,
    #[serde(default)]
    subject_type: Option<String>,
    #[serde(default)]
    query: Option<String>,
    #[serde(default)]
    cursor: Option<String>,
    #[serde(default)]
    limit: Limit<50, 200>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct WorkQuery {
    #[serde(default)]
    query: Str<0, 120>,
    #[serde(default)]
    kind: Option<Kind>,
    #[serde(default)]
    candidate_id: Option<String>,
    #[serde(default)]
    cursor: Option<String>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Paged {
    #[serde(default)]
    cursor: Option<String>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct QueueQuery {
    #[serde(default)]
    query: Str<0, 120>,
    #[serde(default)]
    kind: Option<Kind>,
    #[serde(default)]
    assignment: Option<Assignment>,
    #[serde(default)]
    owner: Str<0, 160>,
    #[serde(default)]
    review_state: Option<Disposition>,
    #[serde(default)]
    overdue: bool,
    #[serde(default)]
    freshness: Option<Freshness>,
    #[serde(default)]
    acknowledged: Option<Seen>,
    #[serde(default)]
    cursor: Option<String>,
    #[serde(default)]
    limit: Limit<20, 50>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PolicyQuery {
    #[serde(default)]
    published_only: bool,
    #[serde(default)]
    revision: Option<i64>,
    #[serde(default)]
    before: Option<i64>,
    #[serde(default)]
    cursor: Str<0, 160>,
    #[serde(default)]
    limit: Limit<20, 50>,
}
unchecked!(Request, AtVersion, FolderQuery, WorkQuery, Paged, QueueQuery, PolicyQuery);

async fn list_folders(
    caller: Caller,
    Query(q): Query<FolderQuery>,
) -> Out<Json<Page<CaseSummary>>> {
    let filters =
        CaseFilters { statuses: q.statuses, subject_type: q.subject_type, query: q.query };
    Ok(Json(caller.read(|tx| folder::list(tx, &filters, q.cursor.as_deref(), *q.limit))?))
}

async fn create_folder(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<CreateCase>,
) -> Out<Created<Folder>> {
    Ok(Created(caller.write(|tx| folder::create(tx, &body, &key, None))?))
}

async fn open_folder(caller: Caller, Path(case): Path<String>) -> Out<Json<Folder>> {
    Ok(Json(caller.read(|tx| folder::open(tx, &case))?))
}

async fn add_note(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<AddNote>,
) -> Out<Created<CaseNote>> {
    Ok(Created(caller.write(|tx| folder::add_note(tx, &case, &body, &key, None))?))
}

async fn opportunity_of(
    caller: Caller,
    Path(case): Path<String>,
) -> Out<Json<OpportunityEvidence>> {
    Ok(Json(caller.read(|tx| opportunity::of_case(tx, &case))?))
}

async fn opportunity_done(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Request>,
) -> Out<Json<OpportunityEvidence>> {
    let key = traza_db::Key::new(key)?;
    Ok(Json(caller.read(|tx| opportunity::operation(tx, &key, &q.request_sha256))?))
}

async fn list(caller: Caller, Query(q): Query<WorkQuery>) -> Out<Json<Page<Summary>>> {
    let filter = WorkFilter {
        query: q.query.into_string(),
        kind: q.kind,
        case: None,
        candidate: q.candidate_id,
    };
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| cases.list(tx, &filter, q.cursor.as_deref(), *q.limit))?))
}

async fn create(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<CreateWork>,
) -> Out<Created<Revision>> {
    Ok(Created(start(&caller, &body, &key).await?))
}

/// Gathers the observations a new case starts from and saves its first version.
pub(crate) async fn start(
    caller: &Caller,
    body: &CreateWork,
    key: &traza_db::Key,
) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    let request = crate::request_hash("create", body);
    if let Some(done) = caller.read(|tx| cases.operation(tx, key, &request))? {
        return Ok(done);
    }
    caller.require("case:create")?;
    let mut found = Vec::new();
    if !body.candidate_ids.is_empty() {
        found = cases.companies(&caller.app, &body.candidate_ids).await?;
    } else if body.kind == Kind::Market && !body.market_query.is_empty() {
        found.push(cases.market(&caller.app, &body.market_query, &body.market_family).await?);
    }
    caller.write(|tx| cases.create(tx, body, found, key))
}

async fn get(
    caller: Caller,
    Path(case): Path<String>,
    Query(q): Query<AtVersion>,
) -> Out<Json<Revision>> {
    Ok(Json(caller.read(|tx| caller.get::<Cases>().get(tx, &case, q.revision))?))
}

async fn update(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<UpdateWork>,
) -> Out<Json<Revision>> {
    Ok(Json(caller.write(|tx| caller.get::<Cases>().update(tx, &case, &body, &key))?))
}

async fn history(
    caller: Caller,
    Path(case): Path<String>,
    Query(q): Query<Paged>,
) -> Out<Json<Page<HistoryItem>>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| cases.history(tx, &case, q.cursor.as_deref(), *q.limit))?))
}

async fn readiness(caller: Caller, Path(case): Path<String>) -> Out<Json<Readiness>> {
    Ok(Json(caller.read(|tx| caller.get::<Cases>().readiness(tx, &case))?))
}

async fn done(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Request>,
) -> Out<Json<Revision>> {
    let key = traza_db::Key::new(key)?;
    let work = caller.read(|tx| caller.get::<Cases>().operation(tx, &key, &q.request_sha256))?;
    Ok(Json(work.ok_or_else(|| {
        Error::missing("WORK_OPERATION_NOT_FOUND", "Ese cambio no quedó registrado.")
    })?))
}

async fn apply_policy(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<ApplyPolicy>,
) -> Out<Json<Revision>> {
    Ok(Json(caller.write(|tx| caller.get::<Cases>().apply_policy(tx, &case, &body, &key))?))
}

async fn assessments(
    caller: Caller,
    Path(case): Path<String>,
    Query(q): Query<AtVersion>,
) -> Out<Json<AssessmentView>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| cases.assessments(tx, &cases.get(tx, &case, q.revision)?))?))
}

async fn assess(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<RecordAssessment>,
) -> Out<Json<Revision>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| cases.assess_commercial(tx, &case, &body, &key))?))
}

async fn relationships(
    caller: Caller,
    Path(case): Path<String>,
    Query(q): Query<AtVersion>,
) -> Out<Json<RelationshipView>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| cases.relationships(tx, &cases.get(tx, &case, q.revision)?))?))
}

async fn record_relationship(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<RecordRelationship>,
) -> Out<Json<Revision>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| cases.record_relationship(tx, &case, &body, &key))?))
}

async fn review_relationship(
    caller: Caller,
    Path((case, assertion)): Path<(String, String)>,
    Key(key): Key,
    Body(body): Body<ReviewRelationship>,
) -> Out<Json<Revision>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| cases.review_relationship(tx, &case, &assertion, &body, &key))?))
}

async fn withdraw_relationship(
    caller: Caller,
    Path((case, assertion)): Path<(String, String)>,
    Key(key): Key,
    Body(body): Body<WithdrawRelationship>,
) -> Out<Json<Revision>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| cases.withdraw_relationship(tx, &case, &assertion, &body, &key))?))
}

async fn escalate(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<RequestEscalation>,
) -> Out<Json<Revision>> {
    Ok(Json(caller.write(|tx| caller.get::<Cases>().escalate(tx, &case, &body, &key))?))
}

async fn change_escalation(
    caller: Caller,
    Path((case, task)): Path<(String, String)>,
    Key(key): Key,
    Body(body): Body<ChangeEscalation>,
) -> Out<Json<Revision>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.write(|tx| cases.change_escalation(tx, &case, &task, &body, &key))?))
}

/// Reads the contract again and remembers exactly what was shown.
pub(crate) async fn renewal(
    caller: &Caller,
    case: &str,
    request: &RenewalRequest,
) -> Result<Preview> {
    let cases = caller.get::<Cases>();
    let (_, identity) = caller.read(|tx| cases.renewal_contract(tx, case, request))?;
    let proof = cases.contract(&caller.app, &identity).await?;
    caller.write(|tx| {
        cases.keep_proof(tx, &proof)?;
        cases.preview_renewal(tx, case, request, proof)
    })
}

async fn preview_renewal(
    caller: Caller,
    Path(case): Path<String>,
    Body(body): Body<RenewalRequest>,
) -> Out<Json<Preview>> {
    Ok(Json(renewal(&caller, &case, &body).await?))
}

async fn save_renewal(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<SaveRenewal>,
) -> Out<Json<Revision>> {
    Ok(Json(keep_renewal(&caller, &case, &body, &key)?))
}

pub(crate) fn keep_renewal(
    caller: &Caller,
    case: &str,
    body: &SaveRenewal,
    key: &traza_db::Key,
) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    let request = crate::request_hash(&format!("renewal-review:{case}"), body);
    caller.write(|tx| {
        if let Some(done) = cases.operation(tx, key, &request)? {
            return Ok(done);
        }
        let proof = cases.kept_proof(tx, &body.proof_id)?;
        cases.save_renewal(tx, case, body, proof, key)
    })
}

async fn members(caller: Caller) -> Out<Json<Value>> {
    let people = caller.read(|tx| {
        tx.require("case:read")?;
        tx.people()
    })?;
    let items: Vec<_> = people
        .iter()
        .map(|person| {
            json!({
                "principal_id": person.principal_id,
                "principal_type": person.principal_type,
                "name": person.name,
            })
        })
        .collect();
    Ok(Json(json!({ "items": items })))
}

async fn queue(caller: Caller, Query(q): Query<QueueQuery>) -> Out<Json<QueuePage>> {
    let defaults = QueueFilters::default();
    let filters = QueueFilters {
        query: q.query,
        kind: q.kind,
        assignment: q.assignment.unwrap_or(defaults.assignment),
        owner: q.owner,
        review_state: q.review_state,
        overdue: q.overdue,
        freshness: q.freshness.unwrap_or(defaults.freshness),
        acknowledged: q.acknowledged.unwrap_or(defaults.acknowledged),
    };
    Ok(Json(caller.read(|tx| queue::list(tx, &filters, q.cursor.as_deref(), *q.limit))?))
}

async fn acknowledge(
    caller: Caller,
    Path(case): Path<String>,
    Key(key): Key,
    Body(body): Body<Acknowledge>,
) -> Out<Json<Acknowledgement>> {
    Ok(Json(caller.write(|tx| caller.get::<Cases>().acknowledge(tx, &case, &body, &key))?))
}

async fn policies(caller: Caller, Query(q): Query<PolicyQuery>) -> Out<Json<Page<Policy>>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| cases.policies(tx, q.published_only, &q.cursor, *q.limit))?))
}

async fn create_policy(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<PolicyContent>,
) -> Out<Created<Policy>> {
    Ok(Created(caller.write(|tx| caller.get::<Cases>().create_policy(tx, &body, &key))?))
}

async fn test_policy(caller: Caller, Body(body): Body<PolicyContent>) -> Out<Json<PolicyPreview>> {
    caller.require("policy:manage")?;
    Ok(Json(policy::preview(body)))
}

async fn policy(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<PolicyQuery>,
) -> Out<Json<Policy>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| cases.policy(tx, &id, q.revision, q.published_only))?))
}

async fn draft_policy(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<DraftPolicy>,
) -> Out<Json<Policy>> {
    Ok(Json(caller.write(|tx| caller.get::<Cases>().draft_policy(tx, &id, &body, &key))?))
}

async fn policy_history(
    caller: Caller,
    Path(id): Path<String>,
    Query(q): Query<PolicyQuery>,
) -> Out<Json<Page<Policy>>> {
    let cases = caller.get::<Cases>();
    let page =
        caller.read(|tx| cases.policy_history(tx, &id, q.published_only, q.before, *q.limit))?;
    Ok(Json(page))
}

async fn publish_policy(
    caller: Caller,
    Path(id): Path<String>,
    Key(key): Key,
    Body(body): Body<PublishPolicy>,
) -> Out<Json<Policy>> {
    Ok(Json(caller.write(|tx| caller.get::<Cases>().publish_policy(tx, &id, &body, &key))?))
}

async fn policy_done(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Request>,
) -> Out<Json<Policy>> {
    let cases = caller.get::<Cases>();
    let policy = caller.read(|tx| cases.policy_operation(tx, &key, &q.request_sha256))?;
    Ok(Json(policy.ok_or_else(|| {
        Error::missing("POLICY_OPERATION_NOT_FOUND", "Ese cambio no quedó registrado.")
    })?))
}

async fn preview_assignment(
    caller: Caller,
    Body(body): Body<AssignmentInput>,
) -> Out<Json<AssignmentPreview>> {
    let cases = caller.get::<Cases>();
    Ok(Json(caller.read(|tx| cases.preview_assignment(tx, &body.target_owner, &body.items))?))
}

async fn assign(
    caller: Caller,
    Key(key): Key,
    Body(body): Body<ConfirmAssignment>,
) -> Out<Json<AssignmentReceipt>> {
    Ok(Json(caller.write(|tx| caller.get::<Cases>().assign(tx, &body, &key))?))
}

async fn assignment_done(
    caller: Caller,
    Path(key): Path<String>,
    Query(q): Query<Request>,
) -> Out<Json<AssignmentReceipt>> {
    let key = traza_db::Key::new(key)?;
    let cases = caller.get::<Cases>();
    let receipt = caller.read(|tx| cases.assignment(tx, &key, &q.request_sha256))?;
    Ok(Json(receipt.ok_or_else(|| {
        Error::missing("ASSIGNMENT_OPERATION_NOT_FOUND", "Esa asignación no quedó registrada.")
    })?))
}

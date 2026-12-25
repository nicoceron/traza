//! One check of a case against the lists, from the moment it is admitted until its answers are
//! kept in the case. Repeating the same request never asks or charges twice.

use std::time::{Duration, Instant};

use chrono::TimeDelta;
use serde_json::{Value, json};
use traza_access::plan::Compared;
use traza_cases::{
    Cases,
    policy::{Collection, Requirement},
    same_version, screening_request,
    work::{AtRevision, Evidence, EvidenceKind, Kind, Revision},
};
use traza_db::{Key, Tx};
use traza_kit::{Error, Result, digest};
use traza_source::usage::{self, Ending, Outcome};
use traza_web::{App, Caller, Shared};

use super::{
    LISTS, List, Subject,
    execution::{Execution, Operation, Progress, lost},
    keep::ready,
    list,
    screen::consult,
};
use crate::companies::known;

/// How long a check waits for lists that have to be read from their source.
const PATIENCE: Duration = Duration::from_secs(40);
/// How long a check may take before anybody can close it.
const LEASE: TimeDelta = TimeDelta::minutes(5);
/// How long a repeated request waits for the check that the first one began.
const COMPANY: Duration = Duration::from_secs(20);

/// Which lists a check asks when the case has no policy that says so.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Reach {
    /// The two of the published operation.
    Published,
    /// Every list about companies.
    All,
}

fn not_a_counterparty() -> Error {
    Error::invalid(
        "WORK_SCREENING_SCOPE_INVALID",
        "Las listas se consultan desde el caso de una contraparte con una empresa del directorio.",
    )
}

/// The only company of a counterparty case: its identifier in the directory and its evidence.
fn subject(work: &Revision) -> Result<&Evidence> {
    let mut companies = work.evidence.iter().filter(|item| item.kind == EvidenceKind::Directory);
    match (work.kind, companies.next(), companies.next()) {
        (Kind::Relationship, Some(company), None) if company.text("name").is_some() => Ok(company),
        _ => Err(not_a_counterparty()),
    }
}

/// The company of a case, as the plan of the workspace counts it.
pub fn compared(work: &Revision) -> Result<Compared> {
    let company = subject(work)?;
    Ok(Compared::new(company.text("name").unwrap_or_default(), company.text("tax_id")))
}

/// The lists a case has to be checked against. A policy decides when the case has one, and it may
/// leave every check to people or to private lists.
fn lists_for(work: &Revision, reach: Reach) -> Result<Vec<&'static List>> {
    let Some(policy) = traza_cases::policy::pinned(&work.evidence)? else {
        let published = |list: &&List| traza_cases::screening::LISTS.contains(&list.id);
        return Ok(LISTS
            .iter()
            .filter(|list| match reach {
                Reach::Published => published(list),
                Reach::All => !list.only_people(),
            })
            .collect());
    };
    let checks = policy.content.checks.iter().filter(|check| {
        check.collection == Collection::Reader && check.requirement != Requirement::NotApplicable
    });
    checks
        .map(|check| {
            list(&check.source_id).ok_or_else(|| {
                Error::invalid(
                    "WORK_POLICY_SOURCE_SCOPE_INVALID",
                    "La política de este caso pide una lista que Traza no consulta.",
                )
            })
        })
        .collect()
}

/// Identifiers of the lists that Traza would ask by itself about the company of a case.
pub fn asked(work: &Revision, reach: Reach) -> Result<Vec<&'static str>> {
    subject(work)?;
    Ok(lists_for(work, reach)?.iter().map(|list| list.id).collect())
}

/// Checks the company of a case and keeps every answer in it. Closing the page does not lose
/// an answer that is already on its way.
pub async fn check_case(
    caller: &Caller,
    case: &str,
    revision: i64,
    key: &Key,
    reach: Reach,
) -> Result<Revision> {
    let (caller, case, key) = (caller.clone(), case.to_owned(), key.clone());
    let body = AtRevision { expected_revision: revision };
    tokio::spawn(async move { run(&caller, &case, &body, &key, reach).await })
        .await
        .map_err(Error::internal)?
}

async fn run(
    caller: &Caller,
    case: &str,
    body: &AtRevision,
    key: &Key,
    reach: Reach,
) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    let request = screening_request(case, body);
    let (done, prior, work) = caller.read(|tx| {
        tx.require("entity:read")?;
        tx.require("case:write")?;
        let done = cases.operation(tx, key, &request)?;
        let prior = Execution::find(tx, cases, key, &request)?;
        Ok((
            done,
            prior.map(|prior| prior.publish(tx, cases)).transpose()?,
            cases.get(tx, case, None)?,
        ))
    })?;
    if let Some(done) = done {
        return Ok(done);
    }
    if let Some(prior) = prior {
        return follow(caller, prior, key, &request).await;
    }
    same_version(work.revision, body.expected_revision)?;
    subject(&work)?;
    let lists = lists_for(&work, reach)?;
    if lists.is_empty() {
        return Err(Error::invalid(
            "WORK_POLICY_NO_AUTOMATIC_CHECKS",
            "La política de este caso no pide ninguna lista que Traza consulte por su cuenta.",
        ));
    }
    let (admitted, mine) = caller.write(|tx| begin(tx, cases, &work, &lists, key, &request))?;
    if !mine || admitted.state != Progress::Running {
        return follow(caller, admitted, key, &request).await;
    }
    let done = match of_case(&caller.app, &work, reach).await {
        Ok(found) => caller.write(|tx| finish(tx, cases, key, &request, body, found)),
        Err(error) => Err(error),
    };
    if let Err(error) = &done {
        caller.write(|tx| fail(tx, cases, key, &request, error.code()))?;
    }
    done
}

/// What the lists of a case say today about its company, as evidence to keep in it. Batches and
/// watches use it too, and count what it used with [`ending`]. A case whose policy asks no list
/// gets nothing.
pub async fn of_case(app: &Shared, work: &Revision, reach: Reach) -> Result<Vec<Evidence>> {
    let company = subject(work)?;
    let lists = lists_for(work, reach)?;
    let read = ready(app, &lists, PATIENCE).await;
    let mut screened = consult(app, &about(app, company).await?, &lists).await?;
    let name = company.text("name").unwrap_or_default();
    let mut found = Vec::with_capacity(lists.len());
    for answer in &mut screened.lists {
        // The comparison always finds a copy, even when this same check had to read it first.
        answer.fetched |= read.contains(&answer.list.id);
        found.extend(answer.evidence(&company.source_identity, name)?);
    }
    Ok(found)
}

/// How a check with these answers ended, for the ledger of units.
pub fn ending(found: &[Evidence]) -> Ending<'static> {
    let complete = found.iter().all(|item| item.complete);
    let fetched = found.iter().filter(|item| item.payload["check"]["cache_status"] == "fetched");
    let calls = fetched.count();
    Ending {
        outcome: match (complete, calls) {
            (false, _) => Outcome::Partial,
            (true, 0) => Outcome::Reused,
            (true, _) => Outcome::Completed,
        },
        source_calls: i64::try_from(calls).ok(),
        sources: found.iter().map(|item| item.source_identity.to_string()).collect(),
        error_code: None,
    }
}

/// Whom to look for. What this installation remembers of the company includes its other names.
/// Otherwise there is what the case keeps, which in the oldest ones is only the name.
async fn about(app: &App, company: &Evidence) -> Result<Subject> {
    let name = company.text("name").unwrap_or_default();
    let kept =
        || Subject::parse(name, company.text("tax_id")).or_else(|_| Subject::parse(name, None));
    let Ok(found) = known::recognise(app, &company.source_identity).await else {
        return kept();
    };
    let others = known::remembered(app, &found.nit)?;
    let subject = Subject::company(std::iter::once(&found).chain(&others));
    subject.map_or_else(kept, Ok)
}

/// Admits a check, and says whether this request is the one that has to do it.
fn begin(
    tx: &Tx,
    cases: &Cases,
    work: &Revision,
    lists: &[&'static List],
    key: &Key,
    request: &str,
) -> Result<(Operation, bool)> {
    tx.require("entity:read")?;
    tx.require("case:write")?;
    if let Some(prior) = Execution::find(tx, cases, key, request)? {
        return Ok((prior.publish(tx, cases)?, false));
    }
    let current = cases.get(tx, &work.case_id, None)?;
    same_version(current.revision, work.revision)?;
    let until = tx.now() + LEASE;
    let key_hash = digest(&key.as_str());
    let mut next = Execution {
        principal_id: tx.principal_id()?.to_owned(),
        request_sha256: request.to_owned(),
        case_id: work.case_id.to_string(),
        expected_revision: work.revision,
        work_sha256: work.sha256.to_string(),
        sources: json!(lists.iter().map(|list| list.id).collect::<Vec<_>>()).to_string(),
        logical_key: format!("screening:{key_hash}"),
        lease_token: tx.id("screening-lease"),
        lease_until: until.stamp(),
        state: Progress::Running,
        attempt_id: None,
        result_revision: None,
        result_sha256: None,
        key_hash,
    };
    if usage::admit(tx, &next.unit(None), &compared(work)?, until)?.is_some() {
        next.state = Progress::Refused;
        next.attempt_id = tx.value(
            "SELECT attempt_id FROM usage_attempt WHERE tenant_id = ? AND logical_key = ?
             ORDER BY attempt_number DESC LIMIT 1",
            (tx.tenant()?, &next.logical_key),
        )?;
    }
    tx.run(
        "INSERT INTO screening_execution (tenant_id, key_hash, principal_id, request_sha256,
            case_id, expected_revision, work_sha256, source_ids_json, logical_key, lease_token,
            lease_until, state, attempt_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tx.tenant()?,
            &next.key_hash,
            &next.principal_id,
            &next.request_sha256,
            &next.case_id,
            next.expected_revision,
            &next.work_sha256,
            &next.sources,
            &next.logical_key,
            &next.lease_token,
            &next.lease_until,
            next.state,
            &next.attempt_id,
        ),
    )?;
    if next.state == Progress::Running {
        next.audit(tx, "admitted", None)?;
    }
    Ok((next.publish(tx, cases)?, true))
}

/// Saves the answers and closes the execution, both or neither.
fn finish(
    tx: &Tx,
    cases: &Cases,
    key: &Key,
    request: &str,
    body: &AtRevision,
    found: Vec<Evidence>,
) -> Result<Revision> {
    let execution = Execution::find(tx, cases, key, request)?.ok_or_else(lost)?;
    if execution.state != Progress::Running {
        return Err(stopped(&execution.publish(tx, cases)?)?);
    }
    let ending = ending(&found);
    let work = cases.capture_screening(tx, &execution.case_id, body, found, key)?;
    match execution.close(tx, &ending, Some(&work)) {
        // Without the ledger of units the case still keeps its answer. The execution stays
        // open, and repeating the request returns this same version.
        Err(error) if error.is("USAGE_NOT_READY") => Ok(work),
        closed => closed.map(|()| work),
    }
}

/// Closes an execution that could not end. One that somebody closed meanwhile stays as it is.
fn fail(tx: &Tx, cases: &Cases, key: &Key, request: &str, code: &str) -> Result<()> {
    let execution = Execution::find(tx, cases, key, request)?.ok_or_else(lost)?;
    if execution.state != Progress::Running {
        return Ok(());
    }
    let ending = Ending {
        outcome: Outcome::Failed,
        source_calls: None,
        sources: Vec::new(),
        error_code: Some(code),
    };
    match execution.close(tx, &ending, None) {
        Err(error) if error.is("USAGE_NOT_READY") => Ok(()),
        closed => closed,
    }
}

/// Answers a repeated request with what the first one gets, once it ends.
async fn follow(
    caller: &Caller,
    mut known: Operation,
    key: &Key,
    request: &str,
) -> Result<Revision> {
    let end = Instant::now() + COMPANY;
    while known.state == Progress::Running && !known.lease_expired && Instant::now() < end {
        tokio::time::sleep(Duration::from_millis(200)).await;
        known = caller.read(|tx| operation(tx, caller.get::<Cases>(), key, request))?;
    }
    outcome(caller, known)
}

/// What a finished or stopped execution answers to the request that started it.
fn outcome(caller: &Caller, operation: Operation) -> Result<Revision> {
    if let Some(revision) = operation.work_revision {
        let cases = caller.get::<Cases>();
        return caller.read(|tx| cases.get(tx, &operation.case_id, Some(revision)));
    }
    Err(stopped(&operation)?)
}

/// Why an execution has no answer for the request that started it.
fn stopped(operation: &Operation) -> Result<Error> {
    if let Some(refusal) = operation.usage.as_ref().and_then(|usage| usage.refusal.as_ref()) {
        let mut error = Error::policy(refusal.code.clone(), refusal.told());
        if let Value::Object(details) = serde_json::to_value(refusal)? {
            for (name, value) in details {
                error = error.with(&name, value);
            }
        }
        return Ok(error);
    }
    let code = format!("SCREENING_OPERATION_{}", operation.state.as_str().to_uppercase());
    let text = match operation.state {
        Progress::Running => "Esta consulta sigue en curso. Vuelve en un momento.",
        _ => "Esta consulta no terminó. Empieza una nueva.",
    };
    Ok(Error::conflict(code, text).with("operation", serde_json::to_value(operation)?))
}

/// Where a check stands, for whoever started it.
pub fn operation(tx: &Tx, cases: &Cases, key: &Key, request: &str) -> Result<Operation> {
    tx.require("case:read")?;
    let found = Execution::find(tx, cases, key, request)?;
    found.ok_or_else(missing)?.publish(tx, cases)
}

fn missing() -> Error {
    Error::missing("SCREENING_OPERATION_NOT_FOUND", "No hay una consulta con esa clave.")
}

/// Closes a check that somebody cancels or that ran out of time.
pub fn reconcile(
    tx: &Tx,
    cases: &Cases,
    key: &Key,
    request: &str,
    cancel: bool,
) -> Result<Operation> {
    tx.require("case:write")?;
    let execution = Execution::find(tx, cases, key, request)?.ok_or_else(missing)?;
    let expired = execution.until()? <= tx.now();
    if execution.state == Progress::Running && (cancel || expired) {
        let (outcome, code) = if expired {
            (Outcome::Interrupted, "RUN_LEASE_EXPIRED")
        } else {
            (Outcome::Cancelled, "RUN_CANCELLED")
        };
        let ending =
            Ending { outcome, source_calls: None, sources: Vec::new(), error_code: Some(code) };
        execution.close(tx, &ending, None)?;
    }
    operation(tx, cases, key, request)
}

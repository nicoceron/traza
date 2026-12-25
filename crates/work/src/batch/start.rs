//! Starts a review of companies: opens the cases that are missing, ties them to the policy,
//! watches them when somebody asks for it and leaves everything running. All of it or nothing.

use chrono::TimeDelta;
use serde::Serialize;
use serde_json::json;
use traza_cases::{
    Cases,
    policy::{ApplyPolicy, Policy},
    request_hash,
    work::{Content, CreateWork, Kind, Offering, Scope},
};
use traza_db::{Key, Tx};
use traza_kit::{Digest, Error, Identifier, List, Result, Str, canonical, text::excerpt};
use traza_market::{
    companies::{Company, published},
    names,
};
use traza_web::Caller;

use super::{
    create,
    intake::{Fate, Plan, Written, automatic, binding, plan, sized},
    preview::{self, Confirm, Input, Row},
    unattended,
};
use crate::{
    store::WRITE,
    watch::{self, Pace, Terms},
};

/// Rows that a batch has room for.
const ROWS: usize = 100;

/// Time that the watches of a batch leave it to read its companies before they do it themselves.
const FIRST: TimeDelta = TimeDelta::hours(3);

const ACTION: &str = "batch.companies";

/// What somebody asks for all the companies at once.
#[derive(Debug, Clone, Serialize)]
pub struct Order {
    pub title: Str<1, 140>,
    /// What the companies are to the workspace, for the cases that are opened.
    pub relationship: Str<0, 300>,
    pub activity: Str<0, 300>,
    /// How often to read their lists again from now on.
    pub watch: Option<Pace>,
    pub file: Option<String>,
    #[serde(skip)]
    pub policy: Option<Policy>,
    pub rows: Vec<Written>,
    /// Rows that cannot be reviewed stay out.
    pub leave_out: bool,
}

/// How an order ended.
pub enum Outcome {
    /// Batches that are running, in the order of the rows.
    Started(Vec<String>),
    /// Something changed since somebody saw what would happen.
    Changed(Plan),
}

/// Does what somebody saw. When something changed meanwhile, nothing starts and they see it
/// again.
pub async fn start(caller: &Caller, order: &Order, seen: &Digest, key: &Key) -> Result<Outcome> {
    caller.require("case:create")?;
    caller.require(WRITE)?;
    sized(order.rows.len(), "companies")?;
    if order.policy.as_ref().is_some_and(|policy| !automatic(policy)) {
        return Err(Error::invalid(
            "BATCH_POLICY_WITHOUT_LISTS",
            "Esa política no pide ninguna lista que Traza pueda consultar por su cuenta.",
        )
        .on("policy"));
    }
    let request = json!({"order": order, "policy": binding(order.policy.as_ref())});
    if let Some(done) = caller.read(|tx| tx.done(key, ACTION, &request))? {
        return Ok(Outcome::Started(serde_json::from_value(done)?));
    }
    let plan = plan(caller, &order.rows, order.policy.as_ref()).await?;
    let ready = plan.count(Fate::waits) == 0 || order.leave_out;
    if plan.digest() != seen.as_str() || !ready || plan.count(Fate::goes) == 0 {
        return Ok(Outcome::Changed(plan));
    }
    let cases = caller.get::<Cases>();
    let (tenant, batches) = caller.write(|tx| {
        let batches = tx.once(key, ACTION, &request, || launch(tx, cases, order, &plan, key))?;
        Ok((tx.tenant()?.to_owned(), batches))
    })?;
    for batch in &batches {
        unattended::start(&caller.app, &tenant, batch, &caller.viewer.principal);
    }
    Ok(Outcome::Started(batches))
}

/// One row that is ready, with its case.
struct Ready<'a> {
    number: usize,
    text: &'a str,
    case: String,
}

fn launch(tx: &Tx, cases: &Cases, order: &Order, plan: &Plan, key: &Key) -> Result<Vec<String>> {
    // A batch follows one policy, so the cases that follow another go in one of their own.
    let mut groups: Vec<(String, Vec<Ready>)> = Vec::new();
    for (at, row) in plan.rows.iter().enumerate() {
        let (policy, case) = match &row.fate {
            Fate::Case { case, policy } => (policy.clone(), case.clone()),
            Fate::New(company) => {
                (binding(order.policy.as_ref()), open(tx, cases, order, company, key)?)
            }
            Fate::Repeated(_) | Fate::Choose(_) | Fate::Out(..) => continue,
        };
        let ready = Ready { number: at + 1, text: &row.written.text, case };
        match groups.iter_mut().find(|(known, _)| *known == policy) {
            Some((_, rows)) => rows.push(ready),
            None => groups.push((policy, vec![ready])),
        }
    }
    let parts: Vec<(&str, &[Ready])> = groups
        .iter()
        .flat_map(|(policy, rows)| rows.chunks(ROWS).map(|rows| (policy.as_str(), rows)))
        .collect();
    let mut batches = Vec::with_capacity(parts.len());
    for (part, (policy, rows)) in parts.iter().enumerate() {
        let title = match parts.len() {
            1 => order.title.to_string(),
            many => format!("{}, parte {} de {many}", order.title, part + 1),
        };
        let key = key.part(&format!("part:{part}"));
        batches.push(one(tx, cases, order, (title, *policy, *rows), &key)?);
    }
    Ok(batches)
}

/// Saves one batch and leaves it running.
fn one(
    tx: &Tx,
    cases: &Cases,
    order: &Order,
    (title, policy, ready): (String, &str, &[Ready]),
    key: &Key,
) -> Result<String> {
    let rows = ready.iter().map(|row| Row {
        row_id: Str::clip(row.number.to_string()),
        case_id: Str::clip(&row.case),
    });
    let input = Input {
        title: Str::clip(title),
        policy_version: Str::clip(policy),
        rows: List::new(rows.collect::<Vec<_>>()).map_err(Error::internal)?,
        import_file: None,
    };
    let seen = preview::preview(tx, cases, &input)?;
    let confirm = Confirm {
        preview_sha256: Digest::new(seen.preview_sha256).map_err(Error::internal)?,
        input,
    };
    let batch = create(tx, cases, &confirm, key)?.batch_id;
    let written: Vec<_> = ready
        .iter()
        .map(|row| json!({"row_id": row.number.to_string(), "text": excerpt(row.text, 200)}))
        .collect();
    tx.run(
        "INSERT INTO work_batch_source VALUES (?, ?, ?, ?)",
        (tx.tenant()?, &batch, &order.file, canonical(&written)),
    )?;
    if let Some(pace) = order.watch {
        let terms = Terms { wait: FIRST, ..Terms::new(tx.principal_id()?, pace.hours()) };
        for row in ready {
            let work = cases.get(tx, &row.case, None)?;
            watch::follow(tx, cases, &work, &terms)?;
        }
    }
    unattended::begin(tx, &batch)?;
    Ok(batch)
}

/// Opens the case of a company that has none.
fn open(tx: &Tx, cases: &Cases, order: &Order, company: &Company, key: &Key) -> Result<String> {
    let question = "¿Podemos trabajar con esta empresa?";
    let mut scope = Scope::new(Str::clip(question), Str::clip("Colombia"), tx.now().local_date());
    scope.offering_kind = Offering::Mixed;
    scope.relationship = order.relationship.clone();
    scope.activity = order.activity.clone();
    let owner = Identifier::new(tx.principal_id()?).map_err(Error::internal)?;
    let candidate = Identifier::new(company.candidate_id.as_str()).map_err(Error::internal)?;
    let body = CreateWork {
        kind: Kind::Relationship,
        title: Str::clip(format!("Verificación de {}", names::company(&company.name))),
        content: Content::new(owner, scope),
        opportunity_case_id: None,
        candidate_ids: List::new(vec![candidate]).map_err(Error::internal)?,
        market_query: Str::default(),
        market_family: Str::default(),
    };
    let request = request_hash("batch-case", &body);
    let part = key.part(&format!("case:{}", company.nit));
    let work = cases.create_for(tx, &body, vec![published::evidence(company)?], &part, &request)?;
    if let Some(policy) = &order.policy {
        let apply = ApplyPolicy {
            expected_revision: work.revision,
            policy_id: policy.policy_id.clone(),
            policy_revision: policy.revision,
            policy_sha256: policy.sha256.clone(),
        };
        let part = key.part(&format!("policy:{}", company.nit));
        cases.apply_policy(tx, &work.case_id, &apply, &part)?;
    }
    Ok(work.case_id.to_string())
}

/// What somebody wrote in each row of a batch, by row.
pub fn written(tx: &Tx, batch: &str) -> Result<Vec<(String, String)>> {
    #[derive(serde::Deserialize)]
    struct Line {
        row_id: String,
        text: String,
    }
    let lines: Option<Vec<Line>> = tx.doc(
        "SELECT rows_json FROM work_batch_source WHERE tenant_id = ? AND batch_id = ?",
        (tx.tenant()?, batch),
    )?;
    Ok(lines.into_iter().flatten().map(|line| (line.row_id, line.text)).collect())
}

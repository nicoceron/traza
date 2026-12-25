//! One refresh of a case: what the lists it is checked against say today about its company.
//! Batches and watches share it, and compare what it finds with [`crate::compare`].

use std::collections::{BTreeMap, HashSet};

use chrono::TimeDelta;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::{
    Cases, Draft, policy, request_hash,
    work::{Evidence, EvidenceKind, Revision},
};
use traza_db::{Key, Tx};
use traza_kit::{At, Error, Result, digest};
use traza_market::lists::{self, Reach};
use traza_reports::lists::{Match, in_cases, matching::MatchStatus};
use traza_source::usage::{Ending, Outcome};
use traza_web::Shared;

/// What stands for the policy of a case that has none, where one has to be named.
pub const NO_POLICY: &str = "sin-politica";

/// Lists that one refresh may ask.
const LISTS: usize = 20;

/// Source questions that a stored observation has room for.
const CALLS: i64 = 2;

/// Hours that an answer counts as recent when no policy says how long.
const WEEK: i64 = 168;

/// What one list said, reduced to what tells two readings of it apart.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Collection {
    pub source_identity: String,
    /// Two readings only compare when they looked for the same company in the same way.
    pub comparison_key: String,
    pub revision: String,
    pub complete: bool,
    pub accepted: bool,
    /// Digest of each record about the company, by its identifier in the list.
    pub records: BTreeMap<String, String>,
}

impl Collection {
    /// Whether what it does not have is really not in the list.
    pub fn whole(&self) -> bool {
        self.complete && self.accepted
    }

    /// Whether both say the same about the same company, whatever edition of the list each read.
    fn says(&self, other: &Self) -> bool {
        self.comparison_key == other.comparison_key
            && self.whole() == other.whole()
            && self.records == other.records
    }
}

/// What every list of a case said at one time.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Observation {
    pub case_id: String,
    pub case_revision: i64,
    pub observed_at: At,
    pub policy_version: String,
    pub collections: Vec<Collection>,
    #[serde(default)]
    pub shared_reuse: bool,
    pub source_calls: i64,
    #[serde(default)]
    pub source_cost: Decimal,
    #[serde(default = "dollars")]
    pub cost_currency: String,
}

fn dollars() -> String {
    "USD".into()
}

impl Observation {
    pub fn whole(&self) -> bool {
        self.collections.iter().all(Collection::whole)
    }

    /// What the next reading compares with. A list that could not be read whole this time keeps
    /// the last reading that was, so a failure never hides what changed in it later.
    #[must_use]
    pub fn over(mut self, before: Option<Self>) -> Self {
        let known = before.map(|before| before.collections).unwrap_or_default();
        for item in self.collections.iter_mut().filter(|item| !item.whole()) {
            let last = known.iter().find(|last| {
                last.whole()
                    && last.source_identity == item.source_identity
                    && last.comparison_key == item.comparison_key
            });
            if let Some(last) = last {
                *item = last.clone();
            }
        }
        self
    }

    /// How a refresh that found this ended, for the ledger of units.
    pub fn ending(&self) -> Ending<'static> {
        Ending {
            outcome: match (self.whole(), self.shared_reuse) {
                (false, _) => Outcome::Partial,
                (true, true) => Outcome::Reused,
                (true, false) => Outcome::Completed,
            },
            source_calls: Some(self.source_calls),
            sources: self.collections.iter().map(|item| item.source_identity.clone()).collect(),
            error_code: None,
        }
    }
}

/// Lists that a refresh of a case asks.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Asked {
    pub official: Vec<&'static str>,
    pub private: Vec<String>,
}

impl Asked {
    /// Nothing to ask is an error, because such a refresh would look like a clean answer.
    pub fn of(work: &Revision) -> Result<Self> {
        let asked = Self {
            official: lists::asked(work, Reach::All)?,
            private: in_cases::rules(work)?.iter().map(|rule| rule.source_id.to_string()).collect(),
        };
        match asked.official.len() + asked.private.len() {
            1..=LISTS => Ok(asked),
            _ => Err(Error::invalid(
                "REPEAT_REFRESH_SCOPE",
                "Este caso no tiene listas que Traza pueda consultar por su cuenta.",
            )),
        }
    }

    pub fn allowed(&self, tx: &Tx) -> Result<()> {
        tx.require("entity:read")?;
        if self.private.is_empty() { Ok(()) } else { tx.require("private_list:screen") }
    }
}

/// The policy a case follows, as batches and watches name it.
pub fn policy_of(work: &Revision) -> &str {
    let policy = work.content.scope.policy_version.as_str();
    if policy.is_empty() { NO_POLICY } else { policy }
}

/// Fails when a case stopped being about what somebody began to look up: another company,
/// another policy or other lists. Anything else that people do in it does not matter.
pub fn same_question(before: &Revision, now: &Revision) -> Result<()> {
    let company = |work: &Revision| work.subject().map(|item| item.payload.clone());
    if policy_of(before) == policy_of(now)
        && Asked::of(before)? == Asked::of(now)?
        && company(before) == company(now)
    {
        return Ok(());
    }
    Err(Error::conflict(
        "CASE_REVISION_CHANGED",
        "El caso cambió de empresa o de política mientras se revisaba.",
    ))
}

/// What has to be looked up outside any transaction.
pub struct Found {
    official: Vec<Evidence>,
    /// Lists that this installation cannot ask, for lack of a key or of permission. The case
    /// says that somebody has to look at them, and a refresh is whole without them.
    by_hand: HashSet<&'static str>,
    nit: Option<String>,
}

impl Found {
    /// What the lists that could be asked said.
    fn told(&self) -> Vec<&Evidence> {
        self.official.iter().filter(|item| !self.by_hand.contains(list_of(item))).collect()
    }
}

/// Asks the official lists, and the whole number of the company when a private list needs it.
pub async fn ask(app: &Shared, work: &Revision) -> Result<Found> {
    let asked = Asked::of(work)?;
    let official = lists::of_case(app, work, Reach::All).await?;
    let closed = |id: &&str| lists::list(id).is_some_and(|list| lists::closed(app, list).is_some());
    let mut by_hand: HashSet<&'static str> =
        asked.official.iter().copied().filter(closed).collect();
    if by_hand.len() == asked.official.len() && asked.private.is_empty() {
        // With every source switched off nothing was looked up, and that is a failure.
        by_hand.clear();
    }
    let nit = match in_cases::company(work)? {
        Some(company) if !asked.private.is_empty() => app.get::<Cases>().nit(app, &company).await?,
        _ => None,
    };
    Ok(Found { official, by_hand, nit })
}

/// A list that could not be read says nothing. The case keeps the last answer it had, with its
/// date, unless even that partial reading names the company.
fn silent(work: &Revision, item: &Evidence) -> bool {
    let named = item.payload["check"]["candidates"].as_array().is_some_and(|all| !all.is_empty());
    !item.complete && !named && work.evidence(&item.evidence_id).is_some_and(|old| old.complete)
}

/// When a run writes another version of the case.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Save {
    /// Somebody asked for it and expects to see its date.
    Always,
    /// Only when the lists say something else, or before what the case has gets old. A company
    /// that is read every day would otherwise bury what people did in its case.
    News,
}

/// Saves what the lists said as the next version of the case, in the transaction that closes
/// the run, and reduces it to what the next run will be compared with.
pub fn keep(
    tx: &Tx,
    cases: &Cases,
    work: &Revision,
    found: &Found,
    run: &str,
    save: Save,
) -> Result<Observation> {
    let asked = Asked::of(work)?;
    asked.allowed(tx)?;
    let news: Vec<Evidence> =
        found.official.iter().filter(|item| !silent(work, item)).cloned().collect();
    let mut draft = Draft::from(work);
    if !news.is_empty() {
        draft = cases.compose_screening(work, news.clone())?;
    }
    if !asked.private.is_empty() {
        in_cases::add(tx, work, &mut draft, found.nit.as_deref())?;
    }
    let nothing = news.is_empty() && asked.private.is_empty();
    if nothing || (save == Save::News && settled(work, &draft.evidence, tx.now())?) {
        return observe(work, &draft.evidence, &asked, &found.told());
    }
    let body = json!({"expected_revision": work.revision});
    let request = request_hash(&format!("repeat-refresh:{}", work.case_id), &body);
    let saved = cases.append(tx, work, draft, &Key::new(digest(&run))?, &request)?;
    observe(&saved, &saved.evidence, &asked, &found.told())
}

/// The list that an answer came from.
fn list_of(item: &Evidence) -> &str {
    item.source_identity.rsplit(':').next().unwrap_or_default()
}

/// Whether a case already has everything that was found, read recently enough for its policy.
fn settled(work: &Revision, found: &[Evidence], now: At) -> Result<bool> {
    let policy = policy::pinned(&work.evidence)?;
    let rules = policy.map(|policy| policy.content.checks.into_vec()).unwrap_or_default();
    for item in found {
        let Some(old) = work.evidence(&item.evidence_id) else { return Ok(false) };
        if old == item {
            continue;
        }
        let same = match item.kind {
            // A comparison names the version of the list it used, so a new version counts.
            EvidenceKind::PrivateList => {
                old.source_revision == item.source_revision
                    && of_private(work, old)?.says(&of_private(work, item)?)
            }
            _ => of_official(old).says(&of_official(item)),
        };
        let rule = rules.iter().find(|rule| *rule.source_id == *list_of(item));
        let good_for = rule.map_or(WEEK, |rule| rule.freshness_hours) / 2;
        if !same || now - old.observed_at >= TimeDelta::hours(good_for) {
            return Ok(false);
        }
    }
    Ok(true)
}

fn observe(
    work: &Revision,
    evidence: &[Evidence],
    asked: &Asked,
    official: &[&Evidence],
) -> Result<Observation> {
    let own = evidence.iter().filter(|item| {
        item.kind == EvidenceKind::PrivateList && asked.private.iter().any(|id| id == list_of(item))
    });
    let own: Vec<&Evidence> = own.collect();
    let mut collections: Vec<Collection> = official.iter().copied().map(of_official).collect();
    for item in &own {
        collections.push(of_private(work, item)?);
    }
    let how = |item: &Evidence, word: &str| item.payload["check"]["cache_status"] == word;
    let read_at = official.iter().chain(&own).map(|item| item.observed_at).max();
    let fetched = official.iter().filter(|item| how(item, "fetched")).count();
    Ok(Observation {
        case_id: work.case_id.to_string(),
        case_revision: work.revision,
        observed_at: read_at.unwrap_or(work.updated_at),
        policy_version: policy_of(work).to_owned(),
        collections,
        shared_reuse: own.is_empty() && official.iter().all(|item| how(item, "reused")),
        source_calls: i64::try_from(fetched).unwrap_or(CALLS).min(CALLS),
        source_cost: Decimal::ZERO,
        cost_currency: dollars(),
    })
}

fn of_official(item: &Evidence) -> Collection {
    let check = &item.payload["check"];
    let mut not_checked: Vec<&str> =
        check["not_checked"].as_array().into_iter().flatten().filter_map(Value::as_str).collect();
    not_checked.sort_unstable();
    let mut scope = json!({
        "subject": item.payload["subject_id"],
        "name": item.payload["subject_name"],
        "source": check["source_id"],
        "normalization": check["normalization_version"],
        "not_checked": not_checked,
        "aliases_complete": check["aliases_complete"].as_bool().unwrap_or(true),
    });
    // What was made up for a demonstration never compares with what a real list says.
    if check["sample"] == true {
        scope["sample"] = json!(true);
    }
    let mut records: BTreeMap<&str, Vec<Value>> = BTreeMap::new();
    for candidate in check["candidates"].as_array().into_iter().flatten() {
        let Some(id) = candidate["listing_id"].as_str() else { continue };
        let mut record = candidate.clone();
        if let Value::Object(fields) = &mut record {
            // How Traza words its reasons is not a change in the list.
            for words in ["why", "against", "url"] {
                fields.remove(words);
            }
        }
        records.entry(id).or_default().push(record);
    }
    Collection {
        source_identity: item.source_identity.to_string(),
        comparison_key: digest(&scope),
        revision: item.source_revision.to_string(),
        complete: item.complete,
        accepted: matches!(item.list_status(), Some("matched" | "no_name_candidate")),
        records: records.into_iter().map(|(id, rows)| (id.to_owned(), digest_all(rows))).collect(),
    }
}

/// Digest of several records whatever their order.
fn digest_all(mut rows: Vec<Value>) -> String {
    rows.sort_by_cached_key(digest);
    digest(&rows)
}

fn of_private(work: &Revision, item: &Evidence) -> Result<Collection> {
    let found: Match = serde_json::from_value(Value::Object(item.payload.clone()))?;
    let mut not_checked = found.not_checked.clone();
    not_checked.sort_unstable();
    let scope = json!({
        "kind": "private_list",
        "tenant": work.tenant_id,
        "subject": found.subject,
        "list": found.list.list_id,
        "purpose": found.list.purpose_code,
        "normalization": found.normalization,
        "not_checked": not_checked,
    });
    Ok(Collection {
        source_identity: item.source_identity.to_string(),
        comparison_key: digest(&scope),
        revision: item.source_revision.to_string(),
        // An entry whose validity ended was not removed from the list.
        complete: item.complete && found.list.expired_entries_excluded == 0,
        accepted: found.status != MatchStatus::Unavailable,
        records: found
            .candidates
            .iter()
            .map(|entry| (entry.entry_id.to_string(), digest(entry)))
            .collect(),
    })
}

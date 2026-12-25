//! What somebody pasted or uploaded, company by company, and what Traza would do with each one.
//! Nothing is saved here, and a name that may be several companies is never decided for anyone.

use std::{
    cmp::Reverse,
    collections::{BTreeMap, HashMap, HashSet},
};

use traza_cases::{
    Cases, cases_about,
    named::cases_of,
    policy::{Collection, Policy, Requirement},
    work::{Kind, Revision},
};
use traza_db::Tx;
use traza_kit::{Error, Identifier, Result, digest, nit, text::words};
use traza_market::{
    companies::{Asked, Company, Directory, Many, NamedMany, describe_many, name_of, named_many},
    names,
};
use traza_web::Caller;

use super::preview::suitable;
use crate::{
    refresh::{NO_POLICY, policy_of},
    said::company,
    store::{self, READ},
};

/// Companies that one review takes. More than a hundred make two batches.
pub const MOST: usize = 200;

/// One row as somebody wrote it.
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub struct Written {
    pub text: String,
    /// NIT of the company that somebody chose among the ones with that name.
    pub chosen: Option<String>,
}

impl Written {
    pub fn new(text: impl Into<String>) -> Self {
        Self { text: text.into(), chosen: None }
    }
}

/// What would happen with one row.
#[derive(Debug, Clone)]
pub enum Fate {
    /// The company already has a case, which follows this policy.
    Case { case: String, policy: String },
    /// A case is opened for it.
    New(Box<Company>),
    /// It is the same company as an earlier row, by its position.
    Repeated(usize),
    /// Several companies answer to that name.
    Choose(Vec<Company>),
    /// It cannot be reviewed: why, and the case that somebody would have to change.
    Out(&'static str, Option<String>),
}

impl Fate {
    /// Whether the row would be reviewed.
    pub fn goes(&self) -> bool {
        matches!(self, Self::Case { .. } | Self::New(_))
    }

    /// Whether somebody has to solve it or leave it out.
    pub fn waits(&self) -> bool {
        matches!(self, Self::Choose(_) | Self::Out(..))
    }
}

#[derive(Debug, Clone)]
pub struct Row {
    pub written: Written,
    /// Name of the company, or title of its case.
    pub name: Option<String>,
    pub nit: Option<String>,
    pub fate: Fate,
}

/// What Traza would do with everything that somebody wrote.
pub struct Plan {
    pub rows: Vec<Row>,
    /// Directories that could not be read, and why.
    pub failures: Vec<(Directory, Error)>,
}

impl Plan {
    pub fn count(&self, which: impl Fn(&Fate) -> bool) -> usize {
        self.rows.iter().filter(|row| which(&row.fate)).count()
    }

    /// Digest of the companies that would be reviewed and how, to start only what somebody saw.
    pub fn digest(&self) -> String {
        let goes = self.rows.iter().filter_map(|row| match &row.fate {
            Fate::Case { case, policy } => Some(format!("case:{case}:{policy}")),
            Fate::New(company) => Some(format!("new:{}", company.nit)),
            Fate::Repeated(_) | Fate::Choose(_) | Fate::Out(..) => None,
        });
        let mut goes: Vec<String> = goes.collect();
        goes.sort_unstable();
        digest(&goes)
    }
}

/// The policy of new cases as batches name it.
pub fn binding(policy: Option<&Policy>) -> String {
    policy.map_or_else(|| NO_POLICY.to_owned(), Policy::binding)
}

/// Whether Traza can ask something by itself for a policy.
pub fn automatic(policy: &Policy) -> bool {
    policy.content.checks.iter().any(|check| {
        check.collection != Collection::Manual && check.requirement != Requirement::NotApplicable
    })
}

fn company_number(text: &str) -> bool {
    matches!(Asked::parse(text), Ok(Asked::Nit(_)))
}

/// Splits what somebody pasted. Each line is a company, and a line with only numbers may carry
/// several.
pub fn lines(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    for line in text.lines() {
        // Lists copied from documents bring their bullets.
        let line = line.trim_start_matches(['•', '*', '-', '–', ' ', '\u{a0}']).trim();
        let parts: Vec<&str> =
            line.split([',', ';']).map(str::trim).filter(|part| !part.is_empty()).collect();
        let number = |part: &&str| {
            !part.contains(char::is_alphabetic)
                && nit::parse(part).is_some_and(|number| number.base.len() > 5)
        };
        if parts.len() > 1 && parts.iter().all(number) {
            out.extend(parts.into_iter().map(str::to_owned));
        } else if !line.is_empty() {
            out.push(line.to_owned());
        }
    }
    out
}

/// The only tax number of a company inside a text that also says other things.
fn number_in(text: &str) -> Option<&str> {
    let parts = text.split(|c: char| !(c.is_ascii_digit() || matches!(c, '.' | '-')));
    let parts = parts.map(|part| part.trim_matches(['.', '-']));
    let mut numbers = parts.filter(|part| company_number(part));
    numbers.next().filter(|_| numbers.next().is_none())
}

/// What a row names.
enum Meaning {
    Case(String),
    Nit(String),
    Name(String),
    Wrong(&'static str),
}

impl Meaning {
    fn of(row: &Written, cases: &HashSet<String>) -> Self {
        if let Some(nit) = &row.chosen {
            return Self::Nit(nit.clone());
        }
        if row.text.is_empty() {
            return Self::Wrong("BATCH_ROW_EMPTY");
        }
        if cases.contains(&row.text) {
            return Self::Case(row.text.clone());
        }
        let text = if company_number(&row.text) {
            &row.text
        } else {
            number_in(&row.text).unwrap_or(&row.text)
        };
        match Asked::parse(text) {
            Ok(Asked::Nit(base)) => Self::Nit(base),
            Ok(Asked::Name(name)) => Self::Name(name),
            Err(error) if error.is("DIRECTORY_NIT_INVALID") => Self::Wrong("BATCH_NIT_INVALID"),
            Err(error) if error.is("DIRECTORY_DV_INVALID") => Self::Wrong("BATCH_DV_INVALID"),
            Err(_) => Self::Wrong("BATCH_NAME_INVALID"),
        }
    }
}

/// Looks every row up in the directories and in the cases of the workspace. Without a policy,
/// each company that already has a case follows the one of its case.
pub async fn plan(caller: &Caller, rows: &[Written], policy: Option<&Policy>) -> Result<Plan> {
    caller.require(READ)?;
    let texts: Vec<&str> = rows.iter().map(|row| row.text.as_str()).collect();
    let closed = caller.read(|tx| store::closed(tx, &texts))?;
    let cases = texts.iter().filter(|text| !closed.contains(**text));
    let cases: HashSet<String> = cases.map(|text| (*text).to_owned()).collect();
    let meanings: Vec<Meaning> = rows.iter().map(|row| Meaning::of(row, &cases)).collect();
    let (mut nits, mut names) = (Vec::new(), Vec::new());
    for meaning in &meanings {
        match meaning {
            Meaning::Nit(nit) if !nits.contains(nit) => nits.push(nit.clone()),
            Meaning::Name(name) if !names.contains(name) => names.push(name.clone()),
            _ => {}
        }
    }
    let known = describe_many(&caller.app, &nits, Directory::ALL).await?;
    let named = named_many(&caller.app, &names, Directory::ALL).await?;
    let found = Found { known, names: &names, named };
    let seen: Vec<Seen> = meanings.into_iter().map(|meaning| found.see(meaning)).collect();
    let policy = policy.map(Policy::binding);
    let fates = caller.read(|tx| fates(tx, caller.get::<Cases>(), &seen, policy.as_deref()))?;
    let mut plan = Plan { rows: Vec::with_capacity(rows.len()), failures: found.failures() };
    for ((written, seen), (fate, company)) in rows.iter().zip(seen).zip(fates) {
        plan.rows.push(Row {
            written: written.clone(),
            name: seen.name.or(company),
            nit: seen.nit,
            fate,
        });
    }
    Ok(plan)
}

/// What the directories know of one row.
#[derive(Default)]
struct Seen {
    case: Option<String>,
    nit: Option<String>,
    name: Option<String>,
    /// Descriptions of the company, the main one first.
    descriptions: Vec<Company>,
    choices: Vec<Company>,
    wrong: Option<&'static str>,
}

/// What the directories said of every row at once.
struct Found<'a> {
    known: Many,
    names: &'a [String],
    named: NamedMany,
}

impl Found<'_> {
    fn failures(&self) -> Vec<(Directory, Error)> {
        let mut failed: Vec<(Directory, Error)> = Vec::new();
        for (directory, error) in self.known.failures.iter().chain(&self.named.failures) {
            if failed.iter().all(|(known, _)| known != directory) {
                failed.push((*directory, error.clone()));
            }
        }
        failed
    }

    /// Not finding a company is only an answer when every directory could be read.
    fn unknown(&self) -> &'static str {
        let read = self.known.failures.is_empty() && self.named.failures.is_empty();
        if read { "BATCH_COMPANY_UNKNOWN" } else { "BATCH_DIRECTORY_UNAVAILABLE" }
    }

    fn see(&self, meaning: Meaning) -> Seen {
        match meaning {
            Meaning::Case(case) => Seen { case: Some(case), ..Seen::default() },
            Meaning::Wrong(code) => Seen { wrong: Some(code), ..Seen::default() },
            Meaning::Nit(nit) => {
                let descriptions = self.known.companies.get(&nit).cloned().unwrap_or_default();
                Seen {
                    name: name_of(&descriptions).map(names::company),
                    wrong: descriptions.is_empty().then(|| self.unknown()),
                    nit: Some(nit),
                    descriptions,
                    ..Seen::default()
                }
            }
            Meaning::Name(name) => self.named(&name),
        }
    }

    fn named(&self, name: &str) -> Seen {
        let at = self.names.iter().position(|known| known == name);
        let named = at.and_then(|at| self.named.found.get(at)).cloned().unwrap_or_default();
        match named.companies.first() {
            None => Seen { wrong: Some(self.unknown()), ..Seen::default() },
            Some(first) if named.sure => Seen {
                nit: Some(first.nit.clone()),
                name: Some(names::company(&first.name)),
                descriptions: vec![first.clone()],
                ..Seen::default()
            },
            Some(_) => Seen { choices: named.companies, ..Seen::default() },
        }
    }
}

/// The counterparty cases of each company, the last one that changed first.
fn cases_by_nit(tx: &Tx, cases: &Cases, seen: &[Seen]) -> Result<HashMap<String, Vec<Revision>>> {
    let nits: Vec<String> = seen.iter().filter_map(|row| row.nit.clone()).collect();
    let mut owners: BTreeMap<String, String> = BTreeMap::new();
    for row in seen {
        for (nit, company) in
            row.nit.iter().flat_map(|nit| row.descriptions.iter().map(move |c| (nit, c)))
        {
            owners.insert(company.candidate_id.clone(), nit.clone());
        }
    }
    let ids: Vec<Identifier> =
        owners.keys().filter_map(|id| Identifier::new(id.as_str()).ok()).collect();
    let mut pairs = cases_of(tx, &nits)?;
    let about = cases_about(tx, &ids)?.into_iter();
    pairs.extend(about.filter_map(|(id, case)| Some((owners.get(&id)?.clone(), case))));
    pairs.sort_unstable();
    pairs.dedup();
    let mut out: HashMap<String, Vec<Revision>> = HashMap::new();
    for (nit, case) in pairs {
        // Folders whose work never started have no version to review.
        let Some(work) = open_case(tx, cases, &case)? else { continue };
        if work.kind == Kind::Relationship {
            out.entry(nit).or_default().push(work);
        }
    }
    for works in out.values_mut() {
        works.sort_by_key(|work| Reverse(work.updated_at));
    }
    Ok(out)
}

fn open_case(tx: &Tx, cases: &Cases, case: &str) -> Result<Option<Revision>> {
    match cases.get(tx, case, None) {
        Ok(work) => Ok(Some(work)),
        Err(error) if store::unavailable(&error) => Ok(None),
        Err(error) => Err(error),
    }
}

/// What happens with each row, and the company of its case when it has one.
fn fates(
    tx: &Tx,
    cases: &Cases,
    seen: &[Seen],
    policy: Option<&str>,
) -> Result<Vec<(Fate, Option<String>)>> {
    let by_nit = cases_by_nit(tx, cases, seen)?;
    let mut first: HashMap<String, usize> = HashMap::new();
    let mut out = Vec::with_capacity(seen.len());
    for (at, row) in seen.iter().enumerate() {
        let works = match (&row.case, &row.nit) {
            (Some(case), _) => open_case(tx, cases, case)?.into_iter().collect(),
            (None, Some(nit)) => by_nit.get(nit).cloned().unwrap_or_default(),
            (None, None) => Vec::new(),
        };
        // A company may have several cases, and one that can go on is better than the newest.
        let fated: Vec<(Fate, &Revision)> =
            works.iter().map(|work| (with_case(work, policy), work)).collect();
        let best = fated.iter().position(|(fate, _)| fate.goes()).unwrap_or_default();
        let (fate, key, company) = match fated.into_iter().nth(best) {
            Some((fate, work)) => (fate, Some(work.case_id.to_string()), Some(company(work))),
            None => (alone(row), row.nit.clone(), None),
        };
        let earlier = key.as_ref().and_then(|key| first.get(key).copied());
        out.push(match (fate.goes(), earlier) {
            (true, Some(earlier)) => (Fate::Repeated(earlier), company),
            _ => {
                if let (true, Some(key)) = (fate.goes(), key) {
                    first.insert(key, at);
                }
                (fate, company)
            }
        });
    }
    Ok(out)
}

fn with_case(work: &Revision, policy: Option<&str>) -> Fate {
    let policy = policy.unwrap_or_else(|| policy_of(work));
    let case = work.case_id.to_string();
    match suitable(work, policy) {
        Ok(_) => Fate::Case { case, policy: policy.to_owned() },
        Err(code) => Fate::Out(why(&code), Some(case)),
    }
}

/// What happens with a company that has no case.
fn alone(row: &Seen) -> Fate {
    match (row.descriptions.first(), row.wrong) {
        (Some(company), _) => Fate::New(Box::new(company.clone())),
        (None, _) if !row.choices.is_empty() => Fate::Choose(row.choices.clone()),
        (None, wrong) => Fate::Out(wrong.unwrap_or("CASE_UNAVAILABLE"), None),
    }
}

fn why(code: &str) -> &'static str {
    ["POLICY_VERSION_MISMATCH", "RELATIONSHIP_CASE_REQUIRED", "SELECTED_SOURCE_IDENTITY_REQUIRED"]
        .into_iter()
        .find(|known| *known == code)
        .unwrap_or("REPEAT_REFRESH_SCOPE")
}

/// Whether what somebody wrote already says the name that is shown.
pub fn says(written: &str, name: &str) -> bool {
    words(written) == words(name)
}

/// Fails when there is nothing to do or it is too much for one review.
pub fn sized(count: usize, field: &str) -> Result<()> {
    match count {
        0 => Err(Error::validation(Some(field.into()), "BATCH_ROWS_REQUIRED")),
        1..=MOST => Ok(()),
        count => Err(Error::invalid(
            "BATCH_TOO_MANY_COMPANIES",
            format!(
                "Se pueden revisar hasta {MOST} empresas a la vez y aquí hay {}. Divide la lista.",
                traza_kit::fmt::int(count as i64)
            ),
        )
        .on(field)),
    }
}

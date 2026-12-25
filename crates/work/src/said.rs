//! What the lists say today about the company of a case, for lists of many companies and for
//! the files that people download.

use std::collections::HashSet;

use traza_cases::{
    Cases,
    ui::words,
    work::{Evidence, EvidenceKind, Outcome, Review, ReviewCheck, Revision},
};
use traza_db::Tx;
use traza_kit::{At, Error, Result, fmt};
use traza_market::{lists, names};
use traza_web::App;

use crate::store;

/// The answers of a case, by what somebody has to do about them.
#[derive(Debug, Clone, Default)]
pub struct Said {
    pub case_id: String,
    /// The company, or the title of the case when it does not say which one it is.
    pub company: String,
    pub nit: Option<String>,
    /// Lists with a possible match that nobody has judged.
    pub open: Vec<String>,
    /// Lists whose match a person accepted.
    pub on: Vec<String>,
    /// Lists that do not name it, or whose match a person discarded.
    pub clean: usize,
    /// Lists without a complete answer, by identifier and name.
    pub unread: Vec<(String, String)>,
    /// Official lists that the case has to be checked against.
    pub asks: Vec<&'static str>,
    /// When the oldest of its answers was read.
    pub read_at: Option<At>,
}

/// What stands out about a company.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    /// A person has to look at a possible match.
    Open,
    /// A person confirmed that it is on a list.
    On,
    Clean,
    /// No list has answered yet.
    Nothing,
}

impl Said {
    pub fn of(work: &Revision) -> Self {
        let mut said = Self {
            case_id: work.case_id.to_string(),
            company: company(work),
            nit: work.subject().and_then(words::nit),
            asks: lists::asked(work, lists::Reach::All).unwrap_or_default(),
            ..Self::default()
        };
        for check in &work.content.checks {
            let Some(item) = answer(work, check) else { continue };
            let name = check.label.to_string();
            said.read_at = match said.read_at {
                Some(at) if at <= item.observed_at => Some(at),
                _ => Some(item.observed_at),
            };
            if !item.complete {
                let list = item.source_identity.rsplit(':').next().unwrap_or_default();
                said.unread.push((list.to_owned(), name.clone()));
            }
            match (check.outcome, check.review) {
                (Outcome::Candidate, Review::Accepted) => said.on.push(name),
                (Outcome::Candidate, Review::RejectedMatch) => said.clean += 1,
                (Outcome::Candidate, _) => said.open.push(name),
                (Outcome::NoMatch, _) => said.clean += 1,
                _ => {}
            }
        }
        said
    }

    pub fn verdict(&self) -> Verdict {
        if !self.open.is_empty() {
            Verdict::Open
        } else if !self.on.is_empty() {
            Verdict::On
        } else if self.clean > 0 {
            Verdict::Clean
        } else {
            Verdict::Nothing
        }
    }

    /// Lists without an answer that Traza could have read, unlike the ones that it never can.
    pub fn missing(&self, by_hand: &[&str]) -> Vec<&str> {
        let unread = self.unread.iter().filter(|(id, _)| !by_hand.contains(&id.as_str()));
        unread.map(|(_, name)| name.as_str()).collect()
    }
}

/// The company of a case as a person would write it, or the title of a case without one.
pub fn company(work: &Revision) -> String {
    let name = work.subject().and_then(|item| item.text("name"));
    name.map_or_else(|| work.title.to_string(), names::company)
}

/// What a list, official or private, answered to a check of a case.
pub fn answer<'a>(work: &'a Revision, check: &ReviewCheck) -> Option<&'a Evidence> {
    let mut answers = check.evidence_ids.iter().filter_map(|id| work.evidence(id));
    answers.find(|item| matches!(item.kind, EvidenceKind::Screening | EvidenceKind::PrivateList))
}

/// What the lists say of the last version of each case, for the ones that can be opened.
pub fn many<'a>(
    tx: &Tx,
    cases: &Cases,
    ids: impl IntoIterator<Item = &'a str>,
) -> Result<Vec<Said>> {
    let mut all = Vec::new();
    for id in ids {
        match cases.get(tx, id, None) {
            Ok(work) => all.push(Said::of(&work)),
            Err(error) if store::unavailable(&error) => {}
            Err(error) => return Err(error),
        }
    }
    Ok(all)
}

/// Which of the lists that some companies need this installation can read by itself.
pub struct Reach {
    /// Lists that a person has to look at.
    pub by_hand: Vec<&'static lists::List>,
    /// Why it can read none, when that is so.
    pub off: Option<Error>,
}

impl Reach {
    pub fn of<'a>(app: &App, companies: impl IntoIterator<Item = &'a Said>) -> Self {
        let asked: HashSet<&str> =
            companies.into_iter().flat_map(|said| said.asks.iter().copied()).collect();
        Self::among(app, |list| asked.contains(list.id))
    }

    /// The same for a company that no policy says how to check.
    pub fn everything(app: &App) -> Self {
        Self::among(app, |list| !list.only_people())
    }

    fn among(app: &App, asked: impl Fn(&lists::List) -> bool) -> Self {
        let (mut open, mut by_hand, mut off) = (0, Vec::new(), None);
        for list in lists::LISTS.iter().filter(|list| asked(list)) {
            match lists::closed(app, list) {
                Some(error) => {
                    by_hand.push(list);
                    off = off.or(Some(error));
                }
                None => open += 1,
            }
        }
        if open > 0 { Self { by_hand, off: None } } else { Self { by_hand: Vec::new(), off } }
    }

    pub fn ids(&self) -> Vec<&'static str> {
        self.by_hand.iter().map(|list| list.id).collect()
    }
}

/// Several names as people say them: `a, b y c`.
pub fn joined<T: AsRef<str>>(names: &[T]) -> String {
    match names {
        [] => String::new(),
        [one] => one.as_ref().to_owned(),
        [first @ .., last] => {
            let first: Vec<&str> = first.iter().map(AsRef::as_ref).collect();
            format!("{} y {}", first.join(", "), last.as_ref())
        }
    }
}

/// `7 listas`, `una lista`.
pub fn lists_said(count: usize) -> String {
    if count == 1 { "una lista".into() } else { fmt::count(count as i64, "lista", "listas") }
}

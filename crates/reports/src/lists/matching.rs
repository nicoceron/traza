//! Comparing one company with a list. A match is a candidate for someone to review, and no
//! match only says something about one version of one list.

use chrono::{NaiveDate, TimeDelta};
use serde::{Deserialize, Serialize};
use traza_cases::work::{Execution, Outcome};
use traza_db::{Actor, Tx};
use traza_kit::{At, Digest, Identifier, Result, Str, choice};

use super::{
    model::{Entry, ListStatus, PrivateList, Purpose, corporate_digit, mask},
    store,
    text::normalized,
};

const MAX_CANDIDATES: usize = 20;

/// The company to compare.
#[derive(Debug, Clone)]
pub struct Subject {
    pub id: Identifier,
    pub name: Str<1, 500>,
    /// Nine digits, without the check digit. It is used here and never kept.
    pub nit: Option<String>,
    /// Last digits of the NIT, for when the whole number is not at hand.
    pub masked: Option<String>,
    /// The check digit, when the source publishes it.
    pub check_digit: Option<String>,
}

impl Subject {
    /// A company with its NIT. `published` says whether the source gave the check digit.
    pub fn company(id: Identifier, name: &str, nit: &str, published: bool) -> Self {
        Self {
            id,
            name: Str::clip(name),
            masked: Some(mask(nit)),
            check_digit: corporate_digit(nit).filter(|_| published),
            nit: Some(nit.into()),
        }
    }

    /// A company known only by its name.
    pub fn named(id: Identifier, name: &str) -> Self {
        Self { id, name: Str::clip(name), nit: None, masked: None, check_digit: None }
    }
}

choice! {
    pub enum MatchStatus {
        Exact = "exact_identifier_match" => "Mismo NIT",
        Names = "name_candidates_require_review" => "Nombre igual, por revisar",
        None = "no_match_in_version" => "Sin coincidencias en esta versión",
        Unavailable = "unavailable" => "No se pudo comparar",
    }
}
choice! {
    pub enum Method {
        Nit = "exact_identifier" => "Mismo NIT",
        Name = "normalized_name" => "Mismo nombre",
        Alias = "normalized_alias" => "Otro de sus nombres",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MatchSubject {
    pub subject_id: Identifier,
    pub name: Str<1, 500>,
    pub identifier_masked: Option<String>,
    pub check_digit: Option<String>,
    pub check_digit_status: String,
}

/// The version that was compared and how current it was.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MatchList {
    pub list_id: Identifier,
    pub name: String,
    pub purpose_code: Purpose,
    pub list_revision: i64,
    pub version: i64,
    pub manifest_sha256: Option<Digest>,
    pub active_entries: i64,
    pub expired_entries_excluded: i64,
    pub review_due_on: NaiveDate,
    pub review_overdue: bool,
    pub retain_until: NaiveDate,
}

/// An entry that may be the company. The private note and the whole NIT stay in the list.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Candidate {
    pub entry_id: Identifier,
    pub entry_revision: i64,
    pub entry_sha256: Digest,
    pub method: Method,
    pub matched_value: String,
    pub primary_name: String,
    pub category: String,
    pub identifier_masked: Option<String>,
    /// Same name, but another NIT.
    pub identifier_conflict: bool,
    pub valid_until: Option<NaiveDate>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Match {
    pub schema_version: String,
    pub subject: MatchSubject,
    pub list: MatchList,
    pub status: MatchStatus,
    /// Why the list could not be used.
    pub reason: Option<String>,
    pub candidates: Vec<Candidate>,
    pub truncated: bool,
    pub normalization: String,
    pub not_checked: Vec<String>,
    pub clearance: bool,
    pub auto_merge: bool,
    pub checked_at: At,
    pub valid_until: Option<At>,
}

const NOT_CHECKED: [&str; 5] = [
    "fuzzy_name_variants",
    "other_customer_lists",
    "public_or_licensed_sources",
    "identifiers_other_than_corporate_nit",
    "source_identity_confirmation",
];

impl Match {
    /// How the result reads in a case, and whether it is complete. It is never a clearance.
    pub fn reading(&self) -> (Execution, Outcome, bool) {
        if self.status == MatchStatus::Unavailable {
            return (Execution::Failed, Outcome::Unavailable, false);
        }
        let complete = !self.truncated && !self.list.review_overdue;
        match (self.candidates.is_empty(), complete) {
            (false, true) => (Execution::Succeeded, Outcome::Candidate, true),
            (false, false) => (Execution::Partial, Outcome::Candidate, false),
            (true, true) => (Execution::Succeeded, Outcome::NoMatch, true),
            // A list nobody reviewed in time cannot show that a company is not in it.
            (true, false) => (Execution::Partial, Outcome::Stale, false),
        }
    }

    /// The version a case keeps as the source of this evidence.
    pub fn source_revision(&self) -> String {
        match (&self.reason, &self.list.manifest_sha256) {
            (Some(reason), _) => format!("unavailable:{reason}"),
            (None, Some(manifest)) => format!("v{}:{manifest}", self.list.version),
            (None, None) => format!("v{}", self.list.version),
        }
    }
}

/// Compares a company with lists of the workspace: the ones named, or every one in use.
///
/// Reads only. People need `private_list:screen`; background work runs as Traza.
pub fn check(tx: &Tx, subject: &Subject, lists: Option<&[Identifier]>) -> Result<Vec<Match>> {
    if tx.principal_id()? != Actor::SYSTEM {
        store::scope(tx, "private_list:screen")?;
    }
    let ids: Vec<String> = match lists {
        Some(lists) => lists.iter().map(ToString::to_string).collect(),
        None => tx.values(
            "SELECT r.list_id FROM private_list_revision r WHERE r.tenant_id = ?1
               AND r.status = 'active' AND r.content_version > 0 AND r.revision = (
                 SELECT MAX(x.revision) FROM private_list_revision x
                 WHERE x.tenant_id = r.tenant_id AND x.list_id = r.list_id)
             ORDER BY r.list_id",
            [tx.tenant()?],
        )?,
    };
    ids.iter().map(|id| compare(tx, subject, id)).collect()
}

fn unusable(tx: &Tx, card: &PrivateList, today: NaiveDate) -> Result<Option<&'static str>> {
    Ok(if card.status == ListStatus::Retired {
        Some("PRIVATE_LIST_RETIRED")
    } else if card.expired(today) {
        Some("PRIVATE_LIST_EXPIRED")
    } else if !store::owner_available(tx, card)? {
        Some("PRIVATE_LIST_OWNER_UNAVAILABLE")
    } else if card.content_version == 0 {
        Some("PRIVATE_LIST_EMPTY_VERSION")
    } else {
        None
    })
}

fn compare(tx: &Tx, subject: &Subject, list: &str) -> Result<Match> {
    let card = store::card(tx, list, None)?;
    let today = tx.now().date();
    let reason = unusable(tx, &card, today)?;
    let needle = normalized(&subject.name);
    let (entries, expired) = if reason.is_none() {
        store::candidates(tx, &card, subject.nit.as_deref(), &needle, today)?
    } else {
        (Vec::new(), 0)
    };
    let mut candidates: Vec<_> =
        entries.iter().filter_map(|entry| candidate(entry, subject, &needle)).collect();
    candidates.sort_by(|a, b| {
        (a.method != Method::Nit, &a.entry_id).cmp(&(b.method != Method::Nit, &b.entry_id))
    });
    let truncated = candidates.len() > MAX_CANDIDATES;
    candidates.truncate(MAX_CANDIDATES);
    let status = match candidates.first() {
        _ if reason.is_some() => MatchStatus::Unavailable,
        Some(first) if first.method == Method::Nit => MatchStatus::Exact,
        Some(_) => MatchStatus::Names,
        None => MatchStatus::None,
    };
    let mut not_checked: Vec<String> = NOT_CHECKED.iter().map(ToString::to_string).collect();
    if subject.nit.is_none() {
        not_checked.push("company_identifier".into());
    }
    Ok(Match {
        schema_version: "private-list-match/1".into(),
        subject: MatchSubject {
            subject_id: subject.id.clone(),
            name: subject.name.clone(),
            identifier_masked: subject.masked.clone(),
            check_digit: subject.check_digit.clone(),
            check_digit_status: match subject.check_digit {
                Some(_) => "source_declared_checksum_valid".into(),
                None => "not_declared_by_source".into(),
            },
        },
        valid_until: reason.is_none().then(|| valid_until(&card, &candidates)).flatten(),
        list: MatchList {
            list_id: card.list_id.clone(),
            name: card.metadata.name.to_string(),
            purpose_code: card.metadata.purpose_code,
            list_revision: card.revision,
            version: card.content_version,
            manifest_sha256: card.manifest_sha256.clone(),
            active_entries: card.active_entries,
            expired_entries_excluded: expired,
            review_due_on: card.review_due_on,
            review_overdue: card.overdue(today),
            retain_until: card.metadata.retain_until,
        },
        status,
        reason: reason.map(str::to_owned),
        candidates,
        truncated,
        normalization: "private-list-names/1".into(),
        not_checked,
        clearance: false,
        auto_merge: false,
        checked_at: tx.now(),
    })
}

fn candidate(entry: &Entry, subject: &Subject, needle: &str) -> Option<Candidate> {
    let content = entry.content.as_ref()?;
    let nit = content.identifier.as_ref();
    let masked = nit.map(super::model::EntryNit::masked);
    let same = nit.is_some_and(|nit| Some(&nit.value) == subject.nit.as_ref());
    let alias = || content.aliases.iter().find(|alias| normalized(alias) == needle);
    let (method, value) = if same {
        (Method::Nit, masked.clone()?)
    } else if normalized(&content.primary_name) == needle {
        (Method::Name, content.primary_name.to_string())
    } else {
        (Method::Alias, alias()?.to_string())
    };
    // Without the whole NIT, equal last digits do not contradict it.
    let conflict = nit.is_some() && !same && (subject.nit.is_some() || masked != subject.masked);
    Some(Candidate {
        entry_id: entry.entry_id.clone(),
        entry_revision: entry.revision,
        entry_sha256: entry.sha256.clone(),
        method,
        matched_value: value,
        primary_name: content.primary_name.to_string(),
        category: content.category.to_string(),
        identifier_masked: masked,
        identifier_conflict: conflict,
        valid_until: content.valid_until,
    })
}

/// The evidence lasts until the list or one of the entries found ends.
fn valid_until(card: &PrivateList, found: &[Candidate]) -> Option<At> {
    let ends = found.iter().filter_map(|candidate| candidate.valid_until);
    let last = ends.chain([card.metadata.retain_until]).min()?;
    let next = last + TimeDelta::days(1);
    At::parse(&format!("{next}T00:00:00Z"))
}

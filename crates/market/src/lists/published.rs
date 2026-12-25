//! What programs and cases receive from the lists.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::work::{Evidence, EvidenceKind};
use traza_kit::{At, Error, Result, digest, text::words};
use traza_net::{
    Select,
    lake::{all, eq, ne},
};
use traza_web::App;

use super::{
    Hit, List,
    entry::{Entry, Trust, Who},
    keep::{self, Kept, Part},
    list, ofac,
    screen::{Answer, Link, State},
};
use crate::portal::refused;

const OFAC: &str = "OFAC_SDN";
const UN: &str = "UN_SECURITY_COUNCIL";

/// Candidates one answer may carry.
const CANDIDATES: usize = 50;

/// The published operation compares whole names of organizations with the two lists it always
/// had. Its rule has a version, so it stays as it was: nothing similar is a candidate here.
pub async fn organizations(app: &App, name: &str) -> Result<Value> {
    let needle = words(name).join(" ");
    let letters = needle.chars().any(|c| c.is_ascii_alphabetic());
    let length = |text: &str| (3..=160).contains(&text.chars().count());
    if !length(name.trim()) || !length(&needle) || !letters {
        return Err(refused("SCREENING_NAME_INVALID", "name"));
    }
    let (ofac, un) = tokio::join!(check(app, OFAC, &needle), check(app, UN, &needle));
    let (ofac, un) = (ofac?, un?);
    let candidates = ofac["candidates"].as_array().cloned().unwrap_or_default();
    let status = match ofac["status"].as_str() {
        Some("unavailable") => "unavailable",
        _ if candidates.is_empty() => "no_name_candidate_in_checked_scope",
        _ => "candidates_require_review",
    };
    let short = |candidate: &Value| {
        json!({
            "listing_id": candidate["listing_id"],
            "matched_name": candidate["matched_name"],
            "method": candidate["method"],
            "name": candidate["name"],
            "programs": candidate["programs"],
        })
    };
    let mut answer = json!({
        "version": "ofac-organization-names/1",
        "status": status,
        "candidates": candidates.iter().map(short).collect::<Vec<_>>(),
    });
    for name in [
        "aliases_complete",
        "auto_merge",
        "clearance",
        "errors",
        "evidence",
        "not_checked",
        "primary_organizations_checked",
        "strong_aliases_checked",
        "truncated",
    ] {
        answer[name] = ofac[name].clone();
    }
    answer["checks"] = json!([ofac, un]);
    Ok(answer)
}

async fn check(app: &App, id: &str, needle: &str) -> Result<Value> {
    let list = list(id).ok_or_else(|| Error::internal("unknown list"))?;
    let kept = match keep::current(app, list).await {
        Ok(kept) => kept,
        Err(error) => return Ok(unread(list, &code(list, &error))),
    };
    let select = Select::from(&kept.table.manifest.dataset)
        .filter(all([
            eq("plain", needle),
            eq("who", Who::Company.as_str()),
            ne("trust", Trust::Weak.as_str()),
        ]))
        .asc("record")
        .limit(CANDIDATES as u32 + 1);
    let rows = kept.table.select(&select)?;
    let entries = rows.rows.iter().map(Entry::read).collect::<Result<Vec<_>>>()?;
    let truncated = entries.len() > CANDIDATES;
    let candidates: Vec<Value> =
        entries.iter().take(CANDIDATES).map(|entry| candidate(list, entry)).collect();
    let errors = kept.gaps();
    let Kept { copy, fetched, .. } = &kept;
    let status = match (errors.is_empty(), candidates.is_empty()) {
        (false, _) => "partial",
        (true, false) => "matched",
        (true, true) => "no_name_candidate",
    };
    Ok(json!({
        "source_id": id,
        "status": status,
        "cache_status": if !errors.is_empty() { "partial" } else if *fetched { "fetched" } else { "reused" },
        "checked_at": At::now(),
        "list_version": version(&copy.parts),
        "source_updated_at": copy.published,
        "normalization_version": rule(list),
        "aliases_complete": errors.is_empty(),
        "candidates": candidates,
        "truncated": truncated,
        "errors": errors,
        "evidence": copy.parts.iter().map(|part| proof(list, copy.parts.first(), part)).collect::<Vec<_>>(),
        "primary_organizations_checked": copy.companies,
        "strong_aliases_checked": copy.other_names,
        "not_checked": not_checked(list),
        "clearance": false,
        "auto_merge": false,
    }))
}

/// The code of a failure. Until somebody confirms that the United Nations allow it, its list is
/// a task for a person and never a source that fell.
fn code(list: &List, error: &Error) -> String {
    if list.id == UN && error.is("SOURCE_NOT_ALLOWED") {
        return "UN_MANUAL_REVIEW_REQUIRED".into();
    }
    error.code().to_owned()
}

fn unread(list: &List, code: &str) -> Value {
    json!({
        "source_id": list.id,
        "status": "unavailable",
        "cache_status": "unavailable",
        "checked_at": At::now(),
        "list_version": null,
        "source_updated_at": null,
        "normalization_version": rule(list),
        "aliases_complete": false,
        "candidates": [],
        "truncated": false,
        "errors": [code],
        "evidence": [],
        "primary_organizations_checked": 0,
        "strong_aliases_checked": 0,
        "not_checked": ["all_screening_sources"],
        "clearance": false,
        "auto_merge": false,
    })
}

fn rule(list: &List) -> &'static str {
    if list.id == UN {
        "unsc-organization-names/3:primary-strong/1"
    } else {
        "ofac-organization-names/1"
    }
}

fn candidate(list: &List, entry: &Entry) -> Value {
    let un = list.id == UN;
    let said = |text: &Option<String>| if un { text.clone() } else { None };
    json!({
        "listing_id": entry.record,
        "name": entry.main_name,
        "matched_name": entry.name,
        "method": if entry.trust == Trust::Main { "normalized_primary_name" } else { "normalized_strong_alias" },
        "programs": entry.reason.as_deref().unwrap_or_default(),
        "source_key": said(&entry.reference),
        "listed_on": said(&entry.since),
        "version_num": said(&entry.version),
        "alias_quality": said(&entry.alias_kind),
        "alias_type": null,
    })
}

/// Digest of every file a list was read from.
fn version(parts: &[Part]) -> String {
    let files: Vec<[&str; 2]> =
        parts.iter().map(|part| [part.url.as_str(), part.sha256.as_str()]).collect();
    format!("sha256:{}", digest(&files))
}

fn proof(list: &List, main: Option<&Part>, part: &Part) -> Value {
    // The other names only mean something beside the main ones they were read with.
    let rule = match main {
        Some(main) if part.url == ofac::OTHER_NAMES => {
            format!("{}:{}", rule(list), main.kept_sha256)
        }
        _ => rule(list).to_owned(),
    };
    json!({
        "source_url": part.url,
        "query": [],
        "retrieved_at": part.read_at,
        "source_body_sha256": part.sha256,
        "source_bytes": part.bytes,
        "projection_sha256": part.kept_sha256,
        "normalization_version": rule,
        "retention": "organization_projection_only",
    })
}

const fn not_checked(list: &List) -> &'static [&'static str] {
    // Only the two published lists reach this point.
    if matches!(list.source, super::Source::Un) {
        &[
            "fuzzy_name_variants",
            "source_identity_confirmation",
            "canonical_entity_merge",
            "ownership_50_percent_rule",
            "other_UN_committee_lists_not_in_consolidated_snapshot",
            "OFAC_EU_UK_lists",
            "PEP",
            "judicial",
            "adverse_media",
        ]
    } else {
        &[
            "fuzzy_name_variants",
            "weak_aliases",
            "identifier_identity_confirmation",
            "ownership_50_percent_rule",
            "non_sdn_lists",
            "UN_EU_UK_lists",
            "PEP",
            "judicial",
            "adverse_media",
        ]
    }
}

impl Answer {
    /// The answer as evidence of a case about `subject`. `None` when the list does not apply.
    ///
    /// Its revision changes only when the list says something else about this subject, so a
    /// new edition of a list with the same records keeps the review somebody already did.
    pub fn evidence(&self, subject: &str, name: &str) -> Result<Option<Evidence>> {
        let status = match self.state {
            State::Other => return Ok(None),
            State::Unread => "unavailable",
            _ if !self.gaps.is_empty() => "partial",
            State::Found => "matched",
            State::Clear => "no_name_candidate",
            State::Partial => "partial",
        };
        let candidates: Vec<Record> = self.hits.iter().map(Record::from).collect();
        let revision = match self.state {
            State::Unread => "unavailable".to_owned(),
            _ => format!("sha256:{}", digest(&(self.list.id, status, &candidates))),
        };
        let mut errors = self.gaps.clone();
        errors.extend(self.trouble.as_ref().map(|trouble| trouble.code.clone()));
        let payload = json!({
            "subject_id": subject,
            "subject_name": name,
            "check": {
                "source_id": self.list.id,
                "status": status,
                "cache_status": match status {
                    "unavailable" | "partial" => status,
                    _ if self.fetched => "fetched",
                    _ => "reused",
                },
                "checked_at": At::now(),
                "normalization_version": format!("company-lists/1:{}", self.means),
                "compared": self.compared,
                "records": self.records,
                "list_version": (!self.parts.is_empty()).then(|| version(&self.parts)),
                "source_updated_at": self.published,
                "candidates": candidates,
                "similar": self.similar.iter().map(Record::from).collect::<Vec<_>>(),
                "truncated": self.cut,
                "errors": errors,
                "evidence": self.parts.iter().map(part).collect::<Vec<_>>(),
                "sample": self.sample,
                "clearance": false,
                "auto_merge": false,
            },
        });
        let complete = matches!(status, "matched" | "no_name_candidate") && !self.cut;
        // What counts is when the list was read, not when somebody looked at the copy.
        let read = self.read_at.unwrap_or_else(At::now);
        let identity = format!("{subject}:{}", self.list.id);
        Evidence::new(EvidenceKind::Screening, &identity, &revision, &payload, complete, read)
            .map(Some)
    }
}

/// A record of a list as a case keeps it, with what speaks for and against it. Cases saved
/// before the lists explained themselves only have the first four fields.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Record {
    pub listing_id: String,
    /// Name the list puts first.
    pub name: String,
    /// The one of its names that was compared.
    pub matched_name: String,
    #[serde(default)]
    pub method: String,
    #[serde(default, rename = "programs")]
    pub reason: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub why: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub against: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub number: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub country: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub authority: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub state: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub listed_on: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub until: Option<NaiveDate>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub amount_cop: Option<Decimal>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reference: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
}

impl From<&Hit> for Record {
    fn from(hit: &Hit) -> Self {
        let entry = hit.entry.clone();
        Self {
            listing_id: entry.record,
            name: entry.main_name,
            matched_name: entry.name,
            method: hit.link.as_str().to_owned(),
            reason: entry.reason,
            why: hit.why.clone(),
            against: hit.against.clone(),
            number: entry.number,
            country: entry.country,
            authority: entry.authority,
            state: entry.status,
            listed_on: entry.since,
            until: entry.until,
            amount_cop: entry.amount,
            reference: entry.reference,
            url: entry.url,
        }
    }
}

impl Record {
    /// What it has in common with the subject. `None` in the oldest cases.
    pub fn link(&self) -> Option<Link> {
        Link::parse(&self.method)
    }
}

fn part(part: &Part) -> Value {
    json!({
        "source_url": part.url,
        "retrieved_at": part.read_at,
        "source_body_sha256": part.sha256,
        "source_bytes": part.bytes,
        "projection_sha256": part.kept_sha256,
    })
}

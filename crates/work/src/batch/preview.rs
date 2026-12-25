//! What a batch would do, row by row, before anybody starts it.

use std::collections::{HashMap, HashSet};

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::{
    Cases,
    work::{EvidenceKind, Kind, Revision},
};
use traza_db::Tx;
use traza_kit::{Check, Digest, List, Result, Rule, Str, digest, rule};

use super::file::{self, File, case_id};
use crate::{
    portfolio::Short,
    refresh::{Asked, policy_of},
    store::{self, READ},
};

/// Times that a source may be asked for one row, counting its new attempts.
const TRIES: usize = 3;

const COST: &str = "no_paid_provider_authorized";
const USAGE: &str = "Completed accepted refreshes count once; shared reuse, failed and cancelled items count zero. No automatic paid source use.";

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Row {
    pub row_id: Str<1, 80>,
    pub case_id: Short,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Input {
    pub title: Short,
    pub policy_version: Str<1, 256>,
    pub rows: List<Row, 100>,
    /// The file that the rows came from. They have to be exactly its rows.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub import_file: Option<File>,
}

impl Check for Input {
    fn check(&self) -> Result<(), Rule> {
        rule!(!self.rows.is_empty(), "BATCH_ROWS_REQUIRED", "rows");
        rule!(self.rows.iter().all(|row| case_id(&row.row_id)), "BATCH_ROW_ID_INVALID", "rows");
        let mut seen = HashSet::new();
        rule!(
            self.rows.iter().all(|row| seen.insert(row.row_id.as_str())),
            "BATCH_ROW_REPEATED",
            "rows"
        );
        let Some(file) = &self.import_file else { return Ok(()) };
        file.check()?;
        let read = file::preview(file).map_err(|_| Rule::new("BATCH_IMPORT_INVALID_ROWS"))?;
        rule!(read.blockers.is_empty(), "BATCH_IMPORT_INVALID_ROWS", "import_file");
        let same =
            read.rows.len() == self.rows.len()
                && read.rows.iter().zip(self.rows.iter()).all(|(read, sent)| {
                    *sent.row_id == *read.row_id && *sent.case_id == *read.case_id
                });
        rule!(same, "BATCH_IMPORT_ROWS_MISMATCH", "rows");
        Ok(())
    }
}

/// A batch that somebody saw before starting it.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Confirm {
    pub input: Input,
    pub preview_sha256: Digest,
}

impl Check for Confirm {
    fn check(&self) -> Result<(), Rule> {
        self.input.check()
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PreviewRow {
    pub row_id: String,
    pub case_id: String,
    #[serde(default)]
    pub source_identities: Vec<String>,
    #[serde(default)]
    pub case_revision: Option<i64>,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub duplicate_of: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Preview {
    pub input: Input,
    pub rows: Vec<PreviewRow>,
    pub preview_sha256: String,
    pub executable_items: usize,
    pub maximum_source_calls: usize,
    pub provider_cost: &'static str,
    pub usage_policy: &'static str,
}

/// The directory records that say which company a case is about.
pub fn identities(work: &Revision) -> Vec<String> {
    let directory = work.evidence.iter().filter(|item| item.kind == EvidenceKind::Directory);
    directory.map(|item| item.source_identity.to_string()).collect()
}

/// How many public lists a row would ask, or why it cannot run.
pub(super) fn suitable(work: &Revision, policy: &str) -> Result<usize, String> {
    if work.kind != Kind::Relationship {
        return Err("RELATIONSHIP_CASE_REQUIRED".into());
    }
    if policy_of(work) != policy {
        return Err("POLICY_VERSION_MISMATCH".into());
    }
    if identities(work).is_empty() {
        return Err("SELECTED_SOURCE_IDENTITY_REQUIRED".into());
    }
    Asked::of(work).map(|asked| asked.official.len()).map_err(|error| error.code().to_owned())
}

pub fn preview(tx: &Tx, cases: &Cases, input: &Input) -> Result<Preview> {
    store::scope(tx, READ)?;
    let mut first: HashMap<&str, &str> = HashMap::new();
    let mut rows = Vec::with_capacity(input.rows.len());
    let (mut executable, mut calls) = (0, 0);
    for row in input.rows.iter() {
        let mut seen = PreviewRow {
            row_id: row.row_id.to_string(),
            case_id: row.case_id.to_string(),
            source_identities: Vec::new(),
            case_revision: None,
            error: None,
            duplicate_of: first.get(row.case_id.as_str()).map(|id| (*id).to_owned()),
        };
        first.entry(&row.case_id).or_insert(&row.row_id);
        let found = match cases.get(tx, &row.case_id, None) {
            Ok(work) => suitable(&work, &input.policy_version).map(|lists| (work, lists)),
            Err(error) if store::unavailable(&error) => Err("CASE_UNAVAILABLE".into()),
            Err(error) => return Err(error),
        };
        match found {
            Ok((work, lists)) => {
                seen.case_revision = Some(work.revision);
                seen.source_identities = identities(&work);
                if seen.duplicate_of.is_none() {
                    executable += 1;
                    calls += lists * TRIES;
                }
            }
            Err(code) => seen.error = Some(code),
        }
        rows.push(seen);
    }
    Ok(Preview {
        preview_sha256: digest(&json!({"input": input, "rows": rows})),
        input: input.clone(),
        rows,
        executable_items: executable,
        maximum_source_calls: calls,
        provider_cost: COST,
        usage_policy: USAGE,
    })
}

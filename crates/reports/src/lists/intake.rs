//! From the text of a file to exactly what importing it would write. Nothing is saved here,
//! and the file is never kept.

use std::collections::{HashMap, HashSet};

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_kit::{Check, Digest, Error, Identifier, List, Result, Rule, digest, rule};

use super::{
    columns::{parse, propose},
    model::{
        Category, Entry, EntryContent, EntryNit, EntryStatus, Field, MAX_COLUMNS, MAX_ENTRIES,
        MAX_FILE, Mode, PrivateList, Reason, SkippedRow,
    },
    reading::{self, Cells},
    store::int,
    text::normalized,
};
use crate::tabular::strict::Delimiter;

/// Rows with something to say that a preview shows.
const MAX_PROBLEMS: usize = 200;
const MAX_SHOWN: usize = 250;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ImportOptions {
    pub expected_version: i64,
    pub csv_text: String,
    #[serde(default = "comma")]
    pub delimiter: Delimiter,
    #[serde(default = "yes")]
    pub has_header: bool,
    #[serde(default)]
    pub mapping: Option<List<Field, MAX_COLUMNS>>,
    #[serde(default = "append")]
    pub mode: Mode,
    #[serde(default)]
    pub default_category: Option<Category>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ImportCommit {
    pub expected_version: i64,
    pub csv_text: String,
    #[serde(default = "comma")]
    pub delimiter: Delimiter,
    #[serde(default = "yes")]
    pub has_header: bool,
    pub mapping: List<Field, MAX_COLUMNS>,
    #[serde(default = "append")]
    pub mode: Mode,
    #[serde(default)]
    pub default_category: Option<Category>,
    #[serde(default)]
    pub skip_invalid_rows: bool,
    pub preview_sha256: Digest,
    pub reason: Reason,
}

fn comma() -> Delimiter {
    Delimiter::Comma
}
fn yes() -> bool {
    true
}
fn append() -> Mode {
    Mode::Append
}

impl Check for ImportOptions {
    fn check(&self) -> Result<(), Rule> {
        let size = (1..=MAX_FILE).contains(&self.csv_text.chars().count());
        rule!(size, "PRIVATE_LIST_IMPORT_TOO_LARGE", "csv_text");
        rule!(self.expected_version >= 0, "REQUEST_VALIDATION_FAILED", "expected_version");
        let mapped = self.mapping.as_ref().is_none_or(|mapping| !mapping.is_empty());
        rule!(mapped, "PRIVATE_LIST_MAPPING_INVALID", "mapping");
        Ok(())
    }
}

impl Check for ImportCommit {
    fn check(&self) -> Result<(), Rule> {
        self.options().check()
    }
}

impl ImportCommit {
    pub fn options(&self) -> ImportOptions {
        ImportOptions {
            expected_version: self.expected_version,
            csv_text: self.csv_text.clone(),
            delimiter: self.delimiter,
            has_header: self.has_header,
            mapping: Some(self.mapping.clone()),
            mode: self.mode,
            default_category: self.default_category.clone(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum RowAction {
    New,
    Update,
    Unchanged,
    Error,
}

#[derive(Clone, Serialize)]
pub struct ImportColumn {
    pub index: usize,
    pub header: String,
    pub proposed: Field,
    pub samples: Vec<String>,
}

#[derive(Clone, Serialize)]
pub struct ImportRow {
    pub row: usize,
    pub action: RowAction,
    pub entry_id: Option<Identifier>,
    pub key_kind: Option<&'static str>,
    pub identifier: Option<String>,
    pub primary_name: Option<String>,
    pub errors: Vec<String>,
    pub notes: Vec<String>,
}

#[derive(Clone, Serialize)]
pub struct ImportRemoval {
    pub entry_id: Identifier,
    pub identifier: Option<String>,
    pub primary_name: String,
}

#[derive(Clone, Default, Serialize)]
pub struct ImportCounts {
    pub new: usize,
    pub update: usize,
    pub unchanged: usize,
    pub error: usize,
    pub remove: usize,
    pub notes: usize,
}

#[derive(Clone, Serialize)]
pub struct ImportPreview {
    pub list_id: Identifier,
    pub base_version: i64,
    pub file_sha256: Digest,
    pub file_bytes: usize,
    pub rows_total: usize,
    pub delimiter: Delimiter,
    pub has_header: bool,
    pub columns: Vec<ImportColumn>,
    pub mapping: Vec<Field>,
    pub mapping_proposed: bool,
    pub mode: Mode,
    pub default_category: Option<Category>,
    pub counts: ImportCounts,
    pub rows: Vec<ImportRow>,
    pub rows_truncated: bool,
    pub removals: Vec<ImportRemoval>,
    pub removals_truncated: bool,
    pub resulting_active_entries: usize,
    pub blockers: Vec<&'static str>,
    pub preview_sha256: Digest,
}

/// One row of the file and what would happen with it.
pub struct Planned {
    pub row: usize,
    pub action: RowAction,
    /// The entry it changes, or the removed one it brings back.
    pub target: Option<Entry>,
    pub content: Option<EntryContent>,
    pub errors: Vec<String>,
    pub notes: Vec<String>,
    /// Name and NIT as the file has them. Only for the page of the person who sent it.
    pub written: (String, String),
    /// Other rows about the same company.
    pub twins: Vec<usize>,
}

pub struct Plan {
    pub preview: ImportPreview,
    pub rows: Vec<Planned>,
    pub removals: Vec<Entry>,
}

impl Plan {
    /// Whether nothing stands in the way but rows that can be left out.
    pub fn possible(&self) -> bool {
        self.preview.blockers.iter().all(|code| *code == "ERROR_ROWS_PRESENT")
    }

    pub fn skipped(&self) -> Vec<SkippedRow> {
        self.rows
            .iter()
            .filter(|row| row.action == RowAction::Error)
            .map(|row| SkippedRow { row: int(row.row), codes: row.errors.clone() })
            .collect()
    }
}

/// What the plan needs to know about the list.
pub struct Known {
    /// Entries in force now, by key.
    pub active: HashMap<String, Entry>,
    /// Entries that were in the list before, by key.
    pub past: HashMap<String, Entry>,
    /// Keys of people who asked to be erased.
    pub erased: HashSet<String>,
}

/// What each column seems to hold, by its name.
pub fn suggested(options: &ImportOptions) -> Result<Vec<Field>> {
    Ok(propose(&parse(options)?.0))
}

/// Exactly what importing with these options would write. The same input gives the same plan,
/// and its digest ties the confirmation to what the person saw.
pub fn plan(
    head: &PrivateList,
    options: &ImportOptions,
    known: &Known,
    today: NaiveDate,
) -> Result<Plan> {
    let (headers, records) = parse(options)?;
    let proposed = propose(&headers);
    let mapping = options.mapping.as_ref().map_or_else(|| proposed.clone(), |m| m.to_vec());
    let repeated = |field: &Field| mapping.iter().filter(|other| *other == field).count() > 1;
    let free = |field: &Field| matches!(field, Field::Alias | Field::Ignore);
    if mapping.len() != headers.len() || mapping.iter().any(|f| !free(f) && repeated(f)) {
        return Err(Error::validation(Some("mapping".into()), "PRIVATE_LIST_MAPPING_INVALID"));
    }
    let mut rows: Vec<Planned> = records
        .iter()
        .map(|(row, cells)| {
            planned(*row, cells, &mapping, today, options.default_category.as_ref())
        })
        .collect();
    settle_repeated(&mut rows);
    decide(&mut rows, known);

    let kept: HashSet<String> =
        rows.iter().filter_map(|row| row.content.as_ref()).map(EntryContent::key_sha256).collect();
    let mut removals: Vec<Entry> = match options.mode {
        Mode::Append => Vec::new(),
        Mode::Replace => known
            .active
            .iter()
            .filter(|(key, _)| !kept.contains(*key))
            .map(|(_, e)| e.clone())
            .collect(),
    };
    removals.sort_by(|a, b| a.entry_id.cmp(&b.entry_id));

    let many = |action: RowAction| rows.iter().filter(|row| row.action == action).count();
    let counts = ImportCounts {
        new: many(RowAction::New),
        update: many(RowAction::Update),
        unchanged: many(RowAction::Unchanged),
        error: many(RowAction::Error),
        remove: removals.len(),
        notes: rows.iter().filter(|row| !row.notes.is_empty()).count(),
    };
    let resulting = known.active.len() - removals.len() + counts.new;
    let blockers = [
        ("MAPPING_CONFIRMATION_REQUIRED", options.mapping.is_none()),
        ("PRIMARY_NAME_UNMAPPED", !mapping.contains(&Field::PrimaryName)),
        ("ERROR_ROWS_PRESENT", counts.error > 0),
        ("REPLACE_REQUIRES_VALID_FILE", options.mode == Mode::Replace && counts.error > 0),
        ("ENTRY_LIMIT", resulting > MAX_ENTRIES),
        ("NO_CHANGES", counts.new + counts.update + counts.remove == 0),
    ];
    let file_sha256 = sealed(digest(&("private-list-file/1", &options.csv_text)))?;
    let preview_sha256 =
        sealed(fingerprint(head, options, &file_sha256, &mapping, &rows, &removals))?;
    let shown = shown(&rows);
    let preview = ImportPreview {
        list_id: head.list_id.clone(),
        base_version: head.content_version,
        file_sha256,
        file_bytes: options.csv_text.len(),
        rows_total: records.len(),
        delimiter: options.delimiter,
        has_header: options.has_header,
        columns: columns(&headers, &proposed, &records),
        mapping,
        mapping_proposed: options.mapping.is_none(),
        mode: options.mode,
        default_category: options.default_category.clone(),
        counts,
        rows_truncated: shown.len() < rows.len(),
        rows: shown,
        removals: removals.iter().take(MAX_PROBLEMS).filter_map(removal).collect(),
        removals_truncated: removals.len() > MAX_PROBLEMS,
        resulting_active_entries: resulting,
        blockers: blockers.into_iter().filter(|(_, on)| *on).map(|(code, _)| code).collect(),
        preview_sha256,
    };
    Ok(Plan { preview, rows, removals })
}

fn sealed(value: String) -> Result<Digest> {
    Digest::new(value).map_err(Error::internal)
}

fn planned(
    row: usize,
    cells: &[String],
    mapping: &[Field],
    today: NaiveDate,
    category: Option<&Category>,
) -> Planned {
    let written = |field: Field| {
        let at = mapping.iter().position(|mapped| *mapped == field);
        at.and_then(|at| cells.get(at)).map(|cell| cell.trim().to_owned()).unwrap_or_default()
    };
    let read = if cells.len() == mapping.len() {
        let mut fields = Cells::new();
        for (field, cell) in mapping.iter().zip(cells).filter(|(f, _)| **f != Field::Ignore) {
            fields.entry(*field).or_default().push(cell.clone());
        }
        reading::read(fields, today, category)
    } else {
        reading::Reading { errors: vec!["ROW_COLUMN_COUNT".into()], ..Default::default() }
    };
    Planned {
        row,
        action: RowAction::Error,
        target: None,
        content: read.content,
        errors: read.errors,
        notes: read.notes,
        written: (written(Field::PrimaryName), written(Field::Identifier)),
        twins: Vec::new(),
    }
}

/// Rows about the same company. When they say the same, the first one counts. When they do
/// not, none does: choosing one of them would be guessing.
fn settle_repeated(rows: &mut [Planned]) {
    let mut groups: HashMap<String, Vec<usize>> = HashMap::new();
    for (at, row) in rows.iter().enumerate() {
        if let Some(content) = &row.content {
            groups.entry(content.key_sha256()).or_default().push(at);
        }
    }
    for group in groups.into_values().filter(|group| group.len() > 1) {
        let same = group.windows(2).all(|pair| {
            matches!((&rows[pair[0]].content, &rows[pair[1]].content), (Some(a), Some(b)) if says_the_same(a, b))
        });
        let numbers: Vec<_> = group.iter().map(|at| rows[*at].row).collect();
        for (position, at) in group.iter().enumerate() {
            let row = &mut rows[*at];
            row.twins = numbers.iter().copied().filter(|number| *number != row.row).collect();
            if !same {
                row.content = None;
                row.errors.push("ROW_DUPLICATE_KEY".into());
                row.errors.sort_unstable();
            } else if position > 0 {
                row.notes.push("ROW_REPEATED".into());
                row.notes.sort_unstable();
            }
        }
    }
}

fn says_the_same(a: &EntryContent, b: &EntryContent) -> bool {
    let names = |content: &EntryContent| {
        let mut keys = content.match_keys();
        keys.sort_unstable();
        keys
    };
    names(a) == names(b)
        && a.valid_until == b.valid_until
        && normalized(&a.category) == normalized(&b.category)
        && normalized(&a.private_note) == normalized(&b.private_note)
        && normalized(&a.source_reference) == normalized(&b.source_reference)
}

fn decide(rows: &mut [Planned], known: &Known) {
    for row in rows {
        let Some(content) = &row.content else { continue };
        let key = content.key_sha256();
        let current = known.active.get(&key);
        if current.is_none() && known.erased.contains(&key) {
            row.content = None;
            row.errors.push("ROW_ERASED".into());
            continue;
        }
        row.target = current.or_else(|| known.past.get(&key)).cloned();
        row.action = match &row.target {
            _ if row.notes.iter().any(|note| note == "ROW_REPEATED") => RowAction::Unchanged,
            Some(entry) if entry.status == EntryStatus::Active => {
                let same = entry.content.as_ref() == Some(content);
                if same { RowAction::Unchanged } else { RowAction::Update }
            }
            _ => RowAction::New,
        };
    }
}

fn fingerprint(
    head: &PrivateList,
    options: &ImportOptions,
    file: &Digest,
    mapping: &[Field],
    rows: &[Planned],
    removals: &[Entry],
) -> String {
    let plan: Vec<_> = rows
        .iter()
        .map(|row| {
            let target = row.target.as_ref().map(|entry| &entry.entry_id);
            json!([row.row, row.action, target, row.content, row.errors])
        })
        .collect();
    digest(&json!({
        "list_id": head.list_id,
        "base_version": head.content_version,
        "manifest_sha256": head.manifest_sha256,
        "file_sha256": file,
        "delimiter": options.delimiter,
        "has_header": options.has_header,
        "mapping": mapping,
        "mapping_proposed": options.mapping.is_none(),
        "mode": options.mode,
        "default_category": options.default_category,
        "plan": plan,
        "removals": removals.iter().map(|entry| &entry.entry_id).collect::<Vec<_>>(),
    }))
}

/// Rows with something to say first, then others until the preview is full.
fn shown(rows: &[Planned]) -> Vec<ImportRow> {
    let speaks = |row: &&Planned| !row.errors.is_empty() || !row.notes.is_empty();
    let mut picked: Vec<&Planned> = rows.iter().filter(speaks).take(MAX_PROBLEMS).collect();
    let chosen: HashSet<usize> = picked.iter().map(|row| row.row).collect();
    let rest = MAX_SHOWN - picked.len();
    picked.extend(rows.iter().filter(|row| !chosen.contains(&row.row)).take(rest));
    picked.sort_by_key(|row| row.row);
    picked
        .into_iter()
        .map(|row| ImportRow {
            row: row.row,
            action: row.action,
            entry_id: row.target.as_ref().map(|entry| entry.entry_id.clone()),
            key_kind: row.content.as_ref().map(|content| content.key().0),
            identifier: row.content.as_ref().and_then(full_nit),
            primary_name: row.content.as_ref().map(|content| content.primary_name.to_string()),
            errors: row.errors.clone(),
            notes: row.notes.clone(),
        })
        .collect()
}

fn full_nit(content: &EntryContent) -> Option<String> {
    content.identifier.as_ref().map(EntryNit::full)
}

fn removal(entry: &Entry) -> Option<ImportRemoval> {
    let content = entry.content.as_ref()?;
    Some(ImportRemoval {
        entry_id: entry.entry_id.clone(),
        identifier: full_nit(content),
        primary_name: content.primary_name.to_string(),
    })
}

fn columns(
    headers: &[String],
    proposed: &[Field],
    records: &[(usize, Vec<String>)],
) -> Vec<ImportColumn> {
    let samples = |at: usize| {
        let cells = records.iter().filter_map(|(_, cells)| cells.get(at));
        let written = cells.filter(|cell| !cell.is_empty()).take(3);
        written.map(|cell| cell.chars().take(80).collect()).collect()
    };
    headers
        .iter()
        .enumerate()
        .map(|(index, header)| ImportColumn {
            index,
            header: header.clone(),
            proposed: proposed[index],
            samples: samples(index),
        })
        .collect()
}

//! What a private list is made of: its card, its versions and its entries. The three are only
//! added to, each record sealed and tied to the one before it.

use chrono::{NaiveDate, TimeDelta};
use serde::{Deserialize, Serialize};
use traza_kit::{At, Check, Digest, Identifier, List, Rule, choice, digest, nit, rule, unchecked};

use super::text::{Line, Lines, normalized};

pub const MAX_ENTRIES: usize = 5_000;
pub const MAX_ALIASES: usize = 10;
pub const MAX_FILE: usize = 512 * 1024;
pub const MAX_ROWS: usize = 5_000;
pub const MAX_COLUMNS: usize = 20;
pub const MAX_CELL: usize = 1_000;

pub type ListName = Line<3, 120>;
pub type Basis = Lines<10, 1000>;
pub type Reason = Lines<3, 1000>;
pub type Name = Line<2, 300>;
pub type Category = Line<1, 80>;
pub type Reference = Line<0, 200>;
pub type PrivateNote = Lines<0, 1000>;

choice! {
    /// What a list may be used for. It never changes.
    pub enum Purpose {
        Counterparties = "counterparty_review" => "Revisión de contrapartes",
        Suppliers = "supplier_exclusion" => "Exclusión de proveedores",
        Customers = "customer_exclusion" => "Exclusión de clientes",
        Conflicts = "conflict_of_interest" => "Conflictos de interés declarados",
    }
}
choice! {
    pub enum ListStatus { Active = "active" => "En uso", Retired = "retired" => "Retirada" }
}
choice! {
    pub enum Change {
        Created = "created" => "Lista creada",
        Updated = "updated" => "Datos actualizados",
        Reviewed = "reviewed" => "Contenido revisado",
        Retired = "retired" => "Lista retirada",
        Content = "content" => "Entradas cambiadas",
    }
}
choice! {
    pub enum EntryStatus { Active = "active" => "Vigente", Removed = "removed" => "Retirada" }
}
choice! {
    pub enum Source { Import = "import" => "Archivo", Edit = "edit" => "A mano" }
}

/// Why the list exists, who answers for it and until when it may be kept.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Metadata {
    pub name: ListName,
    pub purpose_code: Purpose,
    pub legal_basis: Basis,
    pub owner_id: Identifier,
    pub review_cadence_days: i64,
    pub retain_until: NaiveDate,
}

impl Check for Metadata {
    fn check(&self) -> Result<(), Rule> {
        let cadence = (7..=730).contains(&self.review_cadence_days);
        rule!(cadence, "PRIVATE_LIST_CADENCE_INVALID", "review_cadence_days");
        Ok(())
    }
}

/// One revision of the card of a list.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PrivateList {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub list_id: Identifier,
    pub revision: i64,
    pub status: ListStatus,
    pub metadata: Metadata,
    pub content_version: i64,
    pub manifest_sha256: Option<Digest>,
    pub active_entries: i64,
    pub reviewed_at: At,
    pub review_due_on: NaiveDate,
    pub change: Change,
    pub reason: Reason,
    pub updated_by: Identifier,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl PrivateList {
    pub fn expired(&self, today: NaiveDate) -> bool {
        self.metadata.retain_until < today
    }
    pub fn overdue(&self, today: NaiveDate) -> bool {
        today > self.review_due_on
    }
    /// Whether the dates and hashes that depend on each other agree.
    pub fn consistent(&self) -> bool {
        self.review_due_on == review_due(self.reviewed_at, self.metadata.review_cadence_days)
            && (self.content_version == 0) == self.manifest_sha256.is_none()
    }
}

pub fn review_due(reviewed: At, cadence: i64) -> NaiveDate {
    reviewed.date() + TimeDelta::days(cadence)
}

choice! {
    /// Whether the person wrote the check digit or it was calculated.
    pub enum DigitOrigin {
        Declared = "declared_valid" => "Escrito y correcto",
        Calculated = "calculated_not_declared" => "Calculado",
    }
}

/// NIT of a company.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EntryNit {
    pub scheme: String,
    pub value: String,
    pub check_digit: String,
    pub check_digit_status: DigitOrigin,
}

impl EntryNit {
    /// `None` when it is not the NIT of a company: nine digits that start with 8 or 9.
    pub fn new(base: &str, origin: DigitOrigin) -> Option<Self> {
        Some(Self {
            scheme: "co_nit".into(),
            value: base.into(),
            check_digit: corporate_digit(base)?,
            check_digit_status: origin,
        })
    }
    pub fn masked(&self) -> String {
        mask(&self.value)
    }
    pub fn full(&self) -> String {
        format!("{}-{}", self.value, self.check_digit)
    }
}

/// Check digit of a company NIT.
pub fn corporate_digit(base: &str) -> Option<String> {
    let corporate = base.len() == 9 && base.starts_with(['8', '9']);
    if corporate { nit::check_digit(base).map(|digit| digit.to_string()) } else { None }
}

/// The only part of a NIT that leaves the list.
pub fn mask(base: &str) -> String {
    format!("******{}", base.get(base.len().saturating_sub(3)..).unwrap_or_default())
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EntryContent {
    pub identifier: Option<EntryNit>,
    pub primary_name: Name,
    pub aliases: List<Name, MAX_ALIASES>,
    pub category: Category,
    pub private_note: PrivateNote,
    pub source_reference: Reference,
    pub valid_until: Option<NaiveDate>,
}

impl EntryContent {
    /// Every name says something and none repeats another.
    pub fn named(&self) -> bool {
        let primary = normalized(&self.primary_name);
        let aliases: Vec<_> = self.aliases.iter().map(|alias| normalized(alias)).collect();
        let mut names: Vec<_> = aliases.iter().chain([&primary]).collect();
        names.sort_unstable();
        names.dedup();
        primary.chars().count() >= 2
            && primary.chars().any(char::is_alphabetic)
            && aliases.iter().all(|alias| alias.chars().count() >= 2)
            && !self.aliases.iter().any(|alias| alias.contains('|'))
            && names.len() == aliases.len() + 1
    }

    /// What makes two entries the same one: the NIT when there is one, otherwise the name.
    pub fn key(&self) -> (&'static str, String) {
        match &self.identifier {
            Some(nit) => ("co_nit", nit.value.clone()),
            None => ("name", normalized(&self.primary_name)),
        }
    }

    pub fn key_sha256(&self) -> String {
        let (kind, value) = self.key();
        digest(&["private-list-entry-key/1", kind, &value])
    }

    /// Everything a comparison may find this entry by.
    pub fn match_keys(&self) -> Vec<(&'static str, String)> {
        let nit = self.identifier.iter().map(|nit| ("co_nit", nit.value.clone()));
        let names = [&self.primary_name].into_iter().chain(&self.aliases);
        let mut keys: Vec<_> = nit.chain(names.map(|name| ("name", normalized(name)))).collect();
        let mut seen = std::collections::HashSet::new();
        keys.retain(|key| seen.insert(key.clone()));
        keys
    }
}

/// One revision of an entry. A removed one keeps no content.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub list_id: Identifier,
    pub entry_id: Identifier,
    pub revision: i64,
    pub list_version: i64,
    pub status: EntryStatus,
    pub key_sha256: Digest,
    pub content: Option<EntryContent>,
    pub removal_reason: Option<Reason>,
    pub added_by: Identifier,
    pub updated_by: Identifier,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl Entry {
    pub fn consistent(&self) -> bool {
        let active = self.status == EntryStatus::Active;
        active == self.content.is_some()
            && active == self.removal_reason.is_none()
            && self.content.as_ref().is_none_or(|c| c.key_sha256() == *self.key_sha256)
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SkippedRow {
    pub row: i64,
    pub codes: Vec<String>,
}

choice! {
    /// What a column of the file holds.
    pub enum Field {
        Identifier = "identifier" => "NIT",
        PrimaryName = "primary_name" => "Nombre o razón social",
        Alias = "alias" => "Otros nombres",
        Category = "category" => "Categoría",
        PrivateNote = "private_note" => "Nota privada",
        SourceReference = "source_reference" => "Referencia interna",
        ValidUntil = "valid_until" => "Vigente hasta",
        Ignore = "ignore" => "No importar",
    }
}
choice! {
    pub enum Mode {
        Append = "append" => "Agregar a lo que ya hay",
        Replace = "replace" => "Reemplazar toda la lista",
    }
}
choice! {
    pub enum Delimiter { Comma = "," => "Coma", Semicolon = ";" => "Punto y coma", Tab = "\t" => "Tabulación" }
}

impl Delimiter {
    pub fn char(self) -> char {
        match self {
            Self::Comma => ',',
            Self::Semicolon => ';',
            Self::Tab => '\t',
        }
    }
}

/// What a file brought in: digests, counts and row numbers, never what the cells said.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ImportReceipt {
    pub file_sha256: Digest,
    pub file_bytes: i64,
    pub rows_total: i64,
    pub delimiter: Delimiter,
    pub has_header: bool,
    pub mapping: List<Field, MAX_COLUMNS>,
    pub mode: Mode,
    pub skipped: List<SkippedRow, 200>,
    pub skipped_total: i64,
    pub preview_sha256: Digest,
}

/// One content of the list. Cases say which one they were compared with.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Version {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub list_id: Identifier,
    pub version: i64,
    pub list_revision: i64,
    pub source: Source,
    pub active_entries: i64,
    pub added: i64,
    pub updated: i64,
    pub removed: i64,
    pub manifest_sha256: Digest,
    pub import_receipt: Option<ImportReceipt>,
    pub reason: Reason,
    pub created_by: Identifier,
    pub created_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl Version {
    pub fn consistent(&self) -> bool {
        (self.source == Source::Import) == self.import_receipt.is_some()
            && self.added + self.updated + self.removed > 0
    }
}

/// Digest of exactly the entries in force, whatever order they are stored in.
pub fn manifest(mut entries: Vec<(String, String)>) -> String {
    entries.sort_unstable();
    digest(&("private-list-manifest/1", entries))
}

/// A command and the version it wrote, when it changed the entries.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Changed {
    pub list: PrivateList,
    pub version: Option<Version>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreateList {
    pub metadata: Metadata,
    pub reason: Reason,
}

impl Check for CreateList {
    fn check(&self) -> Result<(), Rule> {
        self.metadata.check()
    }
}

choice! {
    pub enum ListAction {
        Update = "update" => "Cambiar los datos",
        ConfirmReview = "confirm_review" => "Confirmar que está al día",
        Retire = "retire" => "Retirar la lista",
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChangeList {
    pub expected_revision: i64,
    pub action: ListAction,
    #[serde(default)]
    pub metadata: Option<Metadata>,
    pub reason: Reason,
}

impl Check for ChangeList {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.expected_revision >= 1, "REQUEST_VALIDATION_FAILED", "expected_revision");
        let updates = self.action == ListAction::Update;
        rule!(updates == self.metadata.is_some(), "PRIVATE_LIST_METADATA_SCOPE", "metadata");
        self.metadata.check()
    }
}

/// What a person writes for one entry, before it is read the same way as a file row.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EntryDraft {
    #[serde(default)]
    pub identifier: Cell<40>,
    pub primary_name: Cell<MAX_CELL>,
    #[serde(default)]
    pub aliases: List<Cell<MAX_CELL>, MAX_ALIASES>,
    #[serde(default)]
    pub category: Cell<MAX_CELL>,
    #[serde(default)]
    pub private_note: Cell<MAX_CELL>,
    #[serde(default)]
    pub source_reference: Cell<MAX_CELL>,
    #[serde(default)]
    pub valid_until: Cell<20>,
}

/// Text as it was written, with no other rule than its length.
#[derive(Clone, Default, PartialEq, Serialize)]
#[serde(transparent)]
pub struct Cell<const MAX: usize>(String);

impl<const MAX: usize> Cell<MAX> {
    pub fn new(value: &str) -> Result<Self, &'static str> {
        let value = value.trim();
        if value.chars().count() > MAX { Err("TEXT_TOO_LONG") } else { Ok(Self(value.into())) }
    }
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl<const MAX: usize> std::fmt::Debug for Cell<MAX> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("\"…\"")
    }
}

impl<'de, const MAX: usize> Deserialize<'de> for Cell<MAX> {
    fn deserialize<D: serde::Deserializer<'de>>(source: D) -> Result<Self, D::Error> {
        Self::new(&String::deserialize(source)?).map_err(serde::de::Error::custom)
    }
}

choice! {
    pub enum EntryAction { Upsert = "upsert" => "Guardar", Remove = "remove" => "Quitar" }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EditEntry {
    pub expected_version: i64,
    pub action: EntryAction,
    #[serde(default)]
    pub entry_id: Option<Identifier>,
    #[serde(default)]
    pub entry: Option<EntryDraft>,
    pub reason: Reason,
}

impl Check for EditEntry {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.expected_version >= 0, "REQUEST_VALIDATION_FAILED", "expected_version");
        let saves = self.action == EntryAction::Upsert;
        let complete = saves == self.entry.is_some() && (saves || self.entry_id.is_some());
        rule!(complete, "PRIVATE_LIST_EDIT_SCOPE", "entry");
        Ok(())
    }
}

/// Search text travels in the body, never in an address that gets logged.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SearchEntries {
    #[serde(default)]
    pub version: Option<i64>,
    #[serde(default)]
    pub query: Cell<120>,
    #[serde(default)]
    pub cursor: Cell<200>,
    #[serde(default)]
    pub limit: traza_kit::Limit<25, 50>,
}

impl Check for SearchEntries {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.version.is_none_or(|v| v >= 1), "REQUEST_VALIDATION_FAILED", "version");
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct EntryPage {
    pub list_id: Identifier,
    pub version: i64,
    pub items: Vec<Entry>,
    pub next_cursor: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct ExportFile {
    pub list_id: Identifier,
    pub version: i64,
    pub manifest_sha256: Digest,
    pub filename: String,
    pub content_type: &'static str,
    pub rows: i64,
    pub neutralized_cells: i64,
    pub csv: String,
}

unchecked!(ImportReceipt);

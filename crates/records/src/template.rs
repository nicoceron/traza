//! The forms a team asks others to fill in.
//!
//! A form is a chain of versions. A request copies the version it uses, so changing the form
//! later never changes what someone was asked or what they answered.

use std::collections::BTreeSet;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use traza_cases::{digest_of, request_hash};
use traza_db::{Event, Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Page, Result, Rule, Str, choice, rule,
};
use unicode_normalization::UnicodeNormalization;

use crate::{
    chain::{self, Chained, stamp, unsealed},
    document::Reason,
    extraction::Label,
    inspect::Media,
    receipt::{self, Resource},
    slug::Slug,
};

choice! {
    /// A fact of the case that decides whether something is asked.
    pub enum About {
        Relationship = "relationship" => "La relación con la otra empresa",
        Jurisdiction = "jurisdiction" => "El lugar",
        Activity = "activity" => "La actividad",
    }
}

choice! {
    pub enum Operator {
        Equals = "equals" => "es",
        In = "in" => "es alguna de estas",
    }
}

/// Asks something only when a fact of the case has one of some values.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Condition {
    pub field: About,
    pub operator: Operator,
    pub values: List<Str<1, 300>, 20>,
}

impl Check for Condition {
    fn check(&self) -> Result<(), Rule> {
        let one = self.operator == Operator::In || self.values.len() == 1;
        rule!(one && !self.values.is_empty(), "CONDITION_EQUALS_SINGLE_VALUE", "when");
        let distinct: BTreeSet<_> = self.values.iter().map(|value| same(value)).collect();
        rule!(distinct.len() == self.values.len(), "CONDITION_VALUES_DUPLICATE", "when");
        Ok(())
    }
}

/// Texts that only differ in capitals, spaces or the way letters are stored are the same.
/// Accents count, so that different words never match by accident.
pub(crate) fn same(text: &str) -> String {
    let text: String = text.nfkc().flat_map(char::to_lowercase).collect();
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// The facts of a case at the moment of asking.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Context {
    #[serde(default)]
    pub relationship: Str<0, 300>,
    pub jurisdiction: Str<2, 100>,
    #[serde(default)]
    pub activity: Str<0, 300>,
}

impl Context {
    fn meets(&self, conditions: &[Condition]) -> bool {
        conditions.iter().all(|condition| {
            let fact = same(match condition.field {
                About::Relationship => &self.relationship,
                About::Jurisdiction => &self.jurisdiction,
                About::Activity => &self.activity,
            });
            !fact.is_empty() && condition.values.iter().any(|value| same(value) == fact)
        })
    }
}

choice! {
    pub enum AnswerKind {
        Text = "text" => "Texto corto",
        LongText = "long_text" => "Texto largo",
        Date = "date" => "Fecha",
        Number = "number" => "Número",
        Choice = "choice" => "Una opción de una lista",
        Identifier = "identifier" => "Número de identificación",
    }
}

fn short_text() -> AnswerKind {
    AnswerKind::Text
}
const fn yes() -> bool {
    true
}
const fn usual_length() -> usize {
    500
}
const fn one() -> usize {
    1
}
const fn two_weeks() -> i64 {
    14
}
fn only_pdf() -> List<Media, 7> {
    List::new(vec![Media::Pdf]).unwrap_or_default()
}

/// A question of a form.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Question {
    pub field_id: Slug,
    pub label: Label,
    #[serde(default)]
    pub help: Str<0, 500>,
    #[serde(default = "short_text")]
    pub kind: AnswerKind,
    #[serde(default = "yes")]
    pub required: bool,
    #[serde(default)]
    pub choices: List<Label, 30>,
    #[serde(default = "usual_length")]
    pub max_length: usize,
    #[serde(default)]
    pub when: List<Condition, 5>,
}

impl Check for Question {
    fn check(&self) -> Result<(), Rule> {
        let distinct: BTreeSet<_> = self.choices.iter().collect();
        let listed = (self.kind == AnswerKind::Choice) != self.choices.is_empty();
        let valid = listed && distinct.len() == self.choices.len();
        rule!(valid, "TEMPLATE_CHOICES_INVALID", "choices");
        rule!((1..=4000).contains(&self.max_length), "TEMPLATE_LENGTH_INVALID", "max_length");
        self.when.check()
    }
}

/// A document that a form asks for.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Paper {
    pub document_key: Slug,
    pub label: Label,
    #[serde(default)]
    pub description: Str<0, 500>,
    #[serde(default = "yes")]
    pub required: bool,
    #[serde(default = "only_pdf")]
    pub accepted_media_types: List<Media, 7>,
    #[serde(default = "one")]
    pub max_files: usize,
    #[serde(default)]
    pub when: List<Condition, 5>,
}

impl Check for Paper {
    fn check(&self) -> Result<(), Rule> {
        let kinds: BTreeSet<_> = self.accepted_media_types.iter().collect();
        let field = "accepted_media_types";
        rule!(!kinds.is_empty(), "TEMPLATE_MEDIA_TYPES_REQUIRED", field);
        let distinct = kinds.len() == self.accepted_media_types.len();
        rule!(distinct, "TEMPLATE_MEDIA_TYPES_DUPLICATE", field);
        rule!((1..=5).contains(&self.max_files), "TEMPLATE_FILES_INVALID", "max_files");
        self.when.check()
    }
}

/// Everything a form says and asks.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Content {
    pub name: Str<3, 200>,
    pub purpose_notice: Str<20, 4000>,
    pub retention_notice: Str<20, 2000>,
    pub attestation_text: Str<20, 2000>,
    #[serde(default)]
    pub fields: List<Question, 40>,
    #[serde(default)]
    pub documents: List<Paper, 20>,
    #[serde(default)]
    pub request_ownership: bool,
    #[serde(default = "two_weeks")]
    pub request_validity_days: i64,
    /// Last day on which this version can be sent to someone.
    #[serde(default)]
    pub valid_until: Option<NaiveDate>,
    pub change_reason: Reason,
}

impl Check for Content {
    fn check(&self) -> Result<(), Rule> {
        self.fields.check()?;
        self.documents.check()?;
        let asks = !self.fields.is_empty() || !self.documents.is_empty() || self.request_ownership;
        rule!(asks, "TEMPLATE_EMPTY");
        let questions: BTreeSet<_> = self.fields.iter().map(|field| &field.field_id).collect();
        rule!(questions.len() == self.fields.len(), "TEMPLATE_FIELD_DUPLICATE", "fields");
        let papers: BTreeSet<_> = self.documents.iter().map(|item| &item.document_key).collect();
        rule!(papers.len() == self.documents.len(), "TEMPLATE_DOCUMENT_DUPLICATE", "documents");
        let days = (1..=30).contains(&self.request_validity_days);
        rule!(days, "TEMPLATE_VALIDITY_INVALID", "request_validity_days");
        Ok(())
    }
}

/// A question that applies to one case.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Asked {
    pub field_id: Slug,
    pub label: Label,
    #[serde(default)]
    pub help: Str<0, 500>,
    pub kind: AnswerKind,
    pub required: bool,
    #[serde(default)]
    pub choices: List<Label, 30>,
    pub max_length: usize,
}

/// A document that applies to one case.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Wanted {
    pub document_key: Slug,
    pub label: Label,
    #[serde(default)]
    pub description: Str<0, 500>,
    pub required: bool,
    pub accepted_media_types: List<Media, 7>,
    pub max_files: usize,
}

/// What a form asks in one case, and what it leaves out.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Requirements {
    pub fields: Vec<Asked>,
    pub documents: Vec<Wanted>,
    pub request_ownership: bool,
    #[serde(default)]
    pub excluded_field_ids: Vec<Slug>,
    #[serde(default)]
    pub excluded_document_keys: Vec<Slug>,
}

impl Requirements {
    pub fn is_empty(&self) -> bool {
        self.fields.is_empty() && self.documents.is_empty() && !self.request_ownership
    }
}

impl Content {
    /// What this form asks when the facts of the case are these.
    pub fn applied_to(&self, context: &Context) -> Requirements {
        let (fields, no_fields): (Vec<_>, Vec<_>) =
            self.fields.iter().partition(|field| context.meets(&field.when));
        let (documents, no_documents): (Vec<_>, Vec<_>) =
            self.documents.iter().partition(|item| context.meets(&item.when));
        let ask = |field: &Question| Asked {
            field_id: field.field_id.clone(),
            label: field.label.clone(),
            help: field.help.clone(),
            kind: field.kind,
            required: field.required,
            choices: field.choices.clone(),
            max_length: field.max_length,
        };
        let want = |item: &Paper| Wanted {
            document_key: item.document_key.clone(),
            label: item.label.clone(),
            description: item.description.clone(),
            required: item.required,
            accepted_media_types: item.accepted_media_types.clone(),
            max_files: item.max_files,
        };
        Requirements {
            fields: fields.into_iter().map(ask).collect(),
            documents: documents.into_iter().map(want).collect(),
            request_ownership: self.request_ownership,
            excluded_field_ids: no_fields.iter().map(|field| field.field_id.clone()).collect(),
            excluded_document_keys: no_documents
                .iter()
                .map(|item| item.document_key.clone())
                .collect(),
        }
    }
}

choice! {
    pub enum TemplateStatus {
        Draft = "draft" => "Borrador",
        Published = "published" => "Publicado",
    }
}

/// One version of a form.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Template {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub template_id: Identifier,
    pub revision: i64,
    pub status: TemplateStatus,
    pub content: Content,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl Chained for Template {
    const TABLE: &'static str = "kyb_template_revision";
    const ID: &'static str = "template_id";
    const COLUMNS: &'static [(&'static str, &'static str)] = &[
        ("tenant_id", "$.tenant_id"),
        ("template_id", "$.template_id"),
        ("revision", "$.revision"),
        ("status", "$.status"),
        ("actor_id", "$.updated_by"),
        ("sha256", "$.sha256"),
    ];
    const LIMIT: usize = 131_072;

    fn missing() -> Error {
        Error::missing(
            "KYB_TEMPLATE_NOT_FOUND",
            "Ese formulario no existe o todavía no se publica.",
        )
    }
    fn damaged() -> Error {
        Error::integrity(
            "KYB_TEMPLATE_INTEGRITY_INVALID",
            "El historial guardado de este formulario no es válido.",
        )
    }
    fn too_large() -> Error {
        Error::invalid(
            "KYB_TEMPLATE_TOO_LARGE",
            "El formulario es demasiado largo. Quítale textos.",
        )
    }
    stamp!();
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SaveDraft {
    pub expected_revision: i64,
    pub content: Content,
}

impl Check for SaveDraft {
    fn check(&self) -> Result<(), Rule> {
        self.content.check()
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Publish {
    pub expected_revision: i64,
    /// Digest of the content the person reviewed.
    pub content_sha256: Digest,
}
traza_kit::unchecked!(Publish);

/// Every change needs the role that manages forms. Anyone who can read cases sees the published
/// ones.
fn admit(tx: &Tx, published: bool) -> Result<()> {
    tx.require(if published { "case:read" } else { "kyb:template" })
}

fn load(tx: &Tx, id: &str, revision: Option<i64>, published: bool) -> Result<Template> {
    chain::load_with(tx, id, revision, published.then_some(("status", "published")))
}

pub fn get(tx: &Tx, id: &str, revision: Option<i64>, published: bool) -> Result<Template> {
    admit(tx, published)?;
    load(tx, id, revision, published)
}

pub fn list(tx: &Tx, published: bool, after: &str, limit: usize) -> Result<Page<Template>> {
    admit(tx, published)?;
    chain::newest(tx, published.then_some(("status", "published")), after, limit)
}

pub fn history(tx: &Tx, id: &str, before: Option<i64>, limit: usize) -> Result<Page<Template>> {
    get(tx, id, None, false)?;
    chain::history(tx, id, before, limit)
}

fn done(tx: &Tx, key: &Key, request: &str) -> Result<Option<Template>> {
    admit(tx, false)?;
    let Some(left) = receipt::find(tx, key.as_str(), request)? else { return Ok(None) };
    load(tx, &left.resource_id, Some(left.revision), false).map(Some)
}

fn keep(tx: &Tx, value: &Template, key: &Key, request: &str, action: &str) -> Result<Template> {
    let saved = chain::save(tx, value)?;
    let id = saved.template_id.as_str();
    receipt::keep(tx, key, request, action, (Resource::Template, id, saved.revision))?;
    let event = format!("kyb_template.{}", saved.status);
    tx.audit(
        Event::new(&event, "kyb:template", "kyb_template", id)
            .reason("kyb_request")
            .meta("revision", saved.revision)
            .meta("sha256", &saved.sha256),
    )?;
    Ok(saved)
}

pub fn create(tx: &Tx, content: &Content, key: &Key) -> Result<Template> {
    let request = request_hash("template.create", content);
    if let Some(template) = done(tx, key, &request)? {
        return Ok(template);
    }
    let person = tx.principal_id()?;
    let template = Template {
        schema_version: "kyb-template/1".into(),
        tenant_id: traza_cases::ident(tx.tenant()?)?,
        template_id: traza_cases::ident(&tx.id("kybtemplate"))?,
        revision: 1,
        status: TemplateStatus::Draft,
        content: content.clone(),
        updated_by: person.into(),
        updated_at: tx.now(),
        previous_sha256: None,
        sha256: unsealed()?,
    };
    keep(tx, &template, key, &request, "template.create")
}

fn open(tx: &Tx, id: &str, expected: i64) -> Result<Template> {
    let prior = load(tx, id, None, false)?;
    if prior.revision == expected {
        return Ok(prior);
    }
    Err(Error::conflict(
        "KYB_TEMPLATE_VERSION_CONFLICT",
        "Otra persona cambió este formulario mientras lo editabas. Ábrelo de nuevo.",
    ))
}

/// Saves a change without offering it yet. The published version stays in use.
pub fn draft(tx: &Tx, id: &str, body: &SaveDraft, key: &Key) -> Result<Template> {
    let request = request_hash(&format!("template.draft:{id}"), body);
    if let Some(template) = done(tx, key, &request)? {
        return Ok(template);
    }
    let prior = open(tx, id, body.expected_revision)?;
    let mut next = chain::next(tx, &prior)?;
    next.status = TemplateStatus::Draft;
    next.content = body.content.clone();
    keep(tx, &next, key, &request, "template.draft")
}

/// Offers the exact draft that the person reviewed.
pub fn publish(tx: &Tx, id: &str, body: &Publish, key: &Key) -> Result<Template> {
    let request = request_hash(&format!("template.publish:{id}"), body);
    if let Some(template) = done(tx, key, &request)? {
        return Ok(template);
    }
    let prior = open(tx, id, body.expected_revision)?;
    if prior.status != TemplateStatus::Draft {
        return Err(Error::conflict(
            "KYB_TEMPLATE_DRAFT_REQUIRED",
            "Esta versión ya está publicada. Haz un cambio antes de publicar otra.",
        ));
    }
    if digest_of(&prior.content)? != body.content_sha256 {
        return Err(Error::conflict(
            "KYB_TEMPLATE_PREVIEW_MISMATCH",
            "El borrador ya no es el que revisaste. Ábrelo de nuevo.",
        ));
    }
    usable(tx, &prior.content)?;
    let mut next = chain::next(tx, &prior)?;
    next.status = TemplateStatus::Published;
    keep(tx, &next, key, &request, "template.publish")
}

/// Fails once the last day of a version has passed.
pub(crate) fn usable(tx: &Tx, content: &Content) -> Result<()> {
    if content.valid_until.is_none_or(|last| last >= tx.now().date()) {
        return Ok(());
    }
    Err(Error::invalid(
        "KYB_TEMPLATE_EXPIRED",
        "Ya pasó la fecha hasta la que se podía usar este formulario. Cámbiala y publícalo de nuevo.",
    ))
}

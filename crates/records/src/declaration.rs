//! What someone declared about the owners of a company on one date, and what others think of it.
//!
//! Reviewing a declaration records a person's judgement and the evidence behind it. It stays a
//! declaration: Traza cannot consult any register of owners.

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use traza_cases::{Cases, citation::ExtractionReview, folder, request_hash};
use traza_db::{Event, Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Page, Result, Rule, Str, choice, rule,
};

use crate::{
    chain::{self, Chained, stamp, unsealed},
    extraction::{Corroboration, Judgement, judge},
    link::{self, Link, LinkKind},
    ownership::{Summary, Table},
    receipt::{self, Resource},
};

choice! {
    /// Whose word a declaration is.
    pub enum Voice {
        Counterparty = "counterparty_declaration" => "Lo declaró la otra empresa",
        Own = "customer_record" => "Registro propio",
        Official = "official_record_reference" => "Tomado de un registro oficial que alguien consultó",
    }
}

choice! {
    /// What a declaration was taken from.
    pub enum SourceKind {
        Submission = "submission" => "La entrega de la otra empresa",
        Document = "document" => "Un documento del caso",
        Evidence = "case_evidence" => "Una evidencia del caso",
        Citation = "citation_only" => "Otra fuente que describo",
    }
}

impl SourceKind {
    const fn link(self) -> Option<LinkKind> {
        match self {
            Self::Submission => Some(LinkKind::Submission),
            Self::Document => Some(LinkKind::Document),
            Self::Evidence => Some(LinkKind::Evidence),
            Self::Citation => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Origin {
    pub kind: SourceKind,
    #[serde(default)]
    pub reference_id: Option<Identifier>,
    #[serde(default)]
    pub reference_sha256: Option<Digest>,
    #[serde(default)]
    pub citation: Str<0, 500>,
}

impl Origin {
    /// Whether the words that describe the source say something.
    fn cited(&self) -> bool {
        self.citation.chars().count() >= 10
    }

    /// The exact evidence it points to, when it is part of the case.
    pub fn link(&self) -> Option<Link> {
        Some(Link {
            kind: self.kind.link()?,
            reference_id: self.reference_id.clone()?,
            reference_sha256: self.reference_sha256.clone()?,
        })
    }
}

impl Check for Origin {
    fn check(&self) -> Result<(), Rule> {
        let marks = [self.reference_id.is_some(), self.reference_sha256.is_some()];
        let expected = self.kind != SourceKind::Citation;
        let bound = marks.iter().all(|mark| *mark == expected);
        rule!(bound, "OWNERSHIP_SOURCE_REFERENCE_INVALID", "source");
        rule!(expected || self.cited(), "OWNERSHIP_CITATION_REQUIRED", "citation");
        Ok(())
    }
}

/// A declaration as a person writes it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Content {
    pub subject_name: Str<1, 300>,
    pub as_of: NaiveDate,
    pub provenance: Voice,
    pub source: Origin,
    pub table: Table,
    #[serde(default)]
    pub notes: Str<0, 2000>,
}

impl Check for Content {
    fn check(&self) -> Result<(), Rule> {
        self.table.check()?;
        self.source.check()?;
        let filled = !self.table.parties.is_empty() && !self.table.holdings.is_empty();
        rule!(filled, "OWNERSHIP_TABLE_EMPTY", "table");
        let theirs =
            self.source.kind != SourceKind::Submission || self.provenance == Voice::Counterparty;
        rule!(theirs, "OWNERSHIP_PROVENANCE_SOURCE_MISMATCH", "provenance");
        let cited = self.provenance != Voice::Official || self.source.cited();
        rule!(cited, "OWNERSHIP_CITATION_REQUIRED", "citation");
        self.table.summary().map(drop)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Create {
    pub case_id: Identifier,
    pub content: Content,
}

impl Check for Create {
    fn check(&self) -> Result<(), Rule> {
        self.content.check()
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Revise {
    pub expected_revision: i64,
    pub content: Content,
}

impl Check for Revise {
    fn check(&self) -> Result<(), Rule> {
        self.content.check()
    }
}

/// One version of a declaration.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Declaration {
    pub schema_version: String,
    pub tenant_id: Identifier,
    pub declaration_id: Identifier,
    pub revision: i64,
    pub case_id: Identifier,
    pub content: Content,
    pub summary: Summary,
    pub review: ExtractionReview,
    pub corroboration: Corroboration,
    #[serde(default)]
    pub links: List<Link, 10>,
    #[serde(default)]
    pub rationale: Str<0, 2000>,
    pub recorded_by: Identifier,
    pub updated_by: String,
    pub updated_at: At,
    pub previous_sha256: Option<Digest>,
    pub sha256: Digest,
}

impl Chained for Declaration {
    const TABLE: &'static str = "ownership_declaration_revision";
    const ID: &'static str = "declaration_id";
    const COLUMNS: &'static [(&'static str, &'static str)] = &[
        ("tenant_id", "$.tenant_id"),
        ("declaration_id", "$.declaration_id"),
        ("revision", "$.revision"),
        ("case_id", "$.case_id"),
        ("provenance", "$.content.provenance"),
        ("review", "$.review"),
        ("actor_id", "$.updated_by"),
        ("sha256", "$.sha256"),
    ];
    const LIMIT: usize = 262_144;

    fn missing() -> Error {
        Error::missing("OWNERSHIP_NOT_FOUND", "Esa declaración no existe o no tienes acceso.")
    }
    fn damaged() -> Error {
        Error::integrity(
            "OWNERSHIP_INTEGRITY_INVALID",
            "El historial guardado de esta declaración no es válido.",
        )
    }
    fn too_large() -> Error {
        Error::invalid(
            "OWNERSHIP_TOO_LARGE",
            "La declaración es demasiado larga. Acorta las notas.",
        )
    }
    stamp!();
}

fn open(tx: &Tx, id: &str, permission: &str) -> Result<Declaration> {
    tx.require(permission)?;
    let found: Declaration = chain::load(tx, id, None)?;
    folder::visible(tx, &found.case_id)?;
    Ok(found)
}

pub fn get(tx: &Tx, id: &str, revision: Option<i64>) -> Result<Declaration> {
    let newest = open(tx, id, "case:read")?;
    match revision {
        Some(number) if number != newest.revision => chain::load(tx, id, Some(number)),
        _ => Ok(newest),
    }
}

pub fn list(tx: &Tx, case: &str, after: &str, limit: usize) -> Result<Page<Declaration>> {
    tx.require("case:read")?;
    folder::visible(tx, case)?;
    chain::newest(tx, Some(("case_id", case)), after, limit)
}

/// Every declaration of a case, newest date first.
pub(crate) fn of_case(tx: &Tx, case: &str) -> Result<Vec<Declaration>> {
    let mut found = list(tx, case, "", 500)?.items;
    found.sort_by_key(|item| std::cmp::Reverse((item.content.as_of, item.updated_at)));
    Ok(found)
}

pub fn history(tx: &Tx, id: &str, before: Option<i64>, limit: usize) -> Result<Page<Declaration>> {
    open(tx, id, "case:read")?;
    chain::history(tx, id, before, limit)
}

fn done(tx: &Tx, key: &Key, request: &str) -> Result<Option<Declaration>> {
    let Some(left) = receipt::find(tx, key.as_str(), request)? else { return Ok(None) };
    chain::load(tx, &left.resource_id, Some(left.revision)).map(Some)
}

/// Checks that the source is part of the case and still says the same.
fn sourced(tx: &Tx, cases: &Cases, case: &str, content: &Content) -> Result<()> {
    match content.source.link() {
        Some(link) => link::check(tx, cases, case, &[link]),
        None => Ok(()),
    }
}

fn keep(
    tx: &Tx,
    value: &Declaration,
    key: &Key,
    request: &str,
    (action, verb): (&str, &str),
) -> Result<Declaration> {
    let saved = chain::save(tx, value)?;
    let left = (Resource::Ownership, saved.declaration_id.as_str(), saved.revision);
    receipt::keep(tx, key, request, action, left)?;
    tx.audit(
        Event::new(action, verb, "case", &saved.case_id)
            .reason("declared_ownership")
            .meta("declaration_id", &saved.declaration_id)
            .meta("revision", saved.revision)
            .meta("sha256", &saved.sha256)
            .meta("provenance", saved.content.provenance)
            .meta("review", saved.review)
            .meta("corroboration", saved.corroboration),
    )?;
    Ok(saved)
}

/// The totals of a table that already passed its checks.
fn summary(content: &Content) -> Result<Summary> {
    content.table.summary().map_err(crate::ownership::inconsistent)
}

pub fn create(tx: &Tx, cases: &Cases, body: &Create, key: &Key) -> Result<Declaration> {
    tx.require("case:write")?;
    let request = request_hash("ownership.create", body);
    if let Some(found) = done(tx, key, &request)? {
        return Ok(found);
    }
    folder::visible(tx, &body.case_id)?;
    sourced(tx, cases, &body.case_id, &body.content)?;
    let person = traza_cases::ident(tx.principal_id()?)?;
    let declaration = Declaration {
        schema_version: "ownership-declaration/1".into(),
        tenant_id: traza_cases::ident(tx.tenant()?)?,
        declaration_id: traza_cases::ident(&tx.id("ownership"))?,
        revision: 1,
        case_id: body.case_id.clone(),
        content: body.content.clone(),
        summary: summary(&body.content)?,
        review: ExtractionReview::Unreviewed,
        corroboration: Corroboration::None,
        links: List::default(),
        rationale: Str::default(),
        updated_by: person.to_string(),
        recorded_by: person,
        updated_at: tx.now(),
        previous_sha256: None,
        sha256: unsealed()?,
    };
    keep(tx, &declaration, key, &request, ("ownership.recorded", "case:write"))
}

fn changed() -> Error {
    Error::conflict(
        "OWNERSHIP_VERSION_CONFLICT",
        "Otra persona cambió esta declaración mientras la mirabas. Ábrela de nuevo.",
    )
}

/// Replaces what was declared. Earlier reviews do not carry over.
pub fn revise(tx: &Tx, cases: &Cases, id: &str, body: &Revise, key: &Key) -> Result<Declaration> {
    tx.require("case:write")?;
    let request = request_hash(&format!("ownership.revise:{id}"), body);
    if let Some(found) = done(tx, key, &request)? {
        return Ok(found);
    }
    let prior = open(tx, id, "case:write")?;
    if prior.revision != body.expected_revision {
        return Err(changed());
    }
    if prior.content == body.content {
        return Err(Error::invalid("OWNERSHIP_UNCHANGED", "No cambiaste nada de la declaración."));
    }
    sourced(tx, cases, &prior.case_id, &body.content)?;
    let mut next = chain::next(tx, &prior)?;
    next.content = body.content.clone();
    next.summary = summary(&body.content)?;
    next.review = ExtractionReview::Unreviewed;
    next.corroboration = Corroboration::None;
    next.links = List::default();
    next.rationale = Str::default();
    next.recorded_by = traza_cases::ident(tx.principal_id()?)?;
    keep(tx, &next, key, &request, ("ownership.revised", "case:write"))
}

/// Records what another person thinks of a declaration.
pub fn review(
    tx: &Tx,
    cases: &Cases,
    id: &str,
    body: &Judgement,
    key: &Key,
) -> Result<Declaration> {
    tx.require("case:review")?;
    let request = request_hash(&format!("ownership.review:{id}"), body);
    if let Some(found) = done(tx, key, &request)? {
        return Ok(found);
    }
    let prior = open(tx, id, "case:review")?;
    if prior.revision != body.expected_revision {
        return Err(changed());
    }
    let before = (prior.review, prior.corroboration, &prior.links);
    judge(tx, cases, &prior.case_id, &prior.recorded_by, body, before)?;
    let mut next = chain::next(tx, &prior)?;
    next.review = body.review;
    next.corroboration = body.corroboration;
    next.links = body.links.clone();
    next.rationale = Str::clip(&*body.rationale);
    keep(tx, &next, key, &request, ("ownership.reviewed", "case:review"))
}

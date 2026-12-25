//! Cases: the question someone is working on, its evidence and every decision about it.
//!
//! A case is a folder (title, notes, subjects) with an append-only chain of sealed versions.
//! Every command loads the newest version, builds a [`Draft`] and hands it to
//! [`Cases::append`], which checks the rules and writes the next one.

mod api;
pub mod assessment;
pub mod assign;
pub mod buyer;
pub mod citation;
pub mod directory;
pub mod drafts;
pub mod escalation;
pub mod expiry;
pub mod folder;
pub mod identity;
mod install;
pub mod keep;
pub mod library;
pub mod lifecycle;
pub mod named;
pub mod offboard;
pub mod opportunity;
mod past;
pub mod policy;
pub mod quarantine;
pub mod queue;
pub mod relationship;
pub mod renewal;
pub mod resemblance;
pub mod retention;
mod rules;
pub mod screening;
pub mod search;
mod store;
pub mod ui;
pub mod work;

use std::collections::BTreeSet;

use futures::future::BoxFuture;
use serde::{Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use traza_db::{Principal, Tx};
use traza_kit::{At, Digest, Error, Identifier, Result, Text, canon, digest};
use traza_web::{App, Caller, Html};

use citation::{Citation, DocumentText, Resolved};
use policy::{PolicyCheck, PolicyContent};
use renewal::{ContractIdentity, Revalidation};
use search::{CompanyHit, Matches, QuestionHit, SourceHit, TerritoryHit};
use work::{Content, Evidence, Kind, Revision};

pub use api::routes;
pub use install::install;
pub use past::Undone;
pub use store::{Readiness, WorkFilter, cases_about, screening_request};

/// What other slices add to a case. Every method has a neutral default.
pub trait Hook: Send + Sync {
    /// Refuses a change that belongs to another slice's own command.
    fn guard(&self, _: &Tx, _prior: Option<&Revision>, _next: &Draft) -> Result<()> {
        Ok(())
    }
    /// Runs in the same transaction right after a version is saved.
    fn written(&self, _: &Tx, _: &Revision) -> Result<()> {
        Ok(())
    }
    /// Reasons that prevent an approval.
    fn gaps(&self, _: &Tx, _: &Content, _: &[Evidence]) -> Result<Vec<String>> {
        Ok(Vec::new())
    }
    /// Evidence whose source is suspended.
    fn blocked(&self, _: &Tx, _: &Revision) -> Result<BTreeSet<String>> {
        Ok(BTreeSet::new())
    }
    /// Finds a quote in an uploaded document. `None` when documents are not its business.
    fn document(&self, _: &Tx, _: &Revision, _: &DocumentText) -> Option<Result<Resolved>> {
        None
    }
    /// When the file behind a check that a person does was accepted, if the case has one.
    fn proof(&self, _: &Tx, _case: &str, _: &PolicyCheck) -> Result<Option<At>> {
        Ok(None)
    }
    /// Values read from the documents of a case, ready to be cited, with their text.
    fn quotes(&self, _: &Tx, _: &Revision) -> Result<Vec<(DocumentText, String)>> {
        Ok(Vec::new())
    }
    /// Facts to add to what is missing before an approval.
    fn readiness(&self, _: &Tx, _: &Revision) -> Result<Vec<Value>> {
        Ok(Vec::new())
    }
    /// Plain words for a gap code that this slice reports.
    fn explain(&self, _code: &str) -> Option<String> {
        None
    }
    /// Draws evidence whose content this slice wrote.
    fn show(&self, _: &Evidence) -> Option<Html> {
        None
    }
    /// Something else that a person can do with a case, for its first page.
    fn ways(&self, _: &Caller, _case: &str) -> Result<Option<Html>> {
        Ok(None)
    }
    /// Checks references a policy makes before it is saved.
    fn policy(&self, _: &Tx, _: &PolicyContent) -> Result<()> {
        Ok(())
    }
    /// More places a policy check can take its evidence from, as value and name.
    fn sources(&self, _: &Tx) -> Result<Vec<(String, String)>> {
        Ok(Vec::new())
    }
    /// What this slice adds above the checks of a case, such as its own way to run them.
    fn checks(&self, _: &Tx, _: &ui::Sheet) -> Result<Option<Html>> {
        Ok(None)
    }
    /// The whole NIT of a directory company, to compare it once. It is never kept in a case.
    fn nit<'a>(&'a self, _: &'a App, _company: &'a Identifier) -> Found<'a, String> {
        None
    }
    /// Directory companies as evidence for a new case.
    fn companies<'a>(&'a self, _: &'a App, _: &'a [Identifier]) -> Found<'a, Vec<Evidence>> {
        None
    }
    /// What public statistics say about a market, as evidence for a new case.
    fn market<'a>(&'a self, _: &'a App, _query: &'a str, _family: &'a str) -> Found<'a, Evidence> {
        None
    }
    /// The current publication of one exact contract.
    fn contract<'a>(&'a self, _: &'a App, _: &'a ContractIdentity) -> Found<'a, Revalidation> {
        None
    }
    /// Companies of a directory for a search. This and the next three give at most `limit`, best
    /// first. The search box asks a `Finder` instead.
    fn search_companies<'a>(
        &'a self,
        _: &'a Caller,
        _query: &'a str,
        _limit: usize,
    ) -> Found<'a, Matches<CompanyHit>> {
        None
    }
    /// Departments and municipalities for a search.
    fn search_territories<'a>(
        &'a self,
        _: &'a Caller,
        _query: &'a str,
        _limit: usize,
    ) -> Found<'a, Matches<TerritoryHit>> {
        None
    }
    /// Reviewed questions for a search, for whoever may ask them.
    fn search_questions<'a>(
        &'a self,
        _: &'a Caller,
        _query: &'a str,
        _limit: usize,
    ) -> Found<'a, Matches<QuestionHit>> {
        None
    }
    /// Published tables and maps for a search.
    fn search_sources<'a>(
        &'a self,
        _: &'a Caller,
        _query: &'a str,
        _limit: usize,
    ) -> Found<'a, Matches<SourceHit>> {
        None
    }
}

/// An answer that needs a source, from the slice that reads it. `None` from the others.
pub type Found<'a, T> = Option<BoxFuture<'a, Result<T>>>;

/// The case service.
#[derive(Default)]
pub struct Cases {
    hooks: Vec<Box<dyn Hook>>,
}

impl Cases {
    pub fn new() -> Self {
        Self::default()
    }

    #[must_use]
    pub fn hook(mut self, hook: impl Hook + 'static) -> Self {
        self.hooks.push(Box::new(hook));
        self
    }

    /// Evidence of `work` that cannot be used now because its source is suspended.
    pub fn blocked(&self, tx: &Tx, work: &Revision) -> Result<BTreeSet<String>> {
        let mut blocked = BTreeSet::new();
        for hook in &self.hooks {
            blocked.extend(hook.blocked(tx, work)?);
        }
        Ok(blocked)
    }

    /// When the file behind a person's check was accepted.
    pub(crate) fn proof(&self, tx: &Tx, case: &str, rule: &PolicyCheck) -> Result<Option<At>> {
        let mut found = None;
        for hook in &self.hooks {
            found = found.max(hook.proof(tx, case, rule)?);
        }
        Ok(found)
    }

    /// Everything the documents of a case offer to cite.
    pub fn quotes(&self, tx: &Tx, work: &Revision) -> Result<Vec<(DocumentText, String)>> {
        let mut quotes = Vec::new();
        for hook in &self.hooks {
            quotes.extend(hook.quotes(tx, work)?);
        }
        Ok(quotes)
    }

    /// Plain words for a gap code reported by another slice.
    pub fn explain(&self, code: &str) -> Option<String> {
        self.hooks.iter().find_map(|hook| hook.explain(code))
    }

    /// The drawing of evidence whose content another slice wrote.
    pub fn show(&self, item: &Evidence) -> Option<Html> {
        self.hooks.iter().find_map(|hook| hook.show(item))
    }

    /// Every other source a policy check may name, as value and name.
    pub fn sources(&self, tx: &Tx) -> Result<Vec<(String, String)>> {
        let mut sources = Vec::new();
        for hook in &self.hooks {
            sources.extend(hook.sources(tx)?);
        }
        Ok(sources)
    }

    pub(crate) fn ways(&self, caller: &Caller, case: &str) -> Result<Vec<Html>> {
        let ways = self.hooks.iter().map(|hook| hook.ways(caller, case));
        ways.filter_map(Result::transpose).collect()
    }

    pub(crate) fn checks(&self, tx: &Tx, sheet: &ui::Sheet) -> Result<Vec<Html>> {
        let drawn = self.hooks.iter().map(|hook| hook.checks(tx, sheet));
        drawn.filter_map(Result::transpose).collect()
    }

    /// The whole NIT of a company, or nothing when no slice can look it up.
    pub async fn nit(&self, app: &App, company: &Identifier) -> Result<Option<String>> {
        match self.hooks.iter().find_map(|hook| hook.nit(app, company)) {
            Some(answer) => answer.await.map(Some),
            None => Ok(None),
        }
    }

    pub async fn companies(&self, app: &App, ids: &[Identifier]) -> Result<Vec<Evidence>> {
        self.hooks.iter().find_map(|hook| hook.companies(app, ids)).ok_or_else(no_reader)?.await
    }

    pub async fn market(&self, app: &App, query: &str, family: &str) -> Result<Evidence> {
        self.hooks
            .iter()
            .find_map(|hook| hook.market(app, query, family))
            .ok_or_else(no_reader)?
            .await
    }

    pub async fn contract(&self, app: &App, identity: &ContractIdentity) -> Result<Revalidation> {
        self.hooks.iter().find_map(|hook| hook.contract(app, identity)).ok_or_else(no_reader)?.await
    }

    /// Finds the exact text behind a citation.
    pub fn resolve(
        &self,
        tx: &Tx,
        work: &Revision,
        citation: &Citation,
        blocked: &BTreeSet<String>,
    ) -> Result<Resolved> {
        match citation {
            Citation::Source(text) => {
                if blocked.contains(text.evidence_id.as_str()) {
                    return Err(Error::unavailable(
                        "SOURCE_UNAVAILABLE",
                        "La fuente de esa evidencia está en pausa.",
                    ));
                }
                citation::source_text(work, text)
            }
            Citation::Document(text) => self
                .hooks
                .iter()
                .find_map(|hook| hook.document(tx, work, text))
                .unwrap_or_else(|| Err(citation::invalid())),
        }
    }
}

fn no_reader() -> Error {
    Error::unavailable("SOURCE_READER_MISSING", "Esa fuente no se puede consultar ahora.")
}

/// The next version of a case before it is checked and saved.
#[derive(Debug, Clone)]
pub struct Draft {
    pub kind: Kind,
    pub title: Text,
    pub content: Content,
    pub evidence: Vec<Evidence>,
    /// Why a decision or review went back to pending.
    pub reopened: Option<String>,
    pub(crate) relationships: bool,
    pub(crate) escalations: bool,
    pub(crate) expiry: bool,
}

impl Draft {
    pub fn new(kind: Kind, title: Text, content: Content, evidence: Vec<Evidence>) -> Self {
        Self {
            kind,
            title,
            content,
            evidence,
            reopened: None,
            relationships: false,
            escalations: false,
            expiry: false,
        }
    }

    /// Adds evidence, replacing an earlier observation of the same thing.
    pub fn keep(&mut self, item: Evidence) {
        self.evidence.retain(|old| old.evidence_id != item.evidence_id);
        self.evidence.push(item);
    }
}

impl From<&Revision> for Draft {
    fn from(work: &Revision) -> Self {
        Self::new(work.kind, work.title.clone(), work.content.clone(), work.evidence.to_vec())
    }
}

/// Builds a record that carries its own digest in `sha256`.
pub fn seal<T: DeserializeOwned>(value: &Value) -> Result<T> {
    let (sealed, _) = canon::seal(value.clone(), "sha256");
    Ok(serde_json::from_value(sealed)?)
}

pub fn digest_of(value: &impl Serialize) -> Result<Digest> {
    Digest::new(digest(value)).map_err(Error::internal)
}

/// Digest that ties an idempotency key to one exact command.
pub fn request_hash(action: &str, body: &impl Serialize) -> String {
    digest(&json!({"action": action, "body": body}))
}

pub fn ident(value: &str) -> Result<Identifier> {
    Identifier::new(value).map_err(Error::internal)
}

pub(crate) fn short_id(prefix: &str, value: &Value) -> Result<Identifier> {
    ident(&format!("{prefix}{}", &digest(value)[..32]))
}

/// Approvals always need someone who did not prepare the case.
pub fn independent() -> Error {
    Error::forbidden(
        "INDEPENDENT_REVIEW_REQUIRED",
        "Quien preparó el caso no puede aprobarlo. Pide la revisión a otra persona.",
    )
}

pub fn same_version(actual: i64, expected: i64) -> Result<()> {
    if actual == expected {
        return Ok(());
    }
    Err(Error::conflict(
        "VERSION_CONFLICT",
        "Otra persona cambió esto mientras lo editabas. Ábrelo de nuevo para no perder su cambio.",
    )
    .with("current", actual)
    .with("expected", expected))
}

pub(crate) fn full(what: &'static str) -> impl Fn(&'static str) -> Error {
    move |_| Error::invalid("WORK_ITEM_LIMIT", format!("El caso ya tiene el máximo de {what}."))
}

/// Someone who may act in the workspace today, and a digest of their access.
pub(crate) fn member(tx: &Tx, id: &str) -> Result<(Principal, Digest)> {
    let (person, binding) = tx.member(id)?;
    Ok((person, Digest::new(binding).map_err(Error::internal)?))
}

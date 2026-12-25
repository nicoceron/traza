//! Statistics a person reviewed and keeps as evidence of a case. Every kind is built twice, to
//! show it and to save it, and saving stops when both do not match.

pub mod api;
pub mod care;
pub mod department;
pub mod digital;
pub mod places;
pub mod published;

use serde::Serialize;
use serde_json::{Value, json};
use traza_cases::{
    Cases, Draft, request_hash, same_version,
    work::{Content, CreateWork, Decision, Evidence, EvidenceKind, Kind, Revision, Scope},
};
use traza_db::{Key, Tx};
use traza_kit::{At, Check, Digest, Error, Identifier, Result, Str, Text, canonical, time::today};
use traza_source::capability;
use traza_web::Caller;

/// Largest brief that fits in a case.
pub const MAX_BYTES: usize = 786_432;

/// What a person asks to see before saving it.
pub trait Brief: Check + Serialize {
    fn title(&self) -> &str;
    fn question(&self) -> &str;
}

/// The body that saves a reviewed brief.
pub trait Save: Serialize {
    fn work(&self) -> CreateWork;
    /// Digest of the preview the person saw.
    fn reviewed(&self) -> &str;
}

pub(crate) fn market() -> Kind {
    Kind::Market
}

/// Declares the body that opens a case from one kind of brief. The case says exactly what the
/// brief says: the same title, the same question and nothing else to look for.
macro_rules! save_body {
    ($(#[$meta:meta])* $name:ident { $field:ident: $brief:ty }, $misplaced:literal) => {
        $(#[$meta])*
        #[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
        #[serde(deny_unknown_fields)]
        pub struct $name {
            #[serde(default = "crate::brief::market")]
            pub kind: traza_cases::work::Kind,
            pub title: traza_kit::Str<1, 200>,
            pub content: traza_cases::work::Content,
            #[serde(default)]
            pub opportunity_case_id: Option<traza_kit::Identifier>,
            #[serde(default)]
            pub candidate_ids: traza_kit::List<traza_kit::Identifier, 10>,
            #[serde(default)]
            pub market_query: traza_kit::Str<0, 120>,
            #[serde(default)]
            pub market_family: traza_kit::Str<0, 80>,
            pub $field: $brief,
            pub preview_sha256: traza_kit::Digest,
        }

        impl crate::brief::Save for $name {
            fn work(&self) -> traza_cases::work::CreateWork {
                traza_cases::work::CreateWork {
                    kind: self.kind,
                    title: self.title.clone(),
                    content: self.content.clone(),
                    opportunity_case_id: self.opportunity_case_id.clone(),
                    candidate_ids: self.candidate_ids.clone(),
                    market_query: self.market_query.clone(),
                    market_family: self.market_family.clone(),
                }
            }
            fn reviewed(&self) -> &str {
                &self.preview_sha256
            }
        }

        impl traza_kit::Check for $name {
            fn check(&self) -> Result<(), traza_kit::Rule> {
                use crate::brief::Brief as _;
                self.$field.check()?;
                self.content.check()?;
                let same = self.kind == traza_cases::work::Kind::Market
                    && *self.title == *self.$field.title()
                    && *self.content.scope.question == *self.$field.question()
                    && self.market_query.is_empty()
                    && self.market_family.is_empty()
                    && self.candidate_ids.is_empty()
                    && self.opportunity_case_id.is_none();
                traza_kit::rule!(same, $misplaced);
                Ok(())
            }
        }

        impl $name {
            /// The body a page sends after the person reviewed `preview`.
            pub fn new(
                owner: traza_kit::Identifier,
                geography: &str,
                brief: $brief,
                preview: traza_kit::Digest,
            ) -> Self {
                use crate::brief::Brief as _;
                Self {
                    kind: traza_cases::work::Kind::Market,
                    title: traza_kit::Str::clip(brief.title()),
                    content: crate::brief::content(owner, brief.question(), geography),
                    opportunity_case_id: None,
                    candidate_ids: traza_kit::List::default(),
                    market_query: traza_kit::Str::default(),
                    market_family: traza_kit::Str::default(),
                    $field: brief,
                    preview_sha256: preview,
                }
            }
        }
    };
}
pub(crate) use save_body;

pub(crate) fn content(owner: Identifier, question: &str, geography: &str) -> Content {
    Content::new(owner, Scope::new(Text::clip(question), Str::clip(geography), today()))
}

/// A brief as it would be saved right now.
pub struct Ready {
    pub evidence: Evidence,
    /// Words the case must use for its place, when the brief fixes them.
    geography: Option<String>,
}

impl Ready {
    /// Wraps a sealed brief. Its digest names both the evidence and its revision.
    pub fn new(
        prefix: &str,
        kind: EvidenceKind,
        identity: &str,
        brief: &impl Serialize,
        sha256: &str,
    ) -> Result<Self> {
        let id = format!("{prefix}-{sha256}");
        let evidence = Evidence::with_id(&id, kind, identity, sha256, brief, true, At::now())?;
        Ok(Self { evidence, geography: None })
    }

    #[must_use]
    pub fn about(mut self, geography: String) -> Self {
        self.geography = Some(geography);
        self
    }

    pub fn sha256(&self) -> &str {
        &self.evidence.source_revision
    }
}

/// Permission to open a case with a brief.
pub const OPEN: &str = "case:create";
/// Permission to add a brief to a case that already exists.
pub const ADD: &str = "case:write";

/// What a kind of brief needs before it can be read, and how it refuses.
pub struct Terms {
    pub capability: &'static str,
    /// Permission over the statistics, besides [`OPEN`] or [`ADD`].
    pub permission: &'static str,
    /// Code for a source that moved after the person reviewed it.
    pub changed: &'static str,
    /// Code for a case that names another place.
    pub misplaced: &'static str,
}

impl Terms {
    /// Checks the person and the source. It runs before and after reading.
    pub fn check(&self, caller: &Caller, change: &str) -> Result<()> {
        caller.require(change)?;
        caller.require(self.permission)?;
        capability::require(&caller.app, self.capability)
    }

    fn check_within(&self, tx: &Tx, change: &str) -> Result<()> {
        tx.require(change)?;
        tx.require(self.permission)?;
        match capability::serving(tx, self.capability)?.state {
            capability::State::Active => Ok(()),
            _ => Err(Error::unavailable(
                "CAPABILITY_QUARANTINED",
                "Esta fuente entró en pausa mientras guardabas. No se guardó nada.",
            )),
        }
    }
}

/// Opens a case with a brief the person reviewed. Repeating the request finds the first answer
/// without reading the source again.
pub async fn save<S: Save>(
    caller: &Caller,
    terms: &Terms,
    body: &S,
    key: &Key,
    read: impl Future<Output = Result<Ready>>,
) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    let request = request_hash("create", body);
    if let Some(done) = caller.read(|tx| cases.operation(tx, key, &request))? {
        return Ok(done);
    }
    terms.check(caller, OPEN)?;
    let ready = read.await?;
    same_preview(terms, &ready, body.reviewed())?;
    let work = body.work();
    if ready.geography.as_ref().is_some_and(|names| *work.content.scope.geography != **names) {
        return Err(Error::invalid(
            terms.misplaced,
            "El caso debe nombrar los mismos lugares que revisaste.",
        ));
    }
    caller.write(|tx| {
        terms.check_within(tx, OPEN)?;
        cases.create_for(tx, &work, vec![ready.evidence], key, &request)
    })
}

/// Adds a brief the person reviewed to a case that already exists.
pub async fn keep(
    caller: &Caller,
    terms: &Terms,
    into: (&str, i64),
    reviewed: &str,
    key: &Key,
    read: impl Future<Output = Result<Ready>>,
) -> Result<Revision> {
    let (case, expected) = into;
    let cases = caller.get::<Cases>();
    if let Some(done) = caller.read(|tx| cases.repeated(tx, key, case, expected))? {
        return Ok(done);
    }
    terms.check(caller, ADD)?;
    let ready = read.await?;
    same_preview(terms, &ready, reviewed)?;
    caller.write(|tx| {
        terms.check_within(tx, ADD)?;
        add(cases, tx, into, ready.evidence, key)
    })
}

/// Saves the next version of a case with one more piece of evidence. A decision already made
/// goes back to pending, because it was made without it.
pub fn add(
    cases: &Cases,
    tx: &Tx,
    (case, expected): (&str, i64),
    evidence: Evidence,
    key: &Key,
) -> Result<Revision> {
    tx.require(ADD)?;
    if let Some(done) = cases.repeated(tx, key, case, expected)? {
        return Ok(done);
    }
    let prior = cases.get(tx, case, None)?;
    same_version(prior.revision, expected)?;
    if prior.evidence.iter().any(|kept| kept.evidence_id == evidence.evidence_id) {
        return Err(Error::conflict(
            "EVIDENCE_ALREADY_KEPT",
            "Ese caso ya tiene guardadas estas mismas cifras.",
        ));
    }
    let request = request_hash(
        &format!("evidence:{case}"),
        &json!({"expected_revision": expected, "evidence_id": evidence.evidence_id}),
    );
    let mut draft = Draft::from(&prior);
    if draft.content.decision != Decision::default() {
        draft.content.decision = Decision::default();
        draft.reopened = Some("EVIDENCE_ADDED".into());
    }
    draft.keep(evidence);
    cases.append(tx, &prior, draft, key, &request)
}

fn same_preview(terms: &Terms, ready: &Ready, reviewed: &str) -> Result<()> {
    if ready.sha256() == reviewed {
        return Ok(());
    }
    Err(Error::conflict(
        terms.changed,
        "Los datos cambiaron después de tu revisión. Vuelve a ver la comparación antes de guardar.",
    ))
}

/// Seals a brief and refuses one that would not fit in a case.
pub fn seal(brief: Value, too_large: impl Fn() -> Error) -> Result<(Value, Digest)> {
    let (sealed, sha256) = traza_kit::canon::seal(brief, "sha256");
    if canonical(&sealed).len() > MAX_BYTES {
        return Err(too_large());
    }
    Ok((sealed, Digest::new(sha256).map_err(Error::internal)?))
}

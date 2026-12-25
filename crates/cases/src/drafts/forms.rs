//! Forms someone left half-written, kept inside the draft of what they were editing.
//!
//! The page sends what a form says while the person writes. The command that finally saves the
//! form forgets its text in the same transaction, because both carry the same key.

use std::collections::BTreeMap;

use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Map, Value, json};
use traza_db::{Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, Kind as Fault, List, Result, Rule, Str, rule,
};

use super::{Record, Save, Shape, Target, TargetKind};
use crate::work::Kind;

/// Where a form belongs: a case, or one that is about to be opened.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Place {
    Case(Identifier),
    New(Selection),
}

/// What a new case starts from. Choosing other companies is writing about something else.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    pub kind: Kind,
    #[serde(default)]
    pub candidate_ids: Vec<Identifier>,
    #[serde(default)]
    pub opportunity_case_id: Option<Identifier>,
    #[serde(default)]
    pub market_query: Str<0, 120>,
    #[serde(default)]
    pub market_family: Str<0, 80>,
}

/// One control as the person left it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Field {
    pub name: Str<1, 80>,
    pub value: String,
    /// The words beside the control.
    #[serde(default, deserialize_with = "clipped")]
    pub label: Str<0, 300>,
    /// The words of the option chosen, when its value is a code.
    #[serde(default, deserialize_with = "clipped")]
    pub shown: Str<0, 300>,
}

/// Words copied from the page are only for reading, so long ones are cut.
fn clipped<'de, D: Deserializer<'de>, const MAX: usize>(
    source: D,
) -> std::result::Result<Str<0, MAX>, D::Error> {
    Ok(Str::clip(String::deserialize(source)?))
}

/// A form as it was when its text was last kept.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Form {
    pub title: Str<1, 300>,
    /// Page that shows the form.
    pub page: Str<1, 2000>,
    /// Version the form was going to change, as the person saw it.
    pub revision: Option<i64>,
    /// Digest of the key the form will be sent with.
    pub mark: Digest,
    pub kept_at: At,
    pub fields: List<Field, 400>,
}

/// What a form says right now.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Written {
    pub place: Place,
    /// Tells this form from the others of the same place.
    pub name: Str<1, 300>,
    pub title: Str<1, 300>,
    pub page: Str<1, 2000>,
    pub revision: Option<i64>,
    pub key: String,
    /// The text this one replaces, when the form already had another.
    pub over: Option<Digest>,
    pub fields: List<Field, 400>,
}

/// A form whose text is no longer needed.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Forgotten {
    pub place: Place,
    pub name: Str<1, 300>,
    /// The text the person saw, so another one is never lost.
    pub mark: Digest,
}
traza_kit::unchecked!(Forgotten);

impl Check for Written {
    fn check(&self) -> std::result::Result<(), Rule> {
        let local = self.page.starts_with('/') && !self.page.starts_with("//");
        rule!(local && !self.page.contains(['\\', '#']), "DRAFT_ADDRESS_INVALID", "page");
        Ok(())
    }
}

impl Place {
    fn target(&self) -> Result<Target> {
        let (case_id, work_kind, selection_sha256) = match self {
            Self::Case(case) => (Some(case.clone()), None, None),
            Self::New(from) => (None, Some(from.kind), Some(crate::digest_of(from)?)),
        };
        let kind = if case_id.is_some() { TargetKind::CaseRevision } else { TargetKind::NewCase };
        Ok(Target { kind, form: Shape::Workflow, case_id, work_kind, selection_sha256 })
    }

    /// The name the draft is listed under.
    fn label(&self, tx: &Tx, fields: &[Field]) -> Result<Str<0, 300>> {
        let label = match self {
            Self::Case(case) => tx.value::<String>(
                "SELECT title FROM cases_case WHERE tenant_id = ? AND case_id = ?",
                (tx.tenant()?, case.as_str()),
            )?,
            Self::New(_) => fields
                .iter()
                .find(|field| field.name.as_str() == "titulo")
                .map(|field| field.value.clone()),
        };
        Ok(Str::clip(label.unwrap_or_default()))
    }
}

/// What the person asking left half-written in one place.
#[derive(Debug, Clone)]
pub struct Unfinished {
    pub place: Place,
    pub draft_id: String,
    pub forms: BTreeMap<String, Form>,
}

impl Unfinished {
    /// Empty for someone who cannot change cases, since they have no form to return to.
    pub fn of(tx: &Tx, place: Place) -> Result<Self> {
        let draft_id = place.target()?.draft_id();
        let found = if tx.can("case:write") { super::current(tx, &draft_id) } else { Ok(None) };
        let forms = match found {
            Ok(record) => record.as_ref().map(of_record).unwrap_or_default(),
            // A damaged draft must not keep anyone out of the case.
            Err(error) if error.kind() == Fault::Integrity => {
                tracing::error!(draft_id, %error, "draft unreadable");
                BTreeMap::new()
            }
            Err(error) => return Err(error),
        };
        Ok(Self { place, draft_id, forms })
    }
}

/// The forms inside a draft. Empty when another program wrote it in its own way.
pub fn of_record(record: &Record) -> BTreeMap<String, Form> {
    let forms = record.payload.get("content").and_then(|content| content.get("forms"));
    forms.and_then(|forms| BTreeMap::deserialize(forms).ok()).unwrap_or_default()
}

fn mark(key: &Key) -> Result<Digest> {
    crate::digest_of(&key.as_str())
}

fn another() -> Error {
    Error::conflict(
        "DRAFT_VERSION_CONFLICT",
        "Hay otro texto sin guardar en este formulario. Recupéralo o descártalo para que este también quede como borrador.",
    )
}

/// Whether the form with this key was already sent. Its last words may arrive after it.
fn sent(tx: &Tx, mark: &Digest) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM work_operation WHERE tenant_id = ?1 AND key_hash = ?2
         UNION ALL SELECT 1 FROM cases_case_note
            WHERE tenant_id = ?1 AND idempotency_key_hash = ?2
         UNION ALL SELECT 1 FROM identity_mapping_operation
            WHERE tenant_id = ?1 AND key_hash = ?2",
        (tx.tenant()?, mark.as_str()),
    )
}

/// Keeps what a form says, unless that would replace a text the person has not seen here.
pub fn keep(tx: &Tx, written: Written) -> Result<()> {
    super::enter(tx, "case:write")?;
    let mark = mark(&Key::new(written.key)?)?;
    if sent(tx, &mark)? {
        return Ok(());
    }
    let target = written.place.target()?;
    let prior = super::current(tx, &target.draft_id())?;
    let mut forms = prior.as_ref().map(of_record).unwrap_or_default();
    let stored = forms.get(written.name.as_str()).map(|form| &form.mark);
    if stored.is_some_and(|stored| *stored != mark && Some(stored) != written.over.as_ref()) {
        return Err(another());
    }
    let label = written.place.label(tx, &written.fields)?;
    let form = Form {
        title: written.title,
        page: written.page,
        revision: written.revision,
        mark,
        kept_at: tx.now(),
        fields: written.fields,
    };
    forms.insert(written.name.into_string(), form);

    let mut payload = match &prior {
        Some(prior) => prior.payload.clone(),
        None => Map::from_iter([("content".into(), json!({}))]),
    };
    payload.insert("title".into(), json!(label));
    if let Place::New(selection) = &written.place {
        payload.insert("selection".into(), json!(selection));
    }
    payload["content"]["forms"] = json!(forms);
    let base_revision = match &written.place {
        Place::Case(case) => Some(super::newest(tx, case)?),
        Place::New(_) => None,
    };
    let version = prior.as_ref().map_or(0, |prior| prior.version);
    let body = Save { target, expected_version: version, base_revision, payload };
    body.check()?;
    super::starting_point(tx, &body)?;
    super::store(tx, prior.as_ref(), body).map(|_| ())
}

/// Forgets one form. Asking twice is the same as asking once.
pub fn forget(tx: &Tx, asked: &Forgotten) -> Result<()> {
    super::enter(tx, "case:write")?;
    let Some(record) = super::current(tx, &asked.place.target()?.draft_id())? else {
        return Ok(());
    };
    let mut forms = of_record(&record);
    match forms.get(asked.name.as_str()) {
        None => return Ok(()),
        Some(form) if form.mark != asked.mark => return Err(another()),
        Some(_) => forms.remove(asked.name.as_str()),
    };
    rewrite(tx, &record, forms)
}

/// Forgets the form that was sent with `key`: what it said is saved now. Every command that
/// answers a long form calls it, inside the same transaction.
pub fn settle(tx: &Tx, key: &Key) -> Result<()> {
    let mark = mark(key)?;
    let drafts: Vec<String> = tx.values(
        "SELECT draft_id FROM workspace_draft
         WHERE tenant_id = ? AND principal_id = ? AND instr(payload_json, ?) > 0",
        (tx.tenant()?, tx.principal_id()?, mark.as_str()),
    )?;
    for id in drafts {
        let Some(record) = super::current(tx, &id)? else { continue };
        let mut forms = of_record(&record);
        let before = forms.len();
        forms.retain(|_, form| form.mark != mark);
        if forms.len() < before {
            rewrite(tx, &record, forms)?;
        }
    }
    Ok(())
}

/// Leaves only `forms` in a draft, or deletes it when nothing else is in it.
fn rewrite(tx: &Tx, record: &Record, forms: BTreeMap<String, Form>) -> Result<()> {
    let mut payload = record.payload.clone();
    if let Some(content) = payload.get_mut("content").and_then(Value::as_object_mut) {
        content.remove("forms");
        if forms.is_empty() && content.is_empty() {
            return super::remove(tx, record);
        }
        if !forms.is_empty() {
            content.insert("forms".into(), json!(forms));
        }
    }
    let body = Save {
        target: record.target.clone(),
        expected_version: record.version,
        base_revision: record.base_revision,
        payload,
    };
    super::store(tx, Some(record), body).map(|_| ())
}

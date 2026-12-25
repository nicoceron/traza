//! Companies and public bodies as one list, and the contracts that join them.
//!
//! An entity is what the sources say under one exact number. A name finds entities and never
//! joins two of them. Nobody has reviewed any of this, and every record says so.

mod api;
mod bodies;
mod find;
mod links;

use std::collections::{BTreeMap, BTreeSet};

use chrono::NaiveDate;
use serde::Serialize;
use serde_json::{Value, json};
use traza_kit::{At, Error, Kind as Fault, Result, digest, text::words};
use traza_net::Lake;
use traza_source::capability;
use traza_web::App;

pub(crate) use api::routes;
pub use find::{Wanted, find};
pub use links::{Direction, Links, Relationship, links};

use self::bodies::{Body, bodies_of};
use crate::companies::{Company, Directory, describe_many, known, name_of, search::masked};

/// What tells an entity from the others.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub enum Key {
    /// Tax number of a company.
    Company(String),
    /// Account of a public body in SECOP II.
    Body(String),
}

/// Where a statement comes from.
#[derive(Debug, Clone, Serialize)]
pub struct Proof {
    evidence_id: String,
    evidence_type: &'static str,
    label: String,
    object_id: String,
    access_class: &'static str,
    as_of: At,
    source_revision_id: String,
    uri: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct Identifier {
    scheme: &'static str,
    value_masked: String,
    /// The number is well formed and the source gives it as its own.
    verified: bool,
    evidence: Vec<Proof>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Fact {
    fact_id: String,
    fact_type: &'static str,
    value: Value,
    valid_from: Option<NaiveDate>,
    valid_to: Option<NaiveDate>,
    assertion_type: &'static str,
    evidence: Vec<Proof>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Summary {
    pub entity_id: String,
    entity_type: &'static str,
    pub preferred_name: String,
    status: &'static str,
    identifiers: Vec<Identifier>,
    evidence: Vec<Proof>,
    updated_at: At,
}

#[derive(Debug, Clone, Serialize)]
pub struct Entity {
    #[serde(flatten)]
    pub summary: Summary,
    names: Vec<String>,
    facts: Vec<Fact>,
    source_asset_ids: BTreeSet<String>,
    warnings: Vec<String>,
}

const COMPANY: &str = "legal_entity";
const BODY: &str = "public_body";
/// Every record is what a source says. None has been reviewed by a person.
const STATUS: &str = "under_review";
const UNREVIEWED: &str = "SOURCE_ASSERTED_UNREVIEWED";
/// Start of the identifier of a public body, before its account.
const BODY_ID: &str = "public-body-";
const TAX_NUMBER: &str = "NIT_CO";
const BODY_ACCOUNT: &str = "SECOP_ENTITY_CODE";

/// Rows that one answer may need. Beyond them it is refused, because it could not say what
/// it leaves out.
const ROWS: u32 = 1_000;

fn unknown() -> Error {
    Error::missing("ENTITY_NOT_FOUND", "Esa empresa o entidad no aparece en las fuentes de Traza.")
}

fn too_many() -> Error {
    Error::too_large(
        "ENTITY_READ_ROW_LIMIT_EXCEEDED",
        "Hay más de mil registros que cumplen eso. Pide algo más preciso.",
    )
}

impl Key {
    /// Reads the identifier of an entity.
    pub async fn read(app: &App, id: &str) -> Result<Self> {
        if let Some(code) = id.strip_prefix(BODY_ID) {
            let account =
                (1..=18).contains(&code.len()) && code.bytes().all(|b| b.is_ascii_digit());
            return account.then(|| Self::Body(code.to_owned())).ok_or_else(unknown);
        }
        match known::recognise(app, id).await {
            Ok(company) => Ok(Self::Company(company.nit)),
            Err(error) if matches!(error.kind(), Fault::NotFound | Fault::Invalid) => {
                Err(unknown())
            }
            Err(error) => Err(error),
        }
    }
}

/// One entity with everything the sources say about it.
pub async fn entity(app: &App, key: &Key) -> Result<Entity> {
    entities(app, std::slice::from_ref(key)).await?.remove(key).ok_or_else(unknown)
}

/// Several entities at once. The ones that no source describes are missing.
pub async fn entities(app: &App, keys: &[Key]) -> Result<BTreeMap<Key, Entity>> {
    let mut nits = Vec::new();
    let mut codes = Vec::new();
    for key in keys {
        match key {
            Key::Company(nit) => nits.push(nit.clone()),
            Key::Body(code) => codes.push(code.clone()),
        }
    }
    let mut out = BTreeMap::new();
    if !nits.is_empty() {
        capability::require(app, capability::DIRECTORY)?;
        let found = describe_many(app, &nits, Directory::ALL).await?;
        capability::require(app, capability::DIRECTORY)?;
        let missing: Vec<Directory> =
            found.failures.iter().map(|(directory, _)| *directory).collect();
        for (nit, descriptions) in &found.companies {
            if let Some(entity) = Entity::company(descriptions, &missing) {
                out.insert(Key::Company(nit.clone()), entity);
            }
        }
        // Not being able to ask is different from not finding.
        if out.len() < nits.len()
            && let Some((_, error)) = found.failures.into_iter().next()
        {
            return Err(error);
        }
    }
    if !codes.is_empty() {
        capability::require(app, capability::BUYERS)?;
        let found = bodies_of(app.get::<Lake>(), &codes).await?;
        capability::require(app, capability::BUYERS)?;
        out.extend(found.iter().map(|body| (Key::Body(body.code.clone()), Entity::body(body))));
    }
    Ok(out)
}

impl Proof {
    /// `about` tells the row apart inside its table, and `object` is what the row proves.
    fn new(table: &Table, about: &str, object: impl Into<String>, label: String) -> Self {
        let id = digest(&[table.asset.as_str(), table.version.as_str(), about]);
        Self {
            evidence_id: format!("evidence-{}", &id[..32]),
            evidence_type: "source_revision",
            label,
            object_id: object.into(),
            access_class: "PUBLIC",
            as_of: table.read_at,
            source_revision_id: table.version.clone(),
            uri: table.page.clone(),
        }
    }
}

/// The version of a public table that some rows came from.
struct Table {
    /// The table with the portal that publishes it.
    asset: String,
    version: String,
    page: String,
    read_at: At,
}

/// A fact as a source gives it, with the year it is about when the source has one.
type Said = (&'static str, Value, Option<i32>);

fn fact(entity: &str, (fact_type, value, year): Said, proof: &Proof) -> Fact {
    let day = |month, day| year.and_then(|year| NaiveDate::from_ymd_opt(year, month, day));
    let (valid_from, valid_to) = (day(1, 1), day(12, 31));
    let id = digest(&json!([entity, fact_type, value, valid_from, valid_to, proof.evidence_id]));
    Fact {
        fact_id: format!("fact-{}", &id[..32]),
        fact_type,
        value,
        valid_from,
        valid_to,
        assertion_type: "SOURCE",
        evidence: vec![proof.clone()],
    }
}

impl Entity {
    /// A company, from all its descriptions with the main one first.
    fn company(descriptions: &[Company], unread: &[Directory]) -> Option<Self> {
        let main = descriptions.first()?;
        let id = main.candidate_id.clone();
        let mut evidence = Vec::new();
        let mut facts = Vec::new();
        for company in descriptions {
            let table = Table {
                asset: company.directory.to_string(),
                version: company.revision.clone(),
                page: company.directory.page(),
                read_at: company.observed_at,
            };
            let label = company.directory.label().to_owned();
            let proof = Proof::new(&table, &company.candidate_id, &id, label);
            facts.extend(said(company).into_iter().map(|said| fact(&id, said, &proof)));
            evidence.push(proof);
        }
        let identifiers = vec![Identifier {
            scheme: TAX_NUMBER,
            value_masked: masked(&main.nit),
            verified: true,
            evidence: evidence.clone(),
        }];
        let unread = unread.iter().map(|directory| format!("SOURCE_NOT_READ:{directory}"));
        Some(Self {
            names: names(descriptions.iter().map(|company| company.name.as_str())),
            source_asset_ids: descriptions.iter().map(|item| item.directory.to_string()).collect(),
            facts,
            warnings: std::iter::once(UNREVIEWED.to_owned()).chain(unread).collect(),
            summary: Summary {
                entity_id: id,
                entity_type: COMPANY,
                preferred_name: name_of(descriptions).unwrap_or(&main.name).to_owned(),
                status: STATUS,
                identifiers,
                evidence,
                updated_at: descriptions.iter().map(|item| item.observed_at).max()?,
            },
        })
    }

    /// A public body, from the contracts that name it as the buyer.
    fn body(body: &Body) -> Self {
        let id = format!("{BODY_ID}{}", body.code);
        let label = "SECOP II, contratos en los que es la entidad compradora".to_owned();
        let evidence = vec![Proof::new(&body.table, &body.code, &id, label)];
        let place = [("domicile_city", &body.city), ("domicile_department", &body.department)];
        let place =
            place.into_iter().filter_map(|(kind, text)| Some((kind, json!(text.as_ref()?))));
        let said = std::iter::once(("source_role", json!("contracting_entity"))).chain(place);
        let number = body.nit.as_ref().map(|nit| (TAX_NUMBER, nit));
        let numbers = number.into_iter().chain([(BODY_ACCOUNT, &body.code)]);
        Self {
            names: names(body.names.iter().map(String::as_str)),
            facts: said.map(|(kind, value)| fact(&id, (kind, value, None), &evidence[0])).collect(),
            source_asset_ids: BTreeSet::from([body.table.asset.clone()]),
            warnings: vec![UNREVIEWED.to_owned()],
            summary: Summary {
                entity_type: BODY,
                preferred_name: body.names.first().cloned().unwrap_or_default(),
                status: STATUS,
                identifiers: numbers
                    .map(|(scheme, value)| Identifier {
                        scheme,
                        value_masked: masked(value),
                        verified: true,
                        evidence: evidence.clone(),
                    })
                    .collect(),
                updated_at: body.table.read_at,
                evidence,
                entity_id: id,
            },
        }
    }
}

/// Every different name in alphabetical order.
fn names<'a>(names: impl Iterator<Item = &'a str>) -> Vec<String> {
    let names: BTreeSet<(String, &str)> = names.map(|name| (words(name).join(" "), name)).collect();
    names.into_iter().map(|(_, name)| name.to_owned()).collect()
}

/// What a directory says about a company beyond its name and number. The balance sheets of
/// Supersociedades are left out, because nobody has confirmed the unit of their figures.
fn said(company: &Company) -> Vec<Said> {
    let profile = &company.profile;
    let text = |value: &Option<String>| value.as_ref().map(|value| json!(value));
    let last = company.years.last().copied();
    let rows = match company.directory {
        Directory::Registry => vec![
            ("ciiu", text(&profile.activity)),
            ("legal_form", text(&profile.legal_form)),
            ("registration_status", text(&profile.status)),
            ("registered_on", profile.registered_on.map(|day| json!(day))),
            ("last_renewed_year", profile.renewed.map(|year| json!(year))),
            ("chamber_of_commerce", text(&profile.chamber)),
        ],
        Directory::Suppliers => vec![
            ("source_role", Some(json!("procurement_provider_registry"))),
            ("domicile_city", text(&profile.city)),
            ("domicile_department", text(&profile.department)),
            ("provider_account_status", text(&profile.status)),
            ("provider_since", profile.registered_on.map(|day| json!(day))),
            ("several_companies_together", profile.group.then_some(Value::Bool(true))),
        ],
        Directory::Largest => vec![
            ("ciiu", text(&profile.activity)),
            ("domicile_city", text(&profile.city)),
            ("domicile_department", text(&profile.department)),
        ],
    };
    let rows = rows.into_iter().filter_map(|(kind, value)| Some((kind, value?, last)));
    let years = company.years.iter().map(|year| ("financial_year", json!(year), Some(*year)));
    rows.chain(years).collect()
}

//! One result of a step, kept as it was when it was read. It says where it came from, and its
//! digest never changes.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use traza_kit::{At, Error, Result, canon, choice, digest, sha256, text::excerpt};
use traza_territory::{places::Place, recipes};

use crate::capability::{BUYER_OF_RECORD, Capability};

/// Said by every result read from made-up data.
pub const SAMPLE: &str = "Son datos de ejemplo, inventados.";
/// Largest result that is kept, in bytes.
pub const MAX_BYTES: usize = 16_384;

choice! {
    pub enum Kind {
        DirectorySearch = "directory_search" => "Búsqueda en directorios",
        Candidate = "directory_candidate" => "Empresa",
        ListCheck = "screening_check" => "Lista consultada",
        ListRecord = "screening_candidate" => "Registro de una lista",
        PurchaseSearch = "procurement_search" => "Búsqueda en SECOP II",
        Purchase = "procurement_record" => "Compra pública",
        SectorRead = "aggregate_read" => "Consulta de un sector",
        Group = "aggregate_group" => "Total de un sector",
        Survey = "survey_brief" => "Encuestas leídas",
        Indicator = "survey_indicator" => "Cifra del DANE",
        Comparison = "comparison_row" => "Comparación",
        // The assistant also reads these.
        Table = "source_table" => "Fuente de datos",
        Note = "source_note" => "Nota sobre una fuente",
        Row = "query_row" => "Fila de una consulta",
        Case = "case_record" => "Dato del caso",
        Page = "document_text" => "Texto de un documento",
        Sum = "calculation" => "Cálculo",
    }
}

impl Kind {
    /// Whether it says what was asked, instead of something that was found.
    pub const fn is_reading(self) -> bool {
        matches!(
            self,
            Self::DirectorySearch | Self::PurchaseSearch | Self::SectorRead | Self::Survey
        )
    }
}

choice! {
    pub enum Processing {
        Original = "original_observation" => "Tal como lo publica la fuente",
        Calculated = "deterministic_calculation" => "Calculado con otros resultados",
    }
}

choice! {
    pub enum FactKind {
        Number = "number" => "Número",
        Text = "text" => "Texto",
        Date = "date" => "Fecha",
        Flag = "boolean" => "Sí o no",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Fact {
    pub field: String,
    pub label: String,
    pub kind: FactKind,
    /// A number is a plain decimal, so it has one form everywhere.
    pub value: Option<String>,
    pub unit: Option<String>,
}

impl Fact {
    fn new(field: &str, label: &str, kind: FactKind, value: Option<String>) -> Self {
        Self { field: field.into(), label: label.into(), kind, value, unit: None }
    }

    pub fn text(field: &str, label: &str, value: Option<impl AsRef<str>>) -> Self {
        let clean =
            |text: &str| excerpt(&text.split_whitespace().collect::<Vec<_>>().join(" "), 4_000);
        let value = value.map(|text| clean(text.as_ref())).filter(|text| !text.is_empty());
        Self::new(field, label, FactKind::Text, value)
    }

    pub fn number(field: &str, label: &str, value: Option<impl Into<Decimal>>, unit: &str) -> Self {
        let plain = |value: Decimal| value.round_dp(6).normalize().to_string();
        let mut fact =
            Self::new(field, label, FactKind::Number, value.map(|value| plain(value.into())));
        fact.unit = (!unit.is_empty()).then(|| unit.to_owned());
        fact
    }

    pub fn flag(field: &str, label: &str, value: bool) -> Self {
        Self::new(field, label, FactKind::Flag, Some(value.to_string()))
    }

    pub fn date(field: &str, label: &str, value: Option<NaiveDate>) -> Self {
        Self::new(field, label, FactKind::Date, value.map(|day| day.to_string()))
    }

    pub fn decimal(&self) -> Option<Decimal> {
        self.value.as_ref().filter(|_| self.kind == FactKind::Number)?.parse().ok()
    }
}

choice! {
    pub enum EntityKind {
        Company = "organization" => "Empresa",
        Buyer = "public_buyer" => "Entidad que compra",
        Listed = "sanctions_listing" => "Registro de una lista",
    }
}

/// Whom a result is about.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Entity {
    pub kind: EntityKind,
    pub label: String,
    pub key: String,
    #[serde(default)]
    pub identifier: Option<String>,
    #[serde(default)]
    pub identifier_scheme: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Geography {
    pub scheme: String,
    pub level: String,
    pub code: String,
    pub name: String,
    pub basis: String,
}

impl Geography {
    pub fn department(place: &Place, basis: &str) -> Self {
        let department = place.department();
        Self {
            scheme: "DIVIPOLA".into(),
            level: "department".into(),
            code: department.code.into(),
            name: recipes::department_name(department).into(),
            basis: basis.into(),
        }
    }
}

/// Something the source says about two things. Nothing else is ever drawn as a relation.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Relation {
    pub relation_type: String,
    pub source_key: String,
    pub source_label: String,
    pub target_key: String,
    pub target_label: String,
}

impl Relation {
    pub fn buyer(buyer: &Entity, record_key: &str, record: &str) -> Self {
        Self {
            relation_type: BUYER_OF_RECORD.into(),
            source_key: buyer.key.clone(),
            source_label: buyer.label.clone(),
            target_key: record_key.chars().take(300).collect(),
            target_label: record.into(),
        }
    }

    pub fn key(&self) -> String {
        format!("{}:{}->{}", self.relation_type, self.source_key, self.target_key)
    }
}

/// Where a result can be found again.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Locator {
    pub source_id: String,
    pub source_url: Option<String>,
    pub source_revision: String,
    pub retrieved_at: At,
    pub record: String,
    #[serde(default)]
    pub content_sha256: Option<String>,
    #[serde(default)]
    pub query_sha256: Option<String>,
}

impl Locator {
    pub fn new(source: impl Into<String>, revision: &str, at: At, record: &str) -> Self {
        let revision = excerpt(revision.trim(), 300);
        Self {
            source_id: source.into(),
            source_url: None,
            source_revision: if revision.is_empty() { "sin-version".into() } else { revision },
            retrieved_at: at,
            record: if record.chars().count() <= 300 {
                record.into()
            } else {
                format!("sha256:{}", sha256(record))
            },
            content_sha256: None,
            query_sha256: None,
        }
    }

    pub fn url(mut self, url: impl Into<String>) -> Self {
        self.source_url = Some(url.into()).filter(|url| official(url));
        self
    }

    pub fn content(mut self, value: &impl Serialize) -> Self {
        self.content_sha256 = Some(digest(value));
        self
    }
}

/// Sites that publish what the steps read. A link to any other place is not kept.
const SITES: [&str; 12] = [
    "www.datos.gov.co",
    "community.secop.gov.co",
    "www.colombiacompra.gov.co",
    "www.dane.gov.co",
    "sanctionssearch.ofac.treas.gov",
    "sanctionslistservice.ofac.treas.gov",
    "scsanctions.un.org",
    "main.un.org",
    "www.sanctionsmap.eu",
    "webgate.ec.europa.eu",
    "www.worldbank.org",
    "apigwext.worldbank.org",
];

fn official(address: &str) -> bool {
    address.len() <= 2_000
        && url::Url::parse(address).is_ok_and(|url| {
            url.scheme() == "https"
                && url.username().is_empty()
                && url.password().is_none()
                && url.port().is_none()
                && url.host_str().is_some_and(|host| SITES.contains(&host))
        })
}

/// What a step found, before it belongs to a run.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Draft {
    pub kind: Kind,
    pub processing: Processing,
    pub label: String,
    #[serde(default)]
    pub entity: Option<Entity>,
    #[serde(default)]
    pub facts: Vec<Fact>,
    #[serde(default)]
    pub geography: Option<Geography>,
    #[serde(default)]
    pub period: Option<String>,
    #[serde(default)]
    pub event_date: Option<NaiveDate>,
    #[serde(default)]
    pub relation: Option<Relation>,
    pub locator: Locator,
    #[serde(default)]
    pub derived_from: Vec<String>,
    #[serde(default)]
    pub limitations: Vec<String>,
}

impl Draft {
    pub fn new(kind: Kind, label: &str, locator: Locator) -> Self {
        let label = label.split_whitespace().collect::<Vec<_>>().join(" ");
        Self {
            kind,
            processing: Processing::Original,
            label: if label.is_empty() { "Sin nombre".into() } else { excerpt(&label, 500) },
            entity: None,
            facts: Vec::new(),
            geography: None,
            period: None,
            event_date: None,
            relation: None,
            locator,
            derived_from: Vec::new(),
            limitations: Vec::new(),
        }
    }

    pub fn facts(mut self, facts: impl IntoIterator<Item = Fact>) -> Self {
        self.facts = facts.into_iter().take(30).collect();
        self
    }

    pub fn limits<T: AsRef<str>>(mut self, limits: impl IntoIterator<Item = T>) -> Self {
        let clean = limits.into_iter().map(|limit| excerpt(limit.as_ref().trim(), 500));
        self.limitations = clean.filter(|limit| !limit.is_empty()).take(9).collect();
        self
    }

    /// Says that it was read from made-up data.
    pub fn sample(mut self, sample: bool) -> Self {
        if sample && !self.is_sample() {
            self.limitations.push(SAMPLE.into());
        }
        self
    }

    pub fn is_sample(&self) -> bool {
        self.limitations.iter().any(|limit| limit == SAMPLE)
    }

    /// Whether it is real when it does not say that it is made up. The figures of DANE and the
    /// catalogue are the same everywhere, what a team writes is of nobody else, and a list that
    /// nobody could read says nothing.
    fn published(&self) -> bool {
        matches!(
            self.kind,
            Kind::DirectorySearch
                | Kind::Candidate
                | Kind::ListCheck
                | Kind::ListRecord
                | Kind::PurchaseSearch
                | Kind::Purchase
                | Kind::SectorRead
                | Kind::Group
                | Kind::Row
        ) && !self.is_sample()
            && self.value("status") != Some("unavailable")
    }

    pub fn fact(&self, field: &str) -> Option<&Fact> {
        self.facts.iter().find(|fact| fact.field == field)
    }

    /// The value of a fact, when the source gave it.
    pub fn value(&self, field: &str) -> Option<&str> {
        self.fact(field)?.value.as_deref()
    }

    pub fn number(&self, field: &str) -> Option<Decimal> {
        self.fact(field)?.decimal()
    }
}

/// Whether some results are made up and others are not. They are never kept together.
pub fn mixed<'a>(all: impl IntoIterator<Item = &'a Draft>) -> bool {
    let (mut invented, mut published) = (false, false);
    for draft in all {
        invented |= draft.is_sample();
        published |= draft.published();
    }
    invented && published
}

/// A result as a run keeps it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Observation {
    pub schema_version: String,
    pub observation_id: String,
    pub tenant_id: String,
    pub investigation_id: String,
    pub run_id: String,
    pub step_id: String,
    pub capability_id: Capability,
    pub generation: i64,
    pub ordinal: usize,
    pub observed_at: At,
    #[serde(flatten)]
    pub draft: Draft,
    pub sha256: String,
}

impl std::ops::Deref for Observation {
    type Target = Draft;

    fn deref(&self) -> &Draft {
        &self.draft
    }
}

/// The step of a run that keeps some results.
pub struct Owner<'a> {
    pub tenant: &'a str,
    pub investigation: &'a str,
    pub run: &'a str,
    pub step: &'a str,
    pub capability: Capability,
    /// Times that somebody asked for the step again.
    pub generation: i64,
}

impl Observation {
    /// Seals a result for the step that found it. The second value is what is stored.
    pub fn seal(draft: Draft, owner: &Owner, ordinal: usize, at: At) -> Result<(Self, String)> {
        let id = digest(&(owner.run, owner.step, owner.generation, ordinal));
        let mut value = Self {
            schema_version: "investigation-observation/1".into(),
            observation_id: format!("obs-{}", &id[..40]),
            tenant_id: owner.tenant.into(),
            investigation_id: owner.investigation.into(),
            run_id: owner.run.into(),
            step_id: owner.step.into(),
            capability_id: owner.capability,
            generation: owner.generation,
            ordinal,
            observed_at: at,
            draft,
            sha256: String::new(),
        };
        let (stored, sha) = canon::seal(serde_json::to_value(&value)?, "sha256");
        value.sha256 = sha;
        Ok((value, stored.to_string()))
    }

    /// Reads a stored result, unless somebody changed it.
    pub fn open(stored: &str, sha: &str) -> Result<Self> {
        let broken = |_| {
            Error::integrity(
                "INVESTIGATION_OBSERVATION_INTEGRITY_INVALID",
                "Un resultado guardado no coincide con su sello. No se muestra.",
            )
        };
        canon::verify_sealed(stored, "sha256", sha).map_err(broken)?;
        serde_json::from_str(stored).map_err(|error| broken(error.into()))
    }
}

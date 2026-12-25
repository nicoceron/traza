//! The DANE release of 4 September 2026: production, population, poverty, prices and work.
//! Rows keep the exact text of the release, so saved evidence is what was published.

use std::{
    collections::{BTreeMap, BTreeSet},
    str::FromStr as _,
    sync::{LazyLock, OnceLock},
};

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::Deserialize;
use serde_json::{Map, Value, value::RawValue};
use traza_kit::{choice, sha256};

use crate::{
    data,
    places::{Level, Place},
};

pub const PROVIDER: &str = "dane-decision-backbone-2026-09-04-v2";

choice! {
    /// Whom the rows of a table describe.
    pub enum Scope {
        Department = "department" => "Departamento",
        Municipality = "municipality" => "Municipio",
        National = "national" => "Colombia",
    }
}

type Members<'a> = BTreeMap<&'a str, &'a RawValue>;

#[derive(Deserialize)]
struct File<'a> {
    #[serde(borrow)]
    departments: Members<'a>,
    #[serde(borrow)]
    municipalities: Members<'a>,
    #[serde(borrow)]
    national: &'a RawValue,
    #[serde(borrow)]
    metric_definitions: Vec<&'a RawValue>,
    sources: BTreeMap<String, Source>,
}

/// The publication a table was taken from.
#[derive(Debug, Clone, Deserialize)]
pub struct Source {
    pub title: String,
    pub url: String,
    pub retrieved_on: NaiveDate,
    pub body_sha256: String,
    pub source_revision_id: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Definition {
    metric_version_id: String,
    data_path: Vec<String>,
    pub scope: Scope,
    pub source_keys: Vec<String>,
    pub warnings: Vec<String>,
    pub columns: Vec<ColumnNote>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ColumnNote {
    pub name: String,
    pub logical_type: String,
    pub description: String,
    #[serde(default)]
    pub nullable: bool,
}

#[derive(Debug, Deserialize)]
struct Meaning {
    metric_version_id: String,
    statistical_scope: String,
    fields: Vec<MeaningField>,
}

#[derive(Debug, Deserialize)]
struct MeaningField {
    source: String,
    unit: Option<String>,
    nullable: bool,
    measure_identity: Option<String>,
}

/// A column that can be compared or drawn.
#[derive(Debug, Clone)]
pub struct Measure {
    pub field: String,
    pub unit: String,
    pub nullable: bool,
}

/// How the rows of a table are told apart and what may be done with them.
struct Shape {
    id: &'static str,
    label: &'static str,
    context: bool,
    period: &'static str,
    dimension: Option<(&'static str, &'static str)>,
    basis: &'static [&'static str],
}

impl Shape {
    const fn new(id: &'static str, label: &'static str) -> Self {
        Self { id, label, context: false, period: "period", dimension: None, basis: &[] }
    }
    const fn context(mut self) -> Self {
        self.context = true;
        self
    }
    const fn by(mut self, value: &'static str, label: &'static str) -> Self {
        self.dimension = Some((value, label));
        self
    }
}

pub const GDP: &str = "profile-dane-department-gdp-v2";
pub const ACTIVITY: &str = "profile-dane-department-gdp-activity-v1";
pub const POPULATION: &str = "profile-dane-department-population-v2";
pub const BUSINESSES: &str = "profile-dane-department-cenu-v2";
pub const POVERTY: &str = "profile-dane-department-poverty-v1";
pub const CAPITAL_PRICES: &str = "profile-dane-department-capital-ipc-v1";
pub const VALUE_ADDED: &str = "profile-dane-municipality-value-added-v1";
pub const CITY_PRICES: &str = "profile-dane-municipality-ipc-v1";
pub const WORK: &str = "profile-dane-national-geih-comparator-v2";
pub const PRICES: &str = "profile-dane-national-ipc-series-v1";
pub const PRICES_NOW: &str = "profile-dane-national-ipc-snapshot-v1";
pub const PRICES_BY_DIVISION: &str = "profile-dane-national-ipc-divisions-v1";
pub const WHOLESALE: &str = "profile-dane-national-sipsa-pulse-v2";

/// The thirteen reviewed tables, in the order of saved evidence. Labels are part of its digest.
const SHAPES: [Shape; 13] = [
    Shape::new(GDP, "PIB departamental"),
    Shape::new(ACTIVITY, "Valor agregado por actividad departamental")
        .by("activity_code", "activity_name"),
    Shape::new(POPULATION, "Proyecciones departamentales de población"),
    Shape {
        basis: &["population_denominator_period", "period_basis"],
        ..Shape::new(BUSINESSES, "Unidades económicas CENU 2024")
    },
    Shape::new(POVERTY, "Pobreza e ingreso departamental publicado"),
    Shape::new(CAPITAL_PRICES, "IPC de la ciudad capital: contexto municipal").context(),
    Shape::new(VALUE_ADDED, "Valor agregado municipal, distinto del PIB"),
    Shape::new(CITY_PRICES, "IPC de la ciudad publicada"),
    Shape::new(WORK, "Mercado laboral GEIH: contexto nacional").context(),
    Shape::new(PRICES, "Variación mensual IPC: contexto nacional").context(),
    Shape::new(PRICES_NOW, "IPC nacional: ventanas publicadas").context(),
    Shape::new(PRICES_BY_DIVISION, "IPC por división de gasto: contexto nacional")
        .context()
        .by("division", "division"),
    Shape {
        period: "latest_period",
        ..Shape::new(WHOLESALE, "SIPSA: señales seleccionadas de mercados coincidentes")
            .context()
            .by("product", "product")
    },
];

/// One table of the release with its reviewed meaning.
pub struct Table {
    pub id: &'static str,
    pub label: &'static str,
    /// Shown beside a place but never subtracted, ranked or attributed to it.
    pub context: bool,
    /// Column with the period of each row.
    period: &'static str,
    /// Column that tells the rows of one period apart, and the column that names it.
    pub dimension: Option<(&'static str, &'static str)>,
    /// Columns that must agree before two rows can be subtracted.
    pub basis: &'static [&'static str],
    pub definition: Definition,
    pub definition_text: &'static str,
    pub meaning_text: &'static str,
    pub statistical_scope: String,
    pub measures: Vec<Measure>,
    universe: OnceLock<Universe>,
}

/// Every period and dimension the table covers in any place.
#[derive(Default)]
struct Universe {
    keys: BTreeSet<RowKey>,
    labels: BTreeMap<String, String>,
}

pub type RowKey = (String, Option<String>);

/// One published row.
#[derive(Debug, Clone)]
pub struct Row {
    pub text: &'static RawValue,
    values: Map<String, Value>,
}

impl Row {
    fn new(text: &'static RawValue) -> Self {
        Self { text, values: serde_json::from_str(text.get()).unwrap_or_default() }
    }

    pub fn get(&self, name: &str) -> Option<&Value> {
        self.values.get(name)
    }

    pub fn word(&self, name: &str) -> &str {
        self.values.get(name).and_then(Value::as_str).unwrap_or_default()
    }

    /// The number exactly as published. `None` when the source left it out.
    pub fn number(&self, name: &str) -> Option<Decimal> {
        match self.values.get(name)? {
            Value::Number(number) => Decimal::from_str(&number.to_string()).ok(),
            _ => None,
        }
    }
}

pub struct Release {
    departments: Members<'static>,
    municipalities: Members<'static>,
    national: &'static RawValue,
    pub sources: BTreeMap<String, Source>,
    pub tables: Vec<Table>,
    /// Digest of the published file, named by saved evidence.
    pub sha256: String,
}

static TEXT: LazyLock<String> = LazyLock::new(|| data::gzip_text(data::DANE));
static MEANINGS: LazyLock<String> = LazyLock::new(|| data::text(data::MEANINGS));
static RELEASE: LazyLock<Release> = LazyLock::new(Release::open);

pub fn release() -> &'static Release {
    &RELEASE
}

/// One of the thirteen tables by its published identifier.
pub fn table(id: &str) -> Option<&'static Table> {
    RELEASE.tables.iter().find(|table| table.id == id)
}

impl Release {
    fn open() -> Self {
        let file: File<'static> = data::borrowed(&TEXT);
        let meanings: Vec<&'static RawValue> = data::borrowed(&MEANINGS);
        let tables = SHAPES
            .into_iter()
            .filter_map(|shape| {
                let (definition_text, definition) =
                    file.metric_definitions.iter().find_map(|text| {
                        let definition: Definition = serde_json::from_str(text.get()).ok()?;
                        (definition.metric_version_id == shape.id).then_some((text, definition))
                    })?;
                let (meaning_text, meaning) = meanings.iter().find_map(|text| {
                    let meaning: Meaning = serde_json::from_str(text.get()).ok()?;
                    (meaning.metric_version_id == shape.id).then_some((text, meaning))
                })?;
                Some(Table::new(shape, definition, definition_text, meaning, meaning_text))
            })
            .collect();
        Self {
            departments: file.departments,
            municipalities: file.municipalities,
            national: file.national,
            sources: file.sources,
            tables,
            sha256: sha256(data::DANE),
        }
    }

    /// What the release holds about a place, or about Colombia.
    fn root(&self, scope: Scope, code: &str) -> Option<&'static RawValue> {
        match scope {
            Scope::National => Some(self.national),
            Scope::Department => self.departments.get(code).copied(),
            Scope::Municipality => self.municipalities.get(code).copied(),
        }
    }
}

impl Table {
    fn new(
        shape: Shape,
        definition: Definition,
        definition_text: &'static RawValue,
        meaning: Meaning,
        meaning_text: &'static RawValue,
    ) -> Self {
        let measures = meaning.fields.into_iter().filter(|field| field.measure_identity.is_some());
        Self {
            id: shape.id,
            label: shape.label,
            context: shape.context,
            period: shape.period,
            dimension: shape.dimension,
            basis: shape.basis,
            definition,
            definition_text: definition_text.get(),
            meaning_text: meaning_text.get(),
            statistical_scope: meaning.statistical_scope,
            measures: measures
                .map(|field| Measure {
                    field: field.source,
                    unit: field.unit.unwrap_or_default(),
                    nullable: field.nullable,
                })
                .collect(),
            universe: OnceLock::new(),
        }
    }

    pub fn scope(&self) -> Scope {
        self.definition.scope
    }

    /// Whether the release publishes this table for places of a level.
    pub fn serves(&self, level: Level) -> bool {
        match self.scope() {
            Scope::National => true,
            Scope::Department => level == Level::Department,
            Scope::Municipality => level == Level::Municipality,
        }
    }

    pub fn measure(&self, field: &str) -> Option<&Measure> {
        self.measures.iter().find(|measure| measure.field == field)
    }

    /// The publications behind this table, most important first.
    pub fn sources(&self) -> impl Iterator<Item = (&str, &'static Source)> {
        self.definition
            .source_keys
            .iter()
            .filter_map(|key| Some((key.as_str(), RELEASE.sources.get(key)?)))
    }

    /// Published rows for a place up to a day, in source order. National tables answer the same
    /// for every place.
    pub fn rows(&self, place: &Place, until: Option<NaiveDate>) -> Vec<Row> {
        self.rows_of(RELEASE.root(self.scope(), place.code), until)
    }

    /// Rows of a national table.
    pub fn national(&self) -> Vec<Row> {
        self.rows_of((self.scope() == Scope::National).then_some(RELEASE.national), None)
    }

    fn rows_of(&self, root: Option<&'static RawValue>, until: Option<NaiveDate>) -> Vec<Row> {
        let Some(found) = inside(root, &self.definition.data_path) else { return Vec::new() };
        let texts: Vec<&'static RawValue> =
            serde_json::from_str(found.get()).unwrap_or_else(|_| vec![found]);
        let rows = texts.into_iter().map(Row::new);
        rows.filter(|row| within(self.period(row), until)).collect()
    }

    pub fn period<'r>(&self, row: &'r Row) -> &'r str {
        row.word(self.period)
    }

    pub fn key(&self, row: &Row) -> RowKey {
        (self.period(row).to_owned(), self.dimension.map(|(value, _)| row.word(value).to_owned()))
    }

    /// Every period the table covers in any place, in order.
    pub fn periods(&self, until: Option<NaiveDate>) -> Vec<String> {
        let mut periods: Vec<String> = self.keys(until).map(|(period, _)| period.clone()).collect();
        periods.dedup();
        periods
    }

    /// Every dimension the table covers in any place, with its name.
    pub fn dimensions(&self, until: Option<NaiveDate>) -> Vec<(String, String)> {
        let used: BTreeSet<&String> =
            self.keys(until).filter_map(|(_, dimension)| dimension.as_ref()).collect();
        let labels = &self.universe().labels;
        used.into_iter()
            .map(|value| (value.clone(), labels.get(value).unwrap_or(value).clone()))
            .collect()
    }

    fn keys(&self, until: Option<NaiveDate>) -> impl Iterator<Item = &RowKey> {
        self.universe().keys.iter().filter(move |(period, _)| within(period, until))
    }

    fn universe(&self) -> &Universe {
        self.universe.get_or_init(|| {
            let roots: Vec<&'static RawValue> = match self.scope() {
                Scope::National => vec![RELEASE.national],
                Scope::Department => RELEASE.departments.values().copied().collect(),
                Scope::Municipality => RELEASE.municipalities.values().copied().collect(),
            };
            let mut universe = Universe::default();
            for row in roots.into_iter().flat_map(|root| self.rows_of(Some(root), None)) {
                if let Some((value, label)) = self.dimension {
                    universe.labels.insert(row.word(value).into(), row.word(label).into());
                }
                universe.keys.insert(self.key(&row));
            }
            universe
        })
    }

    /// How the wholesale signals were computed, kept beside every copy of them. Empty for the
    /// other tables.
    pub fn method(&self) -> Map<String, Value> {
        if self.id != WHOLESALE {
            return Map::new();
        }
        let pulse = inside(Some(RELEASE.national), &self.definition.data_path[..1]);
        let mut method: Map<String, Value> =
            pulse.and_then(|pulse| serde_json::from_str(pulse.get()).ok()).unwrap_or_default();
        method.remove("signals");
        method
    }
}

fn inside(root: Option<&'static RawValue>, path: &[String]) -> Option<&'static RawValue> {
    path.iter().try_fold(root?, |at, part| {
        let members: Members<'static> = serde_json::from_str(at.get()).ok()?;
        members.get(part.as_str()).copied()
    })
}

/// Whether a year or month had started by a day.
fn within(period: &str, until: Option<NaiveDate>) -> bool {
    let Some(until) = until else { return true };
    let day = until.to_string();
    let length = period.len().min(day.len());
    length > 0 && period[..length] <= day[..length]
}

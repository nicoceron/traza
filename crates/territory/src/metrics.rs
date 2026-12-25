//! Named indicators that another program can ask for a place and a period. Three of them are
//! published by department in the DANE release and answer; the others say that they have no
//! reviewed source yet instead of giving an empty result.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use traza_kit::{At, Error, Limit, Page, Result, cursor_decode, digest, text::fold, unchecked};

use crate::{
    dane::{self, Row, Table},
    places::{self, Level},
    profile::{self, Hash, Proof},
};

/// First day any of these indicators may be asked for.
const SINCE: Option<NaiveDate> = NaiveDate::from_ymd_opt(2025, 1, 1);
const PLACE: [&str; 2] = ["geography", "period"];
const COMPANY: [&str; 3] = ["geography", "period", "entity"];

struct Indicator {
    code: &'static str,
    name: &'static str,
    description: &'static str,
    unit: &'static str,
    dimensions: &'static [&'static str],
    reading: Option<Reading>,
}

/// Where the figures of an indicator are in the DANE release.
struct Reading {
    table: &'static str,
    field: &'static str,
    /// What takes the published unit to the unit of the indicator.
    times: u32,
    /// Whether a figure adds up over its period or describes one moment of it.
    timing: &'static str,
    /// First year whose figures the DANE may still correct.
    provisional_since: Option<i32>,
    asset: &'static str,
}

const INDICATORS: [Indicator; 9] = [
    Indicator {
        code: "banrep_macro_series",
        name: "Series macroeconómicas BanRep",
        description: "Serie macroeconómica agregada del Banco de la República con semántica \
                      temporal explícita.",
        unit: "basis_points",
        dimensions: &PLACE,
        reading: None,
    },
    Indicator {
        code: "cenu_business_density",
        name: "Densidad empresarial CENU",
        description: "Densidad de establecimientos agregada por territorio y periodo observado.",
        unit: "businesses_per_1000",
        dimensions: &PLACE,
        reading: Some(Reading {
            table: dane::BUSINESSES,
            field: "business_units_per_1000_people",
            times: 1,
            timing: "stock",
            provisional_since: None,
            asset: "dane-cenu-public-rest",
        }),
    },
    Indicator {
        code: "departmental_gdp_activity",
        name: "PIB y actividad departamental",
        description: "Observaciones departamentales de PIB y actividad económica; no es un \
                      pronóstico causal.",
        unit: "COP_millions",
        dimensions: &PLACE,
        reading: Some(Reading {
            table: dane::GDP,
            field: "current_price_cop_billions",
            // The DANE publishes thousands of millions.
            times: 1_000,
            timing: "period",
            provisional_since: Some(2024),
            asset: "dane-departmental-gdp",
        }),
    },
    Indicator {
        code: "dian_trade",
        name: "Comercio exterior DIAN",
        description: "Valor agregado de importaciones o exportaciones por territorio y periodo \
                      publicado.",
        unit: "USD",
        dimensions: &PLACE,
        reading: None,
    },
    Indicator {
        code: "labor_geih_aggregates",
        name: "Mercado laboral GEIH agregado",
        description: "Indicadores agregados del mercado laboral GEIH; nunca expone microdatos \
                      individuales.",
        unit: "percent",
        dimensions: &PLACE,
        reading: None,
    },
    Indicator {
        code: "population_projections",
        name: "Proyecciones de población DANE",
        description: "Población territorial proyectada por DANE con geografía y periodo \
                      explícitos.",
        unit: "persons",
        dimensions: &PLACE,
        reading: Some(Reading {
            table: dane::POPULATION,
            field: "total_population",
            times: 1,
            timing: "stock",
            provisional_since: None,
            asset: "dane-population-projections",
        }),
    },
    Indicator {
        code: "secop_procurement_demand",
        name: "Demanda de contratación SECOP",
        description: "Agregados de demanda de contratación pública, sin exponer campos ni filas \
                      personales.",
        unit: "COP",
        dimensions: &PLACE,
        reading: None,
    },
    Indicator {
        code: "sipsa_price_availability_trends",
        name: "Precios y disponibilidad SIPSA",
        description: "Tendencias agregadas de precios mayoristas y disponibilidad; no contiene \
                      filas personales.",
        unit: "COP_per_kg",
        dimensions: &PLACE,
        reading: None,
    },
    Indicator {
        code: "supersociedades_company_financial_ratios",
        name: "Ratios financieros de Supersociedades",
        description: "Ratios financieros de entidades jurídicas identificadas, sujetos a \
                      revisión de identidad.",
        unit: "ratio",
        dimensions: &COMPANY,
        reading: None,
    },
];

/// Name, type and meaning of every column of a result, and whether it may be empty.
const COLUMNS: [(&str, &str, &str, bool); 17] = [
    ("domain", "string", "Stable analytical domain identifier.", false),
    ("metric_code", "string", "Source-defined indicator code.", false),
    ("geography_code", "string", "Resolved geography code.", false),
    ("geography_version_id", "string", "Pinned geography version.", false),
    ("period_start", "date", "Inclusive observation period start.", false),
    ("period_end", "date", "Inclusive observation period end.", false),
    ("period_semantics", "string", "Instant, period, cumulative, or stock.", false),
    ("entity_id", "string", "Optional entity identifier.", true),
    ("entity_type", "string", "Entity type when an entity dimension exists.", true),
    ("value", "float", "Normalized numeric observation.", true),
    ("unit", "string", "Explicit observation unit.", false),
    ("estimate_status", "string", "Final, provisional, available, or suppressed.", false),
    ("quality_status", "string", "Quality status of the source release.", false),
    ("source_asset_id", "string", "Source asset identifier.", false),
    ("source_revision_id", "string", "Pinned source revision.", false),
    ("evidence_id", "string", "Evidence reference identifier.", false),
    ("evidence_type", "string", "Evidence reference type.", false),
];

/// What `metrics.list` accepts.
#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Search {
    query: Option<String>,
    #[serde(default)]
    dimensions: Vec<String>,
    /// Every indicator has one version, so this leaves none out.
    #[serde(default = "yes")]
    current_only: bool,
    #[serde(default, skip_serializing)]
    limit: Limit<50, 100>,
    #[serde(skip_serializing)]
    cursor: Option<String>,
}
unchecked!(Search);

fn yes() -> bool {
    true
}

#[derive(Debug, Serialize)]
pub struct Definition {
    metric_code: &'static str,
    display_name: &'static str,
    description: &'static str,
    unit: &'static str,
    dimensions: &'static [&'static str],
    current_version_id: String,
    methodology_document_ids: [String; 1],
}

/// Body of `metrics.run`.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Run {
    #[serde(default)]
    as_of: Option<At>,
    #[serde(default)]
    parameters: Map<String, Value>,
}
unchecked!(Run);

#[derive(Debug, Serialize)]
pub struct Outcome {
    metric_version_id: String,
    query_execution_id: String,
    columns: Vec<Value>,
    rows: Vec<Value>,
    result_hash: Hash,
    evidence: Vec<Proof>,
    warnings: Vec<&'static str>,
}

/// The six things a run must say, so two results are never compared without knowing their
/// place, period, unit and source.
#[derive(Debug, Serialize, Deserialize)]
struct Parameters {
    geography_code: String,
    geography_version_id: String,
    period_end: NaiveDate,
    period_start: NaiveDate,
    source_revision_id: String,
    unit: String,
}

impl Indicator {
    fn version(&self) -> String {
        format!("metric-{}-v1", self.code.replace('_', "-"))
    }

    fn definition(&self) -> Definition {
        Definition {
            metric_code: self.code,
            display_name: self.name,
            description: self.description,
            unit: self.unit,
            dimensions: self.dimensions,
            current_version_id: self.version(),
            methodology_document_ids: [format!("methodology-{}-v1", self.code)],
        }
    }
}

pub fn search(request: &Search) -> Result<Page<Definition>> {
    let scope = format!("metrics:{}", digest(request));
    let after = cursor_decode(request.cursor.as_deref(), &scope)?;
    let after = after.and_then(|position| position.into_iter().next());
    let typed = fold(request.query.as_deref().unwrap_or_default().trim());
    let found = INDICATORS.iter().filter(|indicator| {
        let text = format!("{} {} {}", indicator.code, indicator.name, indicator.description);
        fold(&text).contains(&typed)
            && request.dimensions.iter().all(|name| indicator.dimensions.contains(&&**name))
            && after.as_deref().is_none_or(|after| indicator.code > after)
    });
    let rows = found.take(*request.limit + 1).map(Indicator::definition).collect();
    Ok(Page::from_rows(rows, *request.limit, &scope, |row| vec![row.metric_code.into()]))
}

pub fn run(version: &str, request: &Run) -> Result<Outcome> {
    let indicator = INDICATORS
        .iter()
        .find(|indicator| indicator.version() == version)
        .ok_or_else(|| Error::missing("METRIC_VERSION_NOT_FOUND", "Ese indicador no existe."))?;
    let unavailable = || {
        Error::policy(
            "METRIC_SOURCE_NOT_AVAILABLE",
            "Ese indicador todavía no tiene una fuente revisada, así que no hay cifras.",
        )
    };
    let reading = indicator.reading.as_ref().ok_or_else(unavailable)?;
    let table = dane::table(reading.table).ok_or_else(unavailable)?;
    if request.as_of.is_some_and(|at| Some(at.date_naive()) < SINCE) {
        return Err(Error::policy(
            "METRIC_VERSION_NOT_EFFECTIVE",
            "Ese indicador rige desde el 1 de enero de 2025.",
        ));
    }
    let asked = parameters(&request.parameters)?;
    if asked.geography_version_id != places::VERSION {
        return Err(Error::policy(
            "METRIC_GEOGRAPHY_NOT_COMPARABLE",
            "Las cifras usan otra versión de la división oficial. Pide la versión vigente.",
        ));
    }
    let proofs: Vec<Proof> = profile::proofs(table).collect();
    let source = proofs
        .iter()
        .find(|proof| proof.revision().as_ref() == Some(&asked.source_revision_id))
        .ok_or_else(|| {
            Error::unavailable(
                "METRIC_SOURCE_EVIDENCE_UNAVAILABLE",
                "Esa revisión de la fuente no está guardada. Pide la que trae el perfil del lugar.",
            )
        })?;
    // A figure in another unit is another figure, so nothing is converted.
    let place = places::get(&asked.geography_code)
        .filter(|place| place.level == Level::Department && asked.unit == indicator.unit)
        .filter(|place| place.code == asked.geography_code);
    let rows: Vec<Value> = place
        .into_iter()
        .flat_map(|place| table.rows(place, None))
        .filter_map(|row| reading.observation(indicator, table, &row, &asked, source))
        .collect();
    let hash = digest(&json!({
        "metric_version_id": version,
        "parameters": asked,
        "rows": rows,
    }));
    Ok(Outcome {
        metric_version_id: version.into(),
        query_execution_id: format!("metric-{}", &hash[..32]),
        columns: COLUMNS.iter().map(column).collect(),
        warnings: if rows.is_empty() {
            vec!["NOT_AVAILABLE_FOR_REQUESTED_COVERAGE"]
        } else {
            Vec::new()
        },
        rows,
        result_hash: Hash::new(hash),
        evidence: proofs,
    })
}

impl Reading {
    /// The figure of one year, when the whole year is inside the period asked for.
    fn observation(
        &self,
        indicator: &Indicator,
        table: &Table,
        row: &Row,
        asked: &Parameters,
        source: &Proof,
    ) -> Option<Value> {
        let year: i32 = table.period(row).parse().ok()?;
        let first = NaiveDate::from_ymd_opt(year, 1, 1)?;
        let last = NaiveDate::from_ymd_opt(year, 12, 31)?;
        if first < asked.period_start || last > asked.period_end {
            return None;
        }
        let value = row.number(self.field).map(|value| value * Decimal::from(self.times));
        Some(json!({
            "domain": indicator.code,
            "metric_code": self.field,
            "geography_code": asked.geography_code,
            "geography_version_id": places::VERSION,
            "period_start": first,
            "period_end": last,
            "period_semantics": self.timing,
            "entity_id": null,
            "entity_type": null,
            "value": value.and_then(|value| rust_decimal::prelude::ToPrimitive::to_f64(&value)),
            "unit": indicator.unit,
            "estimate_status": match self.provisional_since {
                Some(since) if year >= since => "provisional",
                Some(_) => "final",
                None => "available",
            },
            "quality_status": "pass",
            "source_asset_id": self.asset,
            "source_revision_id": source.source_revision_id,
            "evidence_id": source.evidence_id,
            "evidence_type": source.evidence_type,
        }))
    }
}

fn column((name, kind, description, nullable): &(&str, &str, &str, bool)) -> Value {
    json!({
        "accepted_values": null,
        "description": description,
        "logical_type": kind,
        "name": name,
        "nullable": nullable,
        "privacy_class": "PUBLIC",
        "source_field": null,
    })
}

/// Names in alphabetical order, the longest text each one takes and the punctuation it allows
/// after the first letter. `None` is a date.
const ACCEPTED: [(&str, Option<(usize, &str)>); 6] = [
    ("geography_code", Some((120, "_.:-"))),
    ("geography_version_id", Some((120, "_.:-"))),
    ("period_end", None),
    ("period_start", None),
    ("source_revision_id", Some((200, "_.:/+-"))),
    ("unit", Some((64, "_./%() -"))),
];

fn parameters(given: &Map<String, Value>) -> Result<Parameters> {
    if let Some(name) = given.keys().find(|name| ACCEPTED.iter().all(|(known, _)| known != name)) {
        return Err(refused("METRIC_PARAMETER_UNKNOWN", "Ese dato no se pide aquí.", name));
    }
    if let Some((name, _)) = ACCEPTED.iter().find(|(name, _)| !given.contains_key(*name)) {
        return Err(refused("METRIC_PARAMETER_REQUIRED", "Falta un dato para consultar.", name));
    }
    let mut texts = Map::new();
    for (name, shape) in &ACCEPTED {
        let Some(text) = given[*name].as_str() else {
            return Err(refused(
                "METRIC_PARAMETER_TYPE_INVALID",
                "Escribe este dato como texto.",
                name,
            ));
        };
        match shape {
            None if text.parse::<NaiveDate>().is_err() => {
                let message = "Escribe la fecha como 2025-01-31.";
                return Err(refused("METRIC_PARAMETER_FORMAT_INVALID", message, name));
            }
            Some((longest, _)) if text.chars().count() > *longest => {
                return Err(refused("METRIC_PARAMETER_LIMIT_EXCEEDED", "Es muy largo.", name));
            }
            Some((_, marks)) if !fits(text, marks) => {
                let message = "Tiene letras o signos que no se esperan.";
                return Err(refused("METRIC_PARAMETER_PATTERN_INVALID", message, name));
            }
            _ => texts.insert((*name).into(), text.into()),
        };
    }
    let given: Parameters = serde_json::from_value(Value::Object(texts))?;
    if given.period_start > given.period_end {
        let message = "El periodo empieza después de terminar.";
        return Err(refused("METRIC_PERIOD_INVALID", message, "period_start"));
    }
    Ok(given)
}

fn refused(code: &'static str, message: &'static str, name: &str) -> Error {
    Error::invalid(code, message).on(name)
}

fn fits(text: &str, marks: &str) -> bool {
    text.starts_with(|first: char| first.is_ascii_alphanumeric())
        && text.chars().all(|c| c.is_ascii_alphanumeric() || marks.contains(c))
}

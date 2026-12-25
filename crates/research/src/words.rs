//! How results read: the names of sources, and the figures and codes that the steps keep.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use traza_cases::buyer::Phase;
use traza_kit::{fmt, time};
use traza_market::{
    companies::Directory,
    lists::{self, Link},
};
use traza_territory::{digital::Status, recipes::Delivery};

use crate::{
    capability::Capability,
    observe::{Fact, FactKind},
    plan::Step,
};

/// A figure as every page writes it: whole when it is whole or long, else with one decimal.
pub fn figure(value: Decimal) -> String {
    let places = u32::from(!value.normalize().fract().is_zero() && value.abs() < 1_000.into());
    fmt::dec(value, places)
}

/// A figure with its unit, which the results write in the plural.
pub fn amount(value: Decimal, unit: &str) -> String {
    let one = value.normalize() == Decimal::ONE;
    let unit = if one { unit.strip_suffix('s').unwrap_or(unit) } else { unit };
    format!("{} {unit}", figure(value))
}

/// The value of a fact as people read it, or nothing when the source did not say it.
pub fn value(fact: &Fact) -> Option<String> {
    let raw = fact.value.as_deref()?;
    Some(match fact.kind {
        FactKind::Flag => if raw == "true" { "Sí" } else { "No" }.into(),
        FactKind::Date => day(raw).unwrap_or_else(|| raw.into()),
        FactKind::Text => {
            coded(&fact.field, raw).map(Into::into).or_else(|| day(raw)).unwrap_or(raw.into())
        }
        FactKind::Number => {
            let number = fact.decimal()?;
            match fact.unit.as_deref() {
                _ if fact.field.ends_with("year") => number.normalize().to_string(),
                Some("COP") => fmt::cop(number),
                Some(unit) => amount(number, unit),
                None => figure(number),
            }
        }
    })
}

/// The unit of a column, when it says more than its name. Pesos and percentages go with each
/// figure instead.
pub fn unit(fact: &Fact) -> Option<&str> {
    let unit = fact.unit.as_deref()?;
    let told = matches!(unit, "COP" | "%") || fact.label.to_lowercase().starts_with(unit);
    (!told).then_some(unit)
}

/// A value under the name of its column, which already says the unit.
pub fn bare(fact: &Fact) -> Option<String> {
    match fact.unit.as_deref() {
        Some(unit) if !matches!(unit, "COP" | "%") => fact.decimal().map(figure),
        _ => value(fact),
    }
}

/// `2025-03-14T00:00:00.000` as `14 mar 2025`.
fn day(raw: &str) -> Option<String> {
    let whole = raw.len() == 10 || raw.as_bytes().get(10) == Some(&b'T');
    let date = raw.get(..10).filter(|_| whole)?;
    NaiveDate::parse_from_str(date, "%Y-%m-%d").ok().map(time::date)
}

/// What a code of a step means.
fn coded(field: &str, code: &str) -> Option<&'static str> {
    match (field, code) {
        ("status", "matched") => Some("Hay registros por revisar"),
        ("status", "no_name_candidate") => Some("No aparece"),
        ("status", "partial") => Some("Se leyó una parte"),
        ("status", "unavailable") => Some("No se pudo leer"),
        ("status", other) => Status::parse(other).map(Status::label),
        ("match_method", "exact_nit") => Some("Tiene ese NIT"),
        ("match_method", "exact_name") => Some("Tiene ese nombre"),
        ("match_method", "token_prefix") => Some("Su nombre tiene esas palabras"),
        ("method", other) => Link::parse(other).map(Link::label),
        ("stage", other) => Phase::parse(other).map(Phase::label),
        ("cache_state" | "cache_status", other) => Delivery::parse(other).map(Delivery::label),
        ("check_digit_status", "source_declared_checksum_valid") => Some("Coincide con el NIT"),
        ("check_digit_status", _) => Some("El directorio no lo trae"),
        ("date_basis", "plan_year") => Some("El año del plan"),
        ("date_basis", "first_publication") => Some("La primera publicación"),
        ("date_basis", "signature") => Some("La firma del contrato"),
        _ => None,
    }
}

/// Facts about how something was read, not about what it says.
pub fn technical(field: &str) -> bool {
    matches!(
        field,
        "cache_state"
            | "cache_status"
            | "check_digit_status"
            | "date_basis"
            | "indicator_id"
            | "aliases_complete"
    ) || field.ends_with("_code")
}

/// A source by the name people know, and where they can open it.
pub fn source(id: &str) -> (String, Option<String>) {
    if let Some(table) = id.strip_prefix("socrata:") {
        return (table_name(table), Some(format!("/sources/{table}")));
    }
    if let Some(list) = lists::list(id) {
        return (list.name().into(), Some(list.page.into()));
    }
    if let Some(directory) = Directory::parse(id) {
        return (directory.label().into(), Some(directory.page()));
    }
    let name = match id {
        "dane-ecv" | "dane:905" => "DANE, Encuesta de Calidad de Vida",
        "dane-entic" | "dane:909" => "DANE, tecnología en los hogares",
        "dane-survey-briefs" => "DANE, encuestas de hogares",
        "company-directory" => "Directorios públicos de empresas",
        "investigation-observations" | "traza-sum" => "Calculado con otros resultados",
        "traza-catalogue" => "Catálogo de fuentes de Traza",
        "traza-query" => "Tablas del Estado guardadas en Traza",
        "traza-case" => "El caso",
        "traza-document" => "Documentos del caso",
        other => other,
    };
    (name.into(), None)
}

fn table_name(table: &str) -> String {
    let known = [Phase::Plans, Phase::Processes, Phase::Contracts];
    if let Some(phase) = known.into_iter().find(|phase| phase.dataset() == table) {
        let what = match phase {
            Phase::Plans => "planes de compra",
            Phase::Processes => "procesos",
            Phase::Contracts => "contratos",
        };
        return format!("SECOP II, {what}");
    }
    match table {
        "uejq-wxrr" => "Evaluaciones Agropecuarias Municipales".into(),
        "thwd-ivmp" => "Registro nacional de turismo".into(),
        _ => format!("Datos abiertos, tabla {table}"),
    }
}

/// Where a step looks, in a few words.
pub fn sources(step: &Step) -> String {
    if step.capability_id == Capability::Screening {
        return format!("{} listas oficiales", fmt::int(step.source_ids.len() as i64));
    }
    let names: Vec<String> = step.source_ids.iter().map(|id| source(id).0).collect();
    names.join(". ")
}

//! The figures of two places side by side.

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use traza_kit::{Error, Result, choice};

use super::Opened;
use crate::selection::Selection;

choice! {
    /// Whether two figures can be subtracted.
    pub enum Standing {
        Comparable = "comparable" => "Se pueden comparar",
        Missing = "missing_value" => "Falta uno de los datos",
        NoUnit = "unit_unavailable" => "La fuente no dice la unidad",
    }
}

/// One figure of both places. Figures are exact text, so subtracting them loses nothing.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Row {
    pub name: String,
    pub label: String,
    pub unit: Option<String>,
    pub left: Option<String>,
    pub right: Option<String>,
    pub difference: Option<String>,
    pub status: Standing,
}

fn incompatible() -> Error {
    Error::invalid(
        "GEO_BRIEF_COMPARISON_INCOMPATIBLE",
        "Para comparar dos lugares usa la misma capa, el mismo radio y los mismos filtros.",
    )
}

/// Subtracts the figures of the first place from those of the second. Both have to come from the
/// same edition and be read in the same way, or the difference would mean nothing.
pub(super) fn compare(first: &Opened, second: &Opened) -> Result<Vec<Row>> {
    if first.manifest.sha256 != second.manifest.sha256 {
        return Err(incompatible());
    }
    rows(&first.selection, &second.selection)
}

/// The figures of two readings side by side.
pub fn rows(left: &Selection, right: &Selection) -> Result<Vec<Row>> {
    let radius = |selection: &Selection| selection.circle.map(|circle| circle.radius_m);
    let units = |selection: &Selection| {
        let totals = selection.totals.iter();
        totals.map(|total| (total.name.clone(), total.unit.clone())).collect::<Vec<_>>()
    };
    let alike = left.layer_id == right.layer_id
        && left.revision_id == right.revision_id
        && left.filters == right.filters
        && left.related_revisions == right.related_revisions
        && radius(left) == radius(right)
        && left.method == right.method
        && units(left) == units(right);
    if !alike {
        return Err(incompatible());
    }
    let mut rows = vec![row(
        ("record_count", "Registros de la capa", Some("registros")),
        Some(left.count.to_string()),
        Some(right.count.to_string()),
    )];
    let exact = |value: Option<f64>| value.map(|value| Value::from(value).to_string());
    rows.extend(
        left.totals.iter().zip(&right.totals).map(|(a, b)| {
            row((&a.name, &a.label, a.unit.as_deref()), exact(a.value), exact(b.value))
        }),
    );
    Ok(rows)
}

fn row(
    (name, label, unit): (&str, &str, Option<&str>),
    left: Option<String>,
    right: Option<String>,
) -> Row {
    let status = if left.is_none() || right.is_none() {
        Standing::Missing
    } else if unit.is_none() {
        Standing::NoUnit
    } else {
        Standing::Comparable
    };
    let difference = (status == Standing::Comparable)
        .then(|| Some((exact(right.as_deref()?)? - exact(left.as_deref()?)?).to_string()))
        .flatten();
    Row {
        name: name.into(),
        label: label.into(),
        unit: unit.map(str::to_owned),
        left,
        right,
        difference,
        status,
    }
}

/// A figure written as text, with or without an exponent.
pub fn exact(text: &str) -> Option<Decimal> {
    text.parse().or_else(|_| Decimal::from_scientific(text)).ok()
}

//! One or two departments compared over a reviewed question about a sector, bound to the exact
//! answers the person was looking at.

use std::collections::{BTreeMap, HashMap};

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::work::EvidenceKind;
use traza_kit::{
    Check, Digest, Error, List, Result, Rule, Str, Text, canonical, choice, digest, rule,
    text::fold,
};
use traza_source::capability;
use traza_web::Caller;

use super::{Brief, Ready, Terms, api::tenant, save_body, seal};
use crate::{
    places::{self, Level},
    recipes::{self, Recipe, Record, Row, YEARS, recipe},
};

pub const SCHEMA: &str = "department-brief/1";
const IDENTITY: &str = "decision:department-brief/1";
const MAX_RESULT: usize = 393_216;

/// Limits of every department brief. Their text is part of its digest.
const LIMITS: [&str; 5] = [
    "Solo se conserva la receta agregada y sus dos periodos originales; \
     el contexto DANE dinámico no forma parte de esta captura.",
    "El periodo y el filtro textual Unicode casefold se aplican a \
     grupos de la receta, no a personas ni empresas individuales.",
    "Ausencias y claves ambiguas no son cero; no se suman grupos como un total territorial único.",
    "Se conserva la unidad y el universo de la receta; no se calcula demanda, \
     ingreso de proveedores, causalidad ni recomendación de inversión.",
    "Las capturas de los departamentos tienen fechas independientes; \
     no son una instantánea atómica de la fuente.",
];

pub const TERMS: Terms = Terms {
    capability: capability::DECISIONS,
    permission: "geography:read",
    changed: "TERRITORY_BRIEF_PREVIEW_CHANGED",
    misplaced: "TERRITORY_BRIEF_WORK_SCOPE_INVALID",
};

choice! {
    #[derive(Default)]
    pub enum Subject {
        #[default]
        Department = "department" => "Departamento",
    }
}

choice! {
    /// What can be said about a group in both departments.
    pub enum Pairing {
        Comparable = "comparable" => "Se pueden comparar",
        Single = "single_selection" => "Un solo departamento",
        Missing = "missing_or_ambiguous_group" => "Falta en uno de los dos",
    }
}

/// The exact answer the person reviewed for one department.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    pub label: Str<1, 120>,
    pub recipe_id: Str<1, 80>,
    pub department: Str<2, 2>,
    pub year: i32,
    pub run_id: Str<41, 41>,
    pub retained_result_sha256: Digest,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    #[serde(default)]
    pub kind: Subject,
    pub title: Str<1, 200>,
    pub question: Text,
    pub period: i32,
    #[serde(default)]
    pub group_filter: Str<0, 200>,
    pub selections: List<Selection, 2>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Snapshot {
    pub selector: Selection,
    pub result_json: String,
    pub result_sha256: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Compared {
    pub dimensions: Vec<Option<String>>,
    pub label: String,
    pub metric: String,
    pub unit: String,
    pub left: Option<String>,
    pub right: Option<String>,
    /// Second department minus first, only when both have the group.
    pub difference: Option<String>,
    pub status: Pairing,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DepartmentBrief {
    pub schema_version: String,
    pub tenant_id: String,
    pub principal_id: String,
    pub request: Request,
    pub snapshots: Vec<Snapshot>,
    pub rows: Vec<Compared>,
    pub limitations: Vec<String>,
    pub sha256: Digest,
}

save_body!(
    /// Body of `territory_briefs.save`.
    SaveDepartments { department_brief: Request },
    "TERRITORY_BRIEF_WORK_SCOPE_INVALID"
);

impl Brief for Request {
    fn title(&self) -> &str {
        &self.title
    }
    fn question(&self) -> &str {
        &self.question
    }
}

impl Check for Request {
    fn check(&self) -> Result<(), Rule> {
        rule!(!self.selections.is_empty(), "TERRITORY_BRIEF_DEPARTMENT_REQUIRED", "selections");
        for selection in &self.selections {
            let known = recipe(&selection.recipe_id).is_some()
                && places::get(&selection.department)
                    .is_some_and(|place| place.level == Level::Department)
                && YEARS.contains(&selection.year);
            rule!(known, "TERRITORY_BRIEF_SELECTION_INVALID", "selections");
            let near = [selection.year - 1, selection.year].contains(&self.period);
            rule!(near, "TERRITORY_BRIEF_PERIOD_INVALID", "period");
        }
        if let [first, second] = &self.selections[..] {
            let distinct = first.department != second.department && first.label != second.label;
            rule!(distinct, "TERRITORY_BRIEF_DISTINCT_SELECTIONS_REQUIRED", "selections");
        }
        Ok(())
    }
}

fn refused(code: &'static str, message: &'static str) -> Error {
    Error::invalid(code, message)
}

/// Reads the answers the person reviewed and compares their groups.
pub fn build(caller: &Caller, request: &Request) -> Result<DepartmentBrief> {
    let records: Vec<Record> = caller.read(|tx| {
        request
            .selections
            .iter()
            .map(|selection| recipes::kept(tx, &selection.retained_result_sha256))
            .collect()
    })?;
    let mut snapshots = Vec::new();
    for (selection, record) in request.selections.iter().zip(&records) {
        let same = record.recipe.recipe_id == *selection.recipe_id
            && record.department.code == *selection.department
            && record.year == selection.year
            && record.run_id == *selection.run_id;
        let result_json = canonical(record);
        if !same || result_json.len() > MAX_RESULT {
            return Err(refused(
                "TERRITORY_BRIEF_INVALID",
                "La consulta guardada no corresponde a lo que elegiste. Vuelve a hacerla.",
            ));
        }
        snapshots.push(Snapshot {
            selector: selection.clone(),
            result_sha256: digest(record),
            result_json,
        });
    }
    let first = &records[0];
    if records.iter().any(|other| other.recipe != first.recipe || other.year != first.year) {
        return Err(refused(
            "TERRITORY_BRIEF_COMPARISON_INCOMPATIBLE",
            "Los dos departamentos deben responder la misma pregunta del mismo año.",
        ));
    }
    let asked = recipe(&first.recipe.recipe_id)
        .ok_or_else(|| refused("TERRITORY_BRIEF_INVALID", "Esa pregunta ya no está disponible."))?;
    let too_large = || {
        Error::too_large(
            "TERRITORY_BRIEF_BOUND_EXCEEDED",
            "Son demasiados grupos para guardarlos juntos. Filtra por el que te interesa.",
        )
    };
    let (sealed, _) = seal(
        json!({
            "schema_version": SCHEMA,
            "tenant_id": tenant(&caller.viewer)?,
            "principal_id": caller.viewer.principal,
            "request": request,
            "snapshots": snapshots,
            "rows": compare(asked, request, &records),
            "limitations": LIMITS,
        }),
        too_large,
    )?;
    Ok(serde_json::from_value(sealed)?)
}

/// Every group of the chosen year in either department, in the order of its canonical text.
fn compare(asked: &Recipe, request: &Request, records: &[Record]) -> Vec<Compared> {
    let dimensions: Vec<String> = asked.dimensions().map(Into::into).collect();
    let metric = asked.metric();
    let sides: Vec<HashMap<Vec<Option<String>>, &Row>> = records
        .iter()
        .map(|record| {
            let rows = record.rows.iter().filter(|row| row.year == request.period);
            rows.map(|row| (row.group(&dimensions), row))
                .filter(|(group, _)| mentions(group, &request.group_filter))
                .collect()
        })
        .collect();
    let groups: BTreeMap<String, &Vec<Option<String>>> =
        sides.iter().flat_map(HashMap::keys).map(|group| (canonical(group), group)).collect();
    let pair = sides.len() == 2;
    let compared = groups.into_values().map(|group| {
        let written = |side: usize| sides.get(side)?.get(group)?.written(metric);
        let (left, right) = (written(0), written(1));
        let named = group.iter().all(Option::is_some);
        let number = |text: &Option<String>| text.as_deref()?.parse::<Decimal>().ok();
        let difference = number(&left)
            .zip(number(&right))
            .filter(|_| named)
            .and_then(|(left, right)| right.checked_sub(left));
        Compared {
            dimensions: group.clone(),
            label: group
                .iter()
                .map(|part| part.as_deref().unwrap_or("Sin etiqueta"))
                .collect::<Vec<_>>()
                .join(" · "),
            metric: metric.into(),
            unit: asked.unit(metric).into(),
            left,
            right,
            status: match difference {
                Some(_) => Pairing::Comparable,
                None if pair => Pairing::Missing,
                None => Pairing::Single,
            },
            difference: difference.map(|difference| difference.to_string()),
        }
    });
    compared.collect()
}

/// Whether any label of the group contains the text, ignoring capitals. Accents count, as the
/// limits of the brief say.
pub fn mentions(group: &[Option<String>], filter: &str) -> bool {
    let wanted = filter.to_lowercase();
    wanted.is_empty() || group.iter().flatten().any(|part| part.to_lowercase().contains(&wanted))
}

/// The typed text as the labels write it. `cafe` becomes `Café` when only that is there, so a
/// person does not have to know which accents a source uses.
pub fn spelled(records: &[&Record], typed: &str) -> String {
    let (wanted, plain) = (fold(typed), typed.to_lowercase());
    let mut labels: Vec<&str> = Vec::new();
    for record in records {
        for row in &record.rows {
            labels.extend(record.recipe.dimensions.iter().filter_map(|name| row.label(name)));
        }
    }
    if wanted.is_empty() || labels.iter().any(|label| label.to_lowercase().contains(&plain)) {
        return typed.into();
    }
    let within = |label: &&str| {
        let letters: Vec<char> = label.chars().collect();
        let starts = 0..letters.len();
        starts.flat_map(|from| (from + 1..=letters.len()).map(move |to| (from, to))).find_map(
            |(from, to)| {
                let part: String = letters[from..to].iter().collect();
                (fold(&part) == wanted).then_some(part)
            },
        )
    };
    labels.iter().find_map(within).unwrap_or_else(|| typed.into())
}

impl DepartmentBrief {
    pub fn ready(&self) -> Result<Ready> {
        Ready::new("territory-brief", EvidenceKind::Market, IDENTITY, self, &self.sha256)
    }
}

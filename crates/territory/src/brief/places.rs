//! One or two places compared over the DANE release: which tables, periods and figures, with the
//! exact rows behind each number. Figures of another scope stay beside, never subtracted.

use std::collections::{BTreeSet, HashMap};

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::work::EvidenceKind;
use traza_kit::{
    Check, Digest, Error, Identifier, List, Result, Rule, Str, Text, canonical, choice, digest,
    rule, sha256,
};
use traza_source::capability;
use traza_web::Caller;

use super::{Brief, Ready, Terms, api::tenant, save_body, seal};
use crate::{
    dane::{self, Row, RowKey, Scope, Table},
    labels::{LIMITATIONS, difference_label, field_label, unit_label},
    places::{self, Level, Place, Unit},
};

pub const SCHEMA: &str = "dane-profile-brief/1";
const CATALOG_SCHEMA: &str = "dane-profile-catalog/1";
const IDENTITY: &str = "dane:dane-profile-brief/1";
const MAX_ROWS: usize = 2000;
const MAX_COMPARED: usize = 4000;
const MAX_SNAPSHOT: usize = 393_216;
/// A share of its own department, which only compares inside the same department.
pub const SHARE_OF_PARENT: &str = "department_value_added_share_percent";

pub const TERMS: Terms = Terms {
    capability: capability::PROFILES,
    permission: "geography:read",
    changed: "PROFILE_BRIEF_PREVIEW_CHANGED",
    misplaced: "PROFILE_BRIEF_WORK_SCOPE_INVALID",
};

choice! {
    /// Whether a place has a published row for a period and dimension. Absence is never zero.
    pub enum Availability {
        Observed = "observed" => "Publicado",
        NoPeriod = "no_selected_period" => "Sin dato en ese periodo",
        NotPublished = "not_published_for_scope" => "El DANE no lo publica para este lugar",
        Ambiguous = "ambiguous_key" => "La fuente trae dos valores distintos",
    }
}

choice! {
    /// What can be said about a pair of figures.
    pub enum Comparability {
        Comparable = "comparable" => "Se pueden comparar",
        Single = "single_selection" => "Un solo lugar",
        Context = "separate_context" => "Contexto, no describe a cada lugar",
        Missing = "not_comparable" => "Falta uno de los dos valores",
        OtherParent = "different_parent_denominator" => "Son partes de departamentos distintos",
        OtherBasis = "different_basis" => "Se calcularon sobre bases distintas",
    }
}

/// What can be chosen for one place.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Catalog {
    pub schema_version: String,
    pub provider_version: String,
    pub artifact_sha256: String,
    pub geography: Unit,
    pub geography_version_json: String,
    pub as_of: Option<NaiveDate>,
    pub groups: Vec<Group>,
    pub limitations: Vec<String>,
    pub sha256: String,
}

/// One table for one place, before choosing anything from it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Group {
    pub projection_id: String,
    pub label: String,
    pub serving_scope: Scope,
    pub statistical_scope: String,
    pub definition_sha256: String,
    pub meaning_sha256: String,
    pub supplement_sha256: String,
    pub measures: Vec<GroupMeasure>,
    /// Periods the table covers in any place.
    pub periods: Vec<String>,
    pub dimensions: Vec<Dimension>,
    /// What exists for this place. None at all means it is not published here.
    pub observations: Vec<RowKey>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GroupMeasure {
    pub field: String,
    pub label: String,
    pub unit: String,
    pub difference_unit: String,
    pub nullable: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Dimension {
    pub value: String,
    pub label: String,
}

/// A place as the person saw it when choosing.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    pub label: Str<1, 120>,
    pub geography_id: Identifier,
    pub as_of: Option<NaiveDate>,
    pub catalog_sha256: Digest,
}

/// Figures, periods and dimensions of one table. Nothing defaults to the latest year.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GroupSelection {
    pub projection_id: Identifier,
    pub fields: List<Str<1, 80>, 10>,
    pub periods: List<Str<4, 7>, 400>,
    pub dimensions: List<Str<1, 300>, 32>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub title: Str<1, 200>,
    pub question: Text,
    pub selections: List<Selection, 2>,
    pub groups: List<GroupSelection, 11>,
}

/// The rows behind one table of the brief.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Captured {
    pub projection_id: String,
    pub definition_json: String,
    pub meaning_json: String,
    pub supplement_json: String,
    pub rows_json: Vec<String>,
    pub rows_sha256: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Snapshot {
    pub selector: Selection,
    pub catalog: Catalog,
    pub groups: Vec<Captured>,
}

/// One period and dimension with every chosen figure of both places.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Compared {
    pub projection_id: String,
    pub period: String,
    pub dimension: Option<String>,
    pub left_state: Availability,
    pub right_state: Option<Availability>,
    pub values: Vec<Figure>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Figure {
    pub field: String,
    pub left: Option<String>,
    pub right: Option<String>,
    /// First place minus second, only when both can be compared.
    pub difference: Option<String>,
    pub status: Comparability,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlacesBrief {
    pub schema_version: String,
    pub tenant_id: String,
    pub principal_id: String,
    pub request: Request,
    pub snapshots: Vec<Snapshot>,
    pub national_context: Vec<Captured>,
    pub rows: Vec<Compared>,
    pub limitations: Vec<String>,
    pub sha256: Digest,
}

save_body!(
    /// Body of `profile_briefs.save`.
    SavePlaces { profile_brief: Request },
    "PROFILE_BRIEF_WORK_SCOPE_INVALID"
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
        const CODE: &str = "PROFILE_BRIEF_SELECTION_INVALID";
        rule!(!self.selections.is_empty(), "PROFILE_BRIEF_PLACE_REQUIRED", "selections");
        rule!(!self.groups.is_empty(), "PROFILE_BRIEF_TABLE_REQUIRED", "groups");
        let places: BTreeSet<&str> = self.selections.iter().map(|s| &*s.geography_id).collect();
        let labels: BTreeSet<&str> = self.selections.iter().map(|s| &*s.label).collect();
        let known =
            places.iter().all(|id| id.starts_with("geo-divipola-") && matches!(id.len(), 15 | 18));
        rule!(known, CODE, "selections");
        let first = &self.selections[0];
        let alike = self.selections.iter().all(|other| {
            other.geography_id.len() == first.geography_id.len() && other.as_of == first.as_of
        });
        let distinct = places.len() == self.selections.len() && labels.len() == places.len();
        rule!(alike && distinct, CODE, "selections");
        let level =
            if first.geography_id.len() == 15 { Level::Department } else { Level::Municipality };
        // Groups follow the order of the release, each at most once.
        let mut served = dane::release().tables.iter().filter(|table| table.serves(level));
        let ordered =
            self.groups.iter().all(|group| served.any(|table| table.id == &*group.projection_id));
        rule!(ordered, CODE, "groups");
        rule!(self.groups.iter().all(GroupSelection::orderly), CODE, "groups");
        Ok(())
    }
}

impl GroupSelection {
    /// Fields in the order of the table, periods and dimensions sorted, none repeated.
    fn orderly(&self) -> bool {
        let Some(table) = dane::table(&self.projection_id) else { return false };
        let mut measures = table.measures.iter();
        let fields = self.fields.iter().all(|f| measures.any(|measure| *f == measure.field));
        let period = |text: &str| {
            let digits = |part: &str| part.bytes().all(|byte| byte.is_ascii_digit());
            match text.split_once('-') {
                None => text.len() == 4 && digits(text),
                Some((year, month)) => {
                    year.len() == 4 && digits(year) && ("01"..="12").contains(&month)
                }
            }
        };
        fields
            && !self.fields.is_empty()
            && !self.periods.is_empty()
            && self.periods.iter().all(|text| period(text))
            && self.periods.windows(2).all(|pair| pair[0] < pair[1])
            && self.dimensions.windows(2).all(|pair| pair[0] < pair[1])
            && self.dimensions.is_empty() == table.dimension.is_none()
    }
}

/// A department or municipality of the published list.
pub fn chosen(geography_id: &str) -> Result<&'static Place> {
    let place = places::get(geography_id).filter(|place| place.id() == geography_id);
    let place = place.ok_or_else(|| {
        Error::missing(
            "GEOGRAPHY_VERSION_UNIT_NOT_FOUND",
            "Ese lugar no está en la división oficial del DANE con corte del 30 de diciembre de 2024.",
        )
    })?;
    if place.level == Level::Center {
        return Err(Error::invalid(
            "PROFILE_BRIEF_GEOGRAPHY_INVALID",
            "Las estadísticas existen para departamentos y municipios, no para centros poblados.",
        ));
    }
    Ok(place)
}

/// What the release offers for a place, for its department or municipality level.
pub fn catalog(place: &Place, as_of: Option<NaiveDate>) -> Result<Catalog> {
    let groups: Vec<Group> = dane::release()
        .tables
        .iter()
        .filter(|table| table.serves(place.level))
        .map(|table| group(table, place, as_of))
        .collect();
    traza_cases::seal(&json!({
        "schema_version": CATALOG_SCHEMA,
        "provider_version": dane::PROVIDER,
        "artifact_sha256": dane::release().sha256,
        "geography": place.unit(),
        "geography_version_json": canonical(&places::CURRENT),
        "as_of": as_of,
        "groups": groups,
        "limitations": LIMITATIONS,
        "sha256": "",
    }))
}

fn group(table: &Table, place: &Place, as_of: Option<NaiveDate>) -> Group {
    let measures = table.measures.iter().map(|measure| GroupMeasure {
        field: measure.field.clone(),
        label: field_label(&measure.field).into(),
        unit: unit_label(&measure.unit).into(),
        difference_unit: difference_label(&measure.unit).into(),
        nullable: measure.nullable,
    });
    let dimensions = if table.dimension.is_some() { table.dimensions(as_of) } else { Vec::new() };
    let mut observations: Vec<RowKey> =
        table.rows(place, as_of).iter().map(|row| table.key(row)).collect();
    observations.sort();
    Group {
        projection_id: table.id.into(),
        label: table.label.into(),
        serving_scope: table.scope(),
        statistical_scope: table.statistical_scope.clone(),
        definition_sha256: sha256(table.definition_text),
        meaning_sha256: sha256(table.meaning_text),
        supplement_sha256: digest(&table.method()),
        measures: measures.collect(),
        periods: table.periods(as_of),
        dimensions: dimensions
            .into_iter()
            .map(|(value, label)| Dimension { value, label })
            .collect(),
        observations,
    }
}

/// The chosen rows of one table for one place.
struct Side {
    published: bool,
    rows: Vec<Row>,
    index: HashMap<RowKey, Vec<usize>>,
}

impl Side {
    fn read(
        table: &Table,
        place: &Place,
        group: &GroupSelection,
        until: Option<NaiveDate>,
    ) -> Self {
        let all = table.rows(place, until);
        let published = !all.is_empty();
        let rows: Vec<Row> = all
            .into_iter()
            .filter(|row| {
                let (period, dimension) = table.key(row);
                group.periods.iter().any(|chosen| *chosen == period)
                    && dimension.is_none_or(|name| group.dimensions.iter().any(|d| *d == name))
            })
            .collect();
        let mut index: HashMap<RowKey, Vec<usize>> = HashMap::new();
        for (position, row) in rows.iter().enumerate() {
            index.entry(table.key(row)).or_default().push(position);
        }
        Self { published, rows, index }
    }

    fn observe(&self, key: &RowKey) -> (Availability, Option<&Row>) {
        if !self.published {
            return (Availability::NotPublished, None);
        }
        match self.index.get(key).map(Vec::as_slice) {
            None | Some([]) => (Availability::NoPeriod, None),
            Some([only]) => (Availability::Observed, Some(&self.rows[*only])),
            Some(_) => (Availability::Ambiguous, None),
        }
    }

    fn capture(&self, table: &Table) -> Captured {
        let rows: Vec<String> = self.rows.iter().map(|row| row.text.get().to_owned()).collect();
        Captured {
            projection_id: table.id.into(),
            definition_json: table.definition_text.into(),
            meaning_json: table.meaning_text.into(),
            supplement_json: canonical(&table.method()),
            rows_sha256: digest(&rows),
            rows_json: rows,
        }
    }
}

/// Subtracts the second figure from the first when both mean the same thing.
fn figure(
    table: &Table,
    field: &str,
    left: Option<&Row>,
    right: Option<Option<&Row>>,
    same_parent: bool,
) -> Figure {
    let number = |row: Option<&Row>| row.and_then(|row| row.number(field));
    let (first, second) = (number(left), right.and_then(number));
    let same_basis = || {
        let value = |row: Option<&Row>, name: &str| row.and_then(|row| row.get(name)).cloned();
        table.basis.iter().all(|name| value(left, name) == value(right.flatten(), name))
    };
    let status = if table.context {
        Comparability::Context
    } else if right.is_none() {
        Comparability::Single
    } else if field == SHARE_OF_PARENT && !same_parent {
        Comparability::OtherParent
    } else if first.is_none() || second.is_none() {
        Comparability::Missing
    } else if !same_basis() {
        Comparability::OtherBasis
    } else {
        Comparability::Comparable
    };
    let difference = match (status, first, second) {
        (Comparability::Comparable, Some(first), Some(second)) => first.checked_sub(second),
        _ => None,
    };
    let text = |value: Option<Decimal>| value.map(|value| value.to_string());
    Figure {
        field: field.into(),
        left: text(first),
        right: text(second),
        difference: text(difference),
        status,
    }
}

fn bound_exceeded() -> Error {
    Error::too_large(
        "PROFILE_BRIEF_BOUND_EXCEEDED",
        "Son demasiados datos para guardarlos juntos. Elige menos periodos o menos temas.",
    )
}

fn not_offered() -> Error {
    Error::invalid(
        "PROFILE_BRIEF_SELECTION_INVALID",
        "Algún periodo o tema elegido no existe para estos lugares.",
    )
}

/// Reads the chosen rows and compares them.
pub fn build(caller: &Caller, request: &Request) -> Result<PlacesBrief> {
    let mut catalogs = Vec::new();
    for selection in &request.selections {
        let place = chosen(&selection.geography_id)?;
        let catalog = catalog(place, selection.as_of)?;
        if *selection.catalog_sha256 != *catalog.sha256 {
            return Err(Error::conflict(
                "PROFILE_BRIEF_DESCRIPTOR_CHANGED",
                "Las estadísticas de este lugar cambiaron. Vuelve a elegir qué comparar.",
            ));
        }
        catalogs.push((place, catalog));
    }
    let same_parent = catalogs.windows(2).all(|pair| {
        pair[0].1.geography.parent_geography_id == pair[1].1.geography.parent_geography_id
    });
    let mut local = vec![Vec::new(); catalogs.len()];
    let (mut national, mut rows, mut kept) = (Vec::new(), Vec::new(), 0);
    for group in &request.groups {
        let table = dane::table(&group.projection_id).ok_or_else(not_offered)?;
        offered(&catalogs, group)?;
        let shared = table.scope() == Scope::National;
        let sides: Vec<Side> = catalogs
            .iter()
            .take(if shared { 1 } else { catalogs.len() })
            .map(|(place, catalog)| Side::read(table, place, group, catalog.as_of))
            .collect();
        kept += sides.iter().map(|side| side.rows.len()).sum::<usize>()
            * if shared { catalogs.len() } else { 1 };
        rows.extend(compare(table, group, &sides, same_parent));
        if kept > MAX_ROWS || rows.len() > MAX_COMPARED {
            return Err(bound_exceeded());
        }
        for (index, side) in sides.iter().enumerate() {
            let captured = side.capture(table);
            if shared { national.push(captured) } else { local[index].push(captured) }
        }
    }
    let snapshots: Vec<Snapshot> = request
        .selections
        .iter()
        .zip(catalogs)
        .zip(local)
        .map(|((selector, (_, catalog)), groups)| Snapshot {
            selector: selector.clone(),
            catalog,
            groups,
        })
        .collect();
    let shared = canonical(&national).len();
    if snapshots.iter().any(|snapshot| canonical(snapshot).len() + shared > MAX_SNAPSHOT) {
        return Err(bound_exceeded());
    }
    let (sealed, _) = seal(
        json!({
            "schema_version": SCHEMA,
            "tenant_id": tenant(caller)?,
            "principal_id": caller.viewer.principal,
            "request": request,
            "snapshots": snapshots,
            "national_context": national,
            "rows": rows,
            "limitations": LIMITATIONS,
        }),
        bound_exceeded,
    )?;
    Ok(serde_json::from_value(sealed)?)
}

/// Every chosen period and dimension exists somewhere in the table.
fn offered(catalogs: &[(&'static Place, Catalog)], selection: &GroupSelection) -> Result<()> {
    let complete = catalogs.iter().all(|(_, catalog)| {
        catalog
            .groups
            .iter()
            .find(|group| group.projection_id == *selection.projection_id)
            .is_some_and(|group| {
                selection.periods.iter().all(|period| group.periods.iter().any(|p| *period == *p))
                    && selection
                        .dimensions
                        .iter()
                        .all(|value| group.dimensions.iter().any(|d| *value == d.value))
            })
    });
    if complete { Ok(()) } else { Err(not_offered()) }
}

fn compare(
    table: &Table,
    group: &GroupSelection,
    sides: &[Side],
    same_parent: bool,
) -> Vec<Compared> {
    let dimensions: Vec<Option<String>> = if group.dimensions.is_empty() {
        vec![None]
    } else {
        group.dimensions.iter().map(|value| Some(value.to_string())).collect()
    };
    let mut rows = Vec::new();
    for period in &group.periods {
        for dimension in &dimensions {
            let key = (period.to_string(), dimension.clone());
            let (left_state, left) = sides[0].observe(&key);
            let right = sides.get(1).map(|side| side.observe(&key));
            let values = group
                .fields
                .iter()
                .map(|field| figure(table, field, left, right.map(|(_, row)| row), same_parent));
            rows.push(Compared {
                projection_id: table.id.into(),
                period: key.0,
                dimension: key.1,
                left_state,
                right_state: right.map(|(state, _)| state),
                values: values.collect(),
            });
        }
    }
    rows
}

impl PlacesBrief {
    /// Names the case has to carry: exactly the compared places, first and second.
    pub fn geography(&self) -> String {
        let name = |unit: &Unit| format!("{} ({})", unit.name, unit.code);
        let names: Vec<String> =
            self.snapshots.iter().map(|snapshot| name(&snapshot.catalog.geography)).collect();
        names.join(" · ")
    }

    pub fn ready(&self) -> Result<Ready> {
        let ready =
            Ready::new("profile-brief", EvidenceKind::Market, IDENTITY, self, &self.sha256)?;
        Ok(ready.about(self.geography()))
    }
}

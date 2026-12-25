//! One or two places compared over the DANE release: which tables, periods and figures, with the
//! exact rows behind each number. Figures of another scope stay beside, never subtracted.

mod catalog;
mod compare;

use std::collections::BTreeSet;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::work::EvidenceKind;
use traza_kit::{
    Check, Digest, Error, Identifier, List, Result, Rule, Str, Text, canonical, choice, rule,
};
use traza_source::capability;
use traza_web::Caller;

use super::{Brief, Ready, Terms, api::tenant, save_body, seal};
use crate::{
    dane::{self, Scope},
    labels::LIMITATIONS,
    places::{Level, Place, Unit},
};

pub use catalog::{Catalog, catalog, chosen};
use compare::{Side, compare};

pub const SCHEMA: &str = "dane-profile-brief/1";
const IDENTITY: &str = "dane:dane-profile-brief/1";
const MAX_ROWS: usize = 2000;
const MAX_COMPARED: usize = 4000;
const MAX_SNAPSHOT: usize = 393_216;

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
            "tenant_id": tenant(&caller.viewer)?,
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

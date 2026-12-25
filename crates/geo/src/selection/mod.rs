//! What a circle, or a whole layer, contains.
//!
//! Every kind of layer adds up in its own way, but all of them answer with the same shape: a
//! count, totals, distributions and the method, each figure with its unit. A figure that the
//! source did not publish stays unknown. It is never shown as zero.

mod buildings;
mod census;
mod events;
mod exposure;
mod population;
mod sites;
mod zones;

use std::collections::{BTreeMap, HashMap};

use serde::{Deserialize, Serialize};
use traza_kit::{Error, Result, choice};
use traza_net::{
    Expr,
    lake::{between, one_of},
};

pub use exposure::Hazard;

use crate::{
    grid::Bounds,
    ground::{self, Place},
    layers::{Ask, Field, Layer, Reading},
    manifest::damaged,
    store::{Edition, Features, Found, Question},
};

/// Conditions by the name of the column, as they were asked.
pub type Filters = BTreeMap<String, Vec<String>>;

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Circle {
    pub lon: f64,
    pub lat: f64,
    pub radius_m: f64,
}

impl Circle {
    pub fn center(&self) -> Place {
        [self.lon, self.lat]
    }
    pub fn holds(&self, place: Place) -> bool {
        ground::distance(self.center(), place) <= self.radius_m
    }
    pub fn bounds(&self) -> Bounds {
        Bounds::around(self.center(), self.radius_m)
    }
}

/// Everything a reading says.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    pub layer_id: String,
    pub revision_id: String,
    pub circle: Option<Circle>,
    pub filters: Filters,
    pub count: u64,
    pub totals: Vec<Total>,
    pub distributions: Vec<Distribution>,
    pub statistics: Vec<Statistic>,
    pub feature_ids: Option<Vec<i64>>,
    pub feature_ids_truncated: bool,
    pub method: String,
    #[serde(default)]
    pub related_revisions: BTreeMap<String, String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Total {
    pub name: String,
    pub label: String,
    pub value: Option<f64>,
    pub unit: Option<String>,
}

choice! {
    pub enum Shape {
        Parts = "parts" => "Partes",
        Histogram = "histogram" => "Rangos",
        Category = "category" => "Categorías",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Distribution {
    pub name: String,
    pub label: String,
    pub kind: Shape,
    pub unit: Option<String>,
    pub items: Vec<Share>,
    pub missing: Option<f64>,
    pub note: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Share {
    pub key: String,
    pub label: String,
    pub value: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Statistic {
    pub name: String,
    pub label: String,
    pub unit: Option<String>,
    pub count: u64,
    pub missing: u64,
    pub minimum: Option<f64>,
    pub maximum: Option<f64>,
    pub mean: Option<f64>,
    pub median: Option<f64>,
}

/// A question that was checked against the definition of its layer.
pub struct Asked<'a> {
    pub layer: &'static Layer,
    pub features: &'a Features,
    pub circle: Option<Circle>,
    keep: Vec<Expr>,
}

/// What each kind of layer finds out.
#[derive(Default)]
struct Outcome {
    count: u64,
    totals: Vec<Total>,
    distributions: Vec<Distribution>,
    statistics: Vec<Statistic>,
    ids: Option<Vec<i64>>,
    /// Exposure of the census to the hazards of its city, and the editions it used.
    related: BTreeMap<String, String>,
}

pub fn filter_unknown() -> Error {
    Error::invalid("GEO_FILTER_UNKNOWN", "Esta capa no tiene uno de esos filtros.")
}

pub fn filter_invalid(name: &str) -> Error {
    Error::invalid("GEO_FILTER_INVALID", "Uno de los filtros no es válido para esta capa.").on(name)
}

/// Turns the conditions a person chose into conditions on the columns of the layer.
pub fn conditions(layer: &Layer, filters: &Filters) -> Result<Vec<Expr>> {
    let known = layer.filters();
    filters
        .iter()
        .map(|(name, values)| {
            let filter = known.iter().find(|f| f.name == name).ok_or_else(filter_unknown)?;
            let refused = || filter_invalid(name);
            match filter.ask {
                Ask::Range(least, most) => {
                    let ends: Vec<f64> = values.iter().filter_map(|v| v.parse().ok()).collect();
                    let [low, high] = ends[..] else { return Err(refused()) };
                    let within = values.len() == 2
                        && least as f64 <= low
                        && low <= high
                        && high <= most as f64;
                    let end = |value: f64| {
                        rust_decimal::Decimal::from_f64_retain(value).ok_or_else(refused)
                    };
                    if within { Ok(between(name, end(low)?, end(high)?)) } else { Err(refused()) }
                }
                Ask::Set(options) => {
                    let listed = |value: &String| options.iter().any(|(key, _)| key == value);
                    if values.is_empty() || !values.iter().all(listed) {
                        return Err(refused());
                    }
                    Ok(one_of(name, values))
                }
            }
        })
        .collect()
}

/// Reads one edition. `hazards` are the hazard editions a census reading is compared with.
pub fn read(
    edition: &Edition,
    circle: Option<Circle>,
    filters: &Filters,
    hazards: &[Hazard],
) -> Result<Selection> {
    let layer = edition.layer;
    if circle.is_some_and(|circle| circle.radius_m > f64::from(layer.max_radius_m)) {
        return Err(too_wide(layer));
    }
    let asked =
        Asked { layer, features: edition.features()?, circle, keep: conditions(layer, filters)? };
    let mut found = match layer.reading {
        Reading::CensusBlocks => census::read(&asked, hazards)?,
        Reading::PopulationZones => population::read(&asked)?,
        Reading::Buildings => buildings::read(&asked)?,
        Reading::Events => events::read(&asked)?,
        Reading::Zones => zones::read(&asked)?,
        Reading::Sites => sites::read(&asked)?,
    };
    let mut truncated = false;
    if let Some(ids) = &mut found.ids {
        ids.sort_unstable();
        truncated = ids.len() > layer.id_limit;
        ids.truncate(layer.id_limit);
    }
    Ok(Selection {
        layer_id: layer.id.clone(),
        revision_id: edition.revision().into(),
        circle,
        filters: filters.clone(),
        count: found.count,
        totals: found.totals,
        distributions: found.distributions,
        statistics: found.statistics,
        feature_ids: found.ids,
        feature_ids_truncated: truncated,
        method: method(layer, circle.is_some()),
        related_revisions: found.related,
    })
}

pub fn too_wide(layer: &Layer) -> Error {
    Error::invalid(
        "GEO_RADIUS_TOO_LARGE",
        format!(
            "En esta capa el radio puede llegar a {} km.",
            traza_kit::fmt::float(f64::from(layer.max_radius_m) / 1000.0, 1)
        ),
    )
}

/// How the figures were obtained, in one sentence of the reviewed method.
fn method(layer: &Layer, circle: bool) -> String {
    if circle {
        layer.notes.first().cloned().unwrap_or_default()
    } else if layer.reading == Reading::PopulationZones {
        "Proyección 2026 de las 112 UPZ de la Cabecera Municipal. No incluye población rural."
            .into()
    } else {
        "Totales de la capa completa publicada.".into()
    }
}

impl Asked<'_> {
    /// Visits the features whose place falls in the circle, or all of them.
    fn each(&self, fields: &[&str], mut each: impl FnMut(&Found<'_>) -> Result<()>) -> Result<()> {
        let question = Question {
            within: self.circle.map(|circle| circle.bounds()),
            fields,
            keep: self.keep.clone(),
            outlines: false,
        };
        self.features.visit(&question, |found| {
            if self.circle.is_none_or(|circle| circle.holds(found.place())) {
                each(found)?;
            }
            Ok(())
        })
    }

    /// Identities are listed only for a circle, and only by the layers that allow it.
    fn list(&self) -> Option<Vec<i64>> {
        (self.circle.is_some() && self.layer.id_limit > 0).then(Vec::new)
    }
}

/// Totals by column. A column that nobody published stays unknown.
struct Sums<'a> {
    names: &'a [&'a str],
    values: Vec<Option<f64>>,
}

impl<'a> Sums<'a> {
    fn new(names: &'a [&'a str]) -> Self {
        Self { names, values: vec![None; names.len()] }
    }

    fn add(&mut self, found: &Found<'_>) {
        for (index, value) in self.values.iter_mut().enumerate() {
            if let Some(number) = found.number(index) {
                *value = Some(value.unwrap_or(0.0) + number);
            }
        }
    }

    fn get(&self, name: &str) -> Option<f64> {
        let index = self.names.iter().position(|known| *known == name)?;
        self.values[index]
    }

    /// Columns that split one whole.
    fn parts(
        &self,
        layer: &Layer,
        name: &str,
        label: &str,
        unit: &str,
        columns: &[&str],
        note: Option<&str>,
    ) -> Result<Distribution> {
        let items = columns.iter().map(|column| {
            Ok(Share {
                key: (*column).into(),
                label: layer.known_field(column)?.label.clone(),
                value: self.get(column).unwrap_or(0.0),
            })
        });
        Ok(Distribution {
            name: name.into(),
            label: label.into(),
            kind: Shape::Parts,
            unit: Some(unit.into()),
            items: items.collect::<Result<_>>()?,
            missing: None,
            note: note.map(str::to_owned),
        })
    }
}

/// Adds to a total that may still be unknown.
fn grow(total: &mut Option<f64>, value: f64) {
    *total = Some(total.unwrap_or(0.0) + value);
}

/// How much there is of each value of a column. `None` counts what the source left empty.
#[derive(Default)]
struct Tally(HashMap<Option<String>, f64>);

impl Tally {
    fn add(&mut self, key: Option<&str>, amount: f64) {
        match self.0.get_mut(&key.map(str::to_owned)) {
            Some(total) => *total += amount,
            None => {
                self.0.insert(key.map(str::to_owned), amount);
            }
        }
    }

    fn get(&self, key: &str) -> f64 {
        self.0.get(&Some(key.to_owned())).copied().unwrap_or(0.0)
    }

    /// The largest first, and what is empty at the end of a tie.
    fn ranked(self, limit: usize) -> Vec<(Option<String>, f64)> {
        let mut rows: Vec<_> = self.0.into_iter().collect();
        rows.sort_by(|a, b| {
            let names = || (a.0.is_none(), &a.0).cmp(&(b.0.is_none(), &b.0));
            b.1.total_cmp(&a.1).then_with(names)
        });
        rows.truncate(limit);
        rows
    }

    /// The values under the names people read. Codes with the same name are added together.
    fn named(
        self,
        field: &Field,
        name: &str,
        label: &str,
        unit: &str,
        limit: usize,
        order: Option<&[&str]>,
    ) -> Distribution {
        let mut items: Vec<Share> = Vec::new();
        for (key, value) in self.ranked(limit) {
            let text = key.as_deref().map_or("Sin dato", |key| field.meaning_of(key));
            match items.iter_mut().find(|item| item.label == text) {
                Some(item) => item.value += value,
                None => items.push(Share { key: text.into(), label: text.into(), value }),
            }
        }
        if let Some(order) = order {
            let place = |item: &Share| {
                order
                    .iter()
                    .position(|key| field.meaning_of(key) == item.label)
                    .unwrap_or(order.len())
            };
            items.sort_by_key(place);
        }
        Distribution {
            name: name.into(),
            label: label.into(),
            kind: Shape::Category,
            unit: Some(unit.into()),
            items,
            missing: None,
            note: None,
        }
    }
}

fn total(name: &str, label: &str, value: Option<f64>, unit: &str) -> Total {
    Total { name: name.into(), label: label.into(), value, unit: Some(unit.into()) }
}

/// The stored codes of a column, in the order they are defined.
fn codes(field: &Field) -> Vec<&'static str> {
    field.categories.iter().map(|(key, _)| *key).collect()
}

/// A hazard zone whose level is not one of the reviewed ones cannot be ranked.
fn unknown_level() -> Error {
    damaged()
}

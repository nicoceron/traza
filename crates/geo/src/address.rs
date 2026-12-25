//! Reads what the address of an API request asks about a layer.

use std::collections::BTreeMap;

use traza_kit::{Error, Result};

use crate::{
    layers::Layer,
    selection::{Circle, Filters, filter_invalid},
    service::Wanted,
};

/// The three numbers of a circle. They come together or not at all.
const CIRCLE: [&str; 3] = ["lon", "lat", "radius_m"];
/// Values that one filter may list, and the length of each.
const MOST_VALUES: usize = 64;
const LONGEST_VALUE: usize = 80;

/// The parameters of one address. Every name is known and appears once.
pub struct Parameters(BTreeMap<String, String>);

fn malformed(name: &str) -> Error {
    Error::validation(Some(name.into()), "REQUEST_VALIDATION_FAILED")
}

impl Parameters {
    /// Reads the parameters of a layer. `others` are the ones its operation adds.
    pub fn of_layer(layer: &Layer, query: Option<&str>, others: &[&str]) -> Result<Self> {
        let filters = layer.filters();
        Self::read(query, |name| {
            name == "revision"
                || CIRCLE.contains(&name)
                || others.contains(&name)
                || filters.iter().any(|filter| filter.name == name)
        })
    }

    /// For the operations that take none.
    pub fn none(query: Option<&str>) -> Result<()> {
        Self::read(query, |_| false).map(drop)
    }

    fn read(query: Option<&str>, known: impl Fn(&str) -> bool) -> Result<Self> {
        let mut values = BTreeMap::new();
        for (name, value) in url::form_urlencoded::parse(query.unwrap_or_default().as_bytes()) {
            let fresh =
                known(&name) && values.insert(name.into_owned(), value.into_owned()).is_none();
            if !fresh {
                return Err(Error::invalid(
                    "GEO_QUERY_INVALID",
                    "La dirección trae un dato repetido o que esta consulta no conoce.",
                ));
            }
        }
        Ok(Self(values))
    }

    /// A required number between two limits.
    pub fn number(&self, name: &str, low: f64, high: f64) -> Result<f64> {
        let value = self.0.get(name).and_then(|text| text.trim().parse::<f64>().ok());
        value.filter(|value| (low..=high).contains(value)).ok_or_else(|| malformed(name))
    }

    pub fn circle(&self) -> Result<Option<Circle>> {
        if !CIRCLE.iter().any(|name| self.0.contains_key(*name)) {
            return Ok(None);
        }
        let read = || {
            Ok::<_, Error>(Circle {
                lon: self.number("lon", -180.0, 180.0)?,
                lat: self.number("lat", -85.0, 85.0)?,
                radius_m: self.number("radius_m", 10.0, 50_000.0)?,
            })
        };
        read().map(Some).map_err(|_| {
            Error::invalid(
                "GEO_CIRCLE_INVALID",
                "Para leer un círculo indica su longitud, su latitud y un radio de 10 m a 50 km.",
            )
        })
    }

    /// What to read of the layer: the circle first, then the conditions.
    pub fn wanted(&self, layer: &Layer) -> Result<Wanted> {
        let revision = self.0.get("revision").cloned();
        if revision.as_deref().is_some_and(|revision| !crate::briefs::is_revision(revision)) {
            return Err(malformed("revision"));
        }
        let circle = self.circle()?;
        let mut filters = Filters::new();
        for filter in layer.filters() {
            let Some(text) = self.0.get(filter.name) else { continue };
            let values: Vec<String> = text.split(',').map(str::to_owned).collect();
            let sized = |value: &String| (1..=LONGEST_VALUE).contains(&value.chars().count());
            if values.len() > MOST_VALUES || !values.iter().all(sized) {
                return Err(filter_invalid(filter.name));
            }
            filters.insert(filter.name.into(), values);
        }
        Ok(Wanted { circle, filters, revision, related: None })
    }
}

/// A whole number that is part of the address, such as a column of the map.
pub fn whole(text: &str, name: &str, most: u32) -> Result<u32> {
    let digits = !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let value = text.parse().ok().filter(|value| digits && *value <= most);
    value.ok_or_else(|| malformed(name))
}

/// Checks the identity of a layer that is part of the address.
pub fn layer_named(id: &str) -> Result<()> {
    if crate::briefs::is_layer(id) { Ok(()) } else { Err(malformed("layer_id")) }
}

pub fn revision_named(id: &str) -> Result<()> {
    if crate::briefs::is_revision(id) { Ok(()) } else { Err(malformed("revision_id")) }
}

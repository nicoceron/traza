//! How much there is of each value of a column, and the order in which people read the values.

use std::collections::HashMap;

use traza_kit::Result;

use super::{Distribution, Shape, Share};
use crate::layers::{self, Field, Layer};

/// How much there is of each value of a column. `None` counts what the source left empty.
#[derive(Default)]
pub(super) struct Tally(HashMap<Option<String>, f64>);

impl Tally {
    pub(super) fn add(&mut self, key: Option<&str>, amount: f64) {
        match self.0.get_mut(&key.map(str::to_owned)) {
            Some(total) => *total += amount,
            None => {
                self.0.insert(key.map(str::to_owned), amount);
            }
        }
    }

    pub(super) fn get(&self, key: &str) -> f64 {
        self.0.get(&Some(key.to_owned())).copied().unwrap_or(0.0)
    }

    /// The largest first, and what is empty at the end of a tie.
    pub(super) fn ranked(self, limit: usize) -> Vec<(Option<String>, f64)> {
        let mut rows: Vec<_> = self.0.into_iter().collect();
        rows.sort_by(|a, b| {
            let names = || (a.0.is_none(), &a.0).cmp(&(b.0.is_none(), &b.0));
            b.1.total_cmp(&a.1).then_with(names)
        });
        rows.truncate(limit);
        rows
    }

    /// The values of a column under the names people read. Codes with the same name are added
    /// together.
    pub(super) fn named(
        self,
        layer: &Layer,
        column: &str,
        [name, label, unit]: [&str; 3],
        limit: usize,
    ) -> Result<Distribution> {
        let field = layer.known_field(column)?;
        let mut items: Vec<Share> = Vec::new();
        for (key, value) in self.ranked(limit) {
            let text = key.as_deref().map_or("Sin dato", |key| field.meaning_of(key));
            match items.iter_mut().find(|item| item.label == text) {
                Some(item) => item.value += value,
                None => items.push(Share { key: text.into(), label: text.into(), value }),
            }
        }
        let order = order(layer, field);
        items.sort_by_key(|item| {
            order.iter().position(|name| *name == item.label).unwrap_or(order.len())
        });
        Ok(Distribution {
            name: name.into(),
            label: label.into(),
            kind: Shape::Category,
            unit: Some(unit.into()),
            items,
            missing: None,
            note: None,
        })
    }
}

/// The names of a column in the order people expect, as the levels of a hazard from the most to
/// the least severe. It is empty when the largest part goes first.
fn order<'a>(layer: &Layer, field: &'a Field) -> Vec<&'a str> {
    let name = field.name.as_str();
    let defined = field.categories.iter().map(|(code, _)| *code);
    let codes: Vec<&str> = match name {
        _ if layer.zone_category == Some(name) && !layer.precedence.is_empty() => {
            layer.precedence.to_vec()
        }
        _ if layer.zone_category == Some(name) => defined.collect(),
        "weekday" | "severity" => defined.collect(),
        // Between a yes and a no, people look for the yes.
        "cantilever" | "improvement" => defined.rev().collect(),
        _ => Vec::new(),
    };
    codes.into_iter().map(|code| field.meaning_of(code)).collect()
}

/// The parts that two places have of the same distribution, in the order that each one alone has.
pub fn together<'a>(
    layer: &Layer,
    first: &'a Distribution,
    second: &'a Distribution,
) -> Vec<&'a str> {
    let (layer, column) = match first.name.strip_prefix("exposure_").and_then(layers::find) {
        Some(hazard) => (hazard, hazard.zone_category),
        None if first.name == "area_by_category" => (layer, layer.zone_category),
        None => (layer, Some(first.name.as_str())),
    };
    let field = column.and_then(|name| layer.field(name));
    let order = field.map(|field| order(layer, field)).unwrap_or_default();
    let mut parts: Vec<&Share> = Vec::new();
    for part in second.items.iter().chain(&first.items) {
        if parts.iter().all(|known| known.label != part.label) {
            parts.push(part);
        }
    }
    parts.sort_by_key(|part| {
        let named = order.iter().position(|name| *name == part.label);
        named.or_else(|| part.key.parse().ok()).unwrap_or(usize::MAX)
    });
    parts.into_iter().map(|part| part.label.as_str()).collect()
}

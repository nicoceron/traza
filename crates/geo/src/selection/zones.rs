//! Zones: how much ground each one covers, cut exactly by the circle.

use traza_kit::Result;

use super::{Asked, Distribution, Outcome, Shape, Share, Tally, codes, grow, total};
use crate::{ground, store::Question};

/// Smaller overlaps, in square metres, are only rounding.
const NOTHING: f64 = 0.01;
const HECTARE: f64 = 10_000.0;

pub(super) fn read(asked: &Asked<'_>) -> Result<Outcome> {
    let layer = asked.layer;
    let measured = [layer.zone_category, layer.zone_value];
    let names: Vec<&str> = measured.into_iter().flatten().collect();
    let edges = layer.value_edges;
    let mut found = Outcome::default();
    let mut covered = 0.0;
    let mut categories = Tally::default();
    let (mut weighted, mut weight) = (None, 0.0);
    let mut ranges = vec![0.0; edges.len().saturating_sub(1)];
    let circle = asked.circle.map(|circle| (ground::plane(circle.center()), circle.radius_m));
    let question = Question {
        within: asked.circle.map(|circle| circle.bounds()),
        fields: &names,
        keep: asked.keep.clone(),
        outlines: circle.is_some(),
    };
    asked.features.visit(&question, |zone| {
        let area = match circle {
            None => zone.area(),
            Some((center, radius)) => zone
                .outline()?
                .plane()
                .iter()
                .map(|ring| ground::signed_area_inside(ring, center, radius))
                .sum(),
        };
        if area <= NOTHING {
            return Ok(());
        }
        found.count += 1;
        covered += area;
        if layer.zone_category.is_some() {
            categories.add(zone.text(0), area / HECTARE);
        }
        if layer.zone_value.is_some()
            && let Some(value) = zone.number(names.len() - 1)
        {
            grow(&mut weighted, value * area);
            weight += area;
            let above = edges.partition_point(|edge| *edge as f64 <= value);
            if let Some(range) = above.checked_sub(1).and_then(|index| ranges.get_mut(index)) {
                *range += area / HECTARE;
            }
        }
        Ok(())
    })?;
    found.totals = vec![
        total("zones", "Polígonos", Some(found.count as f64), "polígonos"),
        total("area_ha", "Área cubierta", Some(covered / HECTARE), "ha"),
    ];
    if let Some((_, radius)) = circle {
        let part = 100.0 * covered / ground::disc(radius);
        found.totals.push(total("coverage", "Cobertura del círculo", Some(part), "%"));
    }
    if let Some(name) = layer.zone_category {
        let field = layer.known_field(name)?;
        let all = codes(field);
        let order = if layer.precedence.is_empty() { &all[..] } else { layer.precedence };
        let label = format!("Área por {}", field.label.to_lowercase());
        let limit = usize::MAX;
        let area = categories.named(field, "area_by_category", &label, "ha", limit, Some(order));
        found.distributions.push(area);
    }
    if let Some(name) = layer.zone_value {
        let field = layer.known_field(name)?;
        let label = format!("{} (media ponderada por área)", field.label);
        let mean = weighted.map(|weighted: f64| weighted / weight);
        found.totals.push(total("value_mean", &label, mean, field.unit.unwrap_or_default()));
        let last = ranges.len().saturating_sub(1);
        let items = edges.windows(2).zip(ranges).enumerate().map(|(index, (ends, value))| Share {
            key: ends[0].to_string(),
            label: millions(ends[0], (index < last).then_some(ends[1])),
            value,
        });
        found.distributions.push(Distribution {
            name: "area_by_value".into(),
            label: format!("Área por rango de {}", field.label.to_lowercase()),
            kind: Shape::Histogram,
            unit: Some("ha".into()),
            items: items.collect(),
            missing: None,
            note: None,
        });
    }
    Ok(found)
}

/// A range of prices in millions of pesos.
fn millions(low: i64, high: Option<i64>) -> String {
    let short = |value: i64| traza_kit::fmt::float(value as f64 / 1_000_000.0, 1);
    match high {
        Some(high) => format!("{} a {} millones", short(low), short(high)),
        None => format!("Más de {} millones", short(low)),
    }
}

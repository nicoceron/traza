//! How many people of the census live over each level of a hazard.

use std::sync::Arc;

use traza_kit::Result;

use super::{Circle, Distribution, Shape, Share, unknown_level};
use crate::{
    ground::Place,
    layers::Layer,
    shape::{Shape as Outline, degrees},
    store::{Edition, Question},
};

/// How the note begins when the hazard did not answer. The first one is written here, and the
/// others are in readings that the old application kept.
const SILENT: [&str; 4] =
    ["Exposición no disponible. ", "Exposición no disponible: ", "No disponible: ", "Pendiente: "];

impl Distribution {
    /// Why it could not be read, which is not the same as having nothing.
    pub fn unread(&self) -> Option<&str> {
        let note = self.note.as_deref()?;
        SILENT.iter().find_map(|opening| note.strip_prefix(opening))
    }
}

/// A hazard layer beside a census reading, or why it cannot be used now.
pub enum Hazard {
    Ready(Arc<Edition>),
    Unavailable(&'static Layer, String),
}

impl Hazard {
    pub fn layer(&self) -> &'static Layer {
        match self {
            Self::Ready(edition) => edition.layer,
            Self::Unavailable(layer, _) => layer,
        }
    }

    pub fn edition(&self) -> Option<&Edition> {
        match self {
            Self::Ready(edition) => Some(edition),
            Self::Unavailable(..) => None,
        }
    }

    /// People by level. Each block counts once, under the most severe zone that holds its place.
    pub(super) fn expose(
        &self,
        blocks: &[(Place, Option<f64>)],
        circle: Option<Circle>,
    ) -> Result<Distribution> {
        let layer = self.layer();
        let (items, note) = match self {
            Self::Unavailable(_, why) => (Vec::new(), format!("{}{why}", SILENT[0])),
            Self::Ready(edition) => (
                people(edition, blocks, circle)?,
                "Cada manzana cuenta en la zona más severa que contiene su punto interior.".into(),
            ),
        };
        Ok(Distribution {
            name: format!("exposure_{}", layer.id),
            label: format!("Personas (2018) por {}", layer.name.to_lowercase()),
            kind: Shape::Category,
            unit: Some("personas".into()),
            items,
            missing: None,
            note: Some(note),
        })
    }
}

fn people(
    edition: &Edition,
    blocks: &[(Place, Option<f64>)],
    circle: Option<Circle>,
) -> Result<Vec<Share>> {
    let layer = edition.layer;
    let levels = layer.precedence;
    let field = layer.known_field(layer.zone_category.unwrap_or_default())?;
    let mut order: Vec<usize> = (0..blocks.len()).collect();
    order.sort_by(|a, b| blocks[*a].0[1].total_cmp(&blocks[*b].0[1]));
    let places: Vec<Place> = order.iter().map(|index| blocks[*index].0).collect();
    // The last rank is outside of every zone.
    let mut ranks = vec![levels.len(); places.len()];
    let question = Question {
        within: circle.map(|circle| circle.bounds()),
        fields: &[&field.name],
        outlines: true,
        ..Question::default()
    };
    edition.features()?.visit(&question, |zone| {
        let Some(level) = zone.text(0) else { return Ok(()) };
        let rank = levels.iter().position(|known| *known == level).ok_or_else(unknown_level)?;
        for inside in holding(&zone.outline()?, &places) {
            ranks[inside] = ranks[inside].min(rank);
        }
        Ok(())
    })?;
    let mut found: Vec<Option<f64>> = vec![None; levels.len() + 1];
    for (rank, index) in ranks.into_iter().zip(order) {
        let people = found[rank].get_or_insert(0.0);
        *people += blocks[index].1.unwrap_or(0.0);
    }
    let shares = found.into_iter().enumerate().filter_map(|(rank, people)| {
        let (key, label) =
            levels.get(rank).map_or(("outside", "Fuera de zonas de amenaza"), |level| {
                (*level, field.meaning_of(level))
            });
        people.map(|value| Share { key: key.into(), label: label.into(), value })
    });
    Ok(shares.collect())
}

/// The places inside an outline. They come sorted from south to north, so each edge only looks at
/// the few that share its latitudes, however detailed the outline is.
fn holding(outline: &Outline, places: &[Place]) -> Vec<usize> {
    let mut inside = Vec::new();
    for polygon in &outline.0 {
        let mut crossed: Vec<usize> = Vec::new();
        for ring in polygon {
            let next = ring.iter().cycle().skip(1);
            for (from, to) in ring.iter().zip(next) {
                let (a, b) = (degrees(*from), degrees(*to));
                let (low, high) = (a[1].min(b[1]), a[1].max(b[1]));
                let first = places.partition_point(|place| place[1] < low);
                let last = places.partition_point(|place| place[1] < high);
                for (index, place) in places[first..last].iter().enumerate() {
                    let edge = (b[0] - a[0]) * (place[1] - a[1]) / (b[1] - a[1]) + a[0];
                    if place[0] < edge {
                        crossed.push(first + index);
                    }
                }
            }
        }
        // A place is inside when it crosses the outline an odd number of times.
        crossed.sort_unstable();
        let times = crossed.chunk_by(|a, b| a == b);
        inside.extend(times.filter(|times| !times.len().is_multiple_of(2)).map(|times| times[0]));
    }
    inside
}

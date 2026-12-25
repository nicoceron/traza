//! Counts by hexagon, for the scales at which single points would pile up. The cells are those of
//! H3, a public grid of the whole world.

use std::collections::HashMap;

use h3o::{CellIndex, LatLng, Resolution};
use serde::Serialize;
use traza_kit::{Error, Result};

use crate::{
    grid::Bounds,
    ground::Place,
    selection::{Circle, Filters, conditions, too_wide},
    store::{Edition, Question},
};

/// Most cells in one answer. The fullest ones come first.
const MOST: usize = 20_000;
/// Widest area of one answer, in degrees.
const WIDEST: f64 = 1.5;

#[derive(Debug, Clone, Serialize)]
pub struct Hexagons {
    pub layer_id: String,
    pub revision_id: String,
    pub resolution: u8,
    pub bbox: [f64; 4],
    pub circle: Option<Circle>,
    pub filters: Filters,
    /// Name of each cell and how many features fall in it.
    pub cells: Vec<(String, u64)>,
    pub total: u64,
    pub maximum: u64,
    pub truncated: bool,
}

/// Counts the features of an area by cell.
pub fn count(
    edition: &Edition,
    resolution: u8,
    area: Bounds,
    circle: Option<Circle>,
    filters: &Filters,
) -> Result<Hexagons> {
    let layer = edition.layer;
    if !layer.points {
        return Err(Error::invalid(
            "GEO_HEXBIN_UNSUPPORTED",
            "Esta capa no se cuenta por hexágonos.",
        ));
    }
    let size = Some(resolution).filter(|size| (6..=10).contains(size));
    let size = size.and_then(|size| Resolution::try_from(size).ok()).ok_or_else(|| {
        Error::invalid("GEO_RESOLUTION_INVALID", "Ese tamaño de hexágono no está disponible.")
    })?;
    if area.east - area.west > WIDEST || area.north - area.south > WIDEST {
        return Err(Error::invalid(
            "GEO_BBOX_TOO_LARGE",
            "El área es muy grande. Acerca el mapa para contar por hexágonos.",
        ));
    }
    if circle.is_some_and(|circle| circle.radius_m > f64::from(layer.max_radius_m)) {
        return Err(too_wide(layer));
    }
    let question =
        Question { within: Some(area), keep: conditions(layer, filters)?, ..Question::default() };
    let mut cells: HashMap<CellIndex, u64> = HashMap::new();
    edition.features()?.visit(&question, |found| {
        let place = found.place();
        if area.holds(place)
            && circle.is_none_or(|circle| circle.holds(place))
            && let Ok(place) = LatLng::new(place[1], place[0])
        {
            *cells.entry(place.to_cell(size)).or_default() += 1;
        }
        Ok(())
    })?;
    let mut cells: Vec<(String, u64)> =
        cells.into_iter().map(|(cell, count)| (cell.to_string(), count)).collect();
    cells.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    let truncated = cells.len() > MOST;
    cells.truncate(MOST);
    Ok(Hexagons {
        layer_id: layer.id.clone(),
        revision_id: edition.revision().into(),
        resolution,
        bbox: area.to_array(),
        circle,
        filters: filters.clone(),
        total: cells.iter().map(|(_, count)| count).sum(),
        maximum: cells.first().map_or(0, |(_, count)| *count),
        cells,
        truncated,
    })
}

/// Corners of a cell, with the first one repeated at the end.
pub fn corners(cell: &str) -> Option<Vec<Place>> {
    let cell: CellIndex = cell.parse().ok()?;
    let mut corners: Vec<Place> =
        cell.boundary().iter().map(|corner| [corner.lng(), corner.lat()]).collect();
    corners.push(*corners.first()?);
    Some(corners)
}

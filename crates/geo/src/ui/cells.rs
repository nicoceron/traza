//! Shapes the map asks for besides tiles: hexagons to look at many points from afar, and the
//! names of the zones.

use serde_json::{Value, json};
use traza_kit::{Error, Result};
use traza_web::{Caller, Json, Out, Path, axum::extract::RawQuery};
use url::form_urlencoded::Serializer;

use super::{
    legend::{ramp, ranges},
    view::{Asked, View},
};
use crate::{
    api::READ,
    grid::Bounds,
    hexagons::corners,
    layers::{CITIES, City, LAYERS, Layer, Reading},
    names,
    service::{Geo, Wanted, known},
};

/// Smallest scale of each size of hexagon, its number in the H3 grid and how much it covers.
const SIZES: [(f64, u8, &str); 3] =
    [(12.5, 9, "unas 11 hectáreas"), (11.0, 8, "unas 74 hectáreas"), (0.0, 7, "unos 5 km²")];
/// Most colours for the hexagons after the first one.
const COLORS: usize = 5;

/// Scales at which the hexagons change their size, from the farthest.
pub fn scales() -> [f64; 3] {
    let mut scales = SIZES.map(|(from, ..)| from);
    scales.reverse();
    scales
}

/// Where the script asks for the hexagons of a view. It adds the scale.
pub fn address(view: &View, revision: &str) -> String {
    let mut query = Serializer::new(String::new());
    query.append_pair("layer", &view.layer.id);
    query.append_pair("revision", revision);
    view.append_filters(&mut query);
    format!("/geo/hexagonos?{}", query.finish())
}

/// The box that holds every hexagon of a city, even those cut by its limits.
fn around(city: &City) -> Bounds {
    const MARGIN: f64 = 0.02;
    let [west, south, east, north] = city.bounds;
    Bounds {
        west: west - MARGIN,
        south: south - MARGIN,
        east: east + MARGIN,
        north: north + MARGIN,
    }
}

/// Where each colour begins: 1, and the last round numbers up to the fullest hexagon.
fn starts(most: u64) -> Vec<i64> {
    let most = i64::try_from(most).unwrap_or(i64::MAX);
    let round = (0..12).flat_map(|power| [1, 2, 5].map(|step: i64| step * 10_i64.pow(power)));
    let mut starts: Vec<i64> = round.take_while(|start| *start <= most).collect();
    let extra = starts.len().saturating_sub(COLORS + 1);
    if extra > 0 {
        starts.drain(1..=extra);
    }
    starts
}

/// What is counted in each hexagon of a layer.
fn counted(layer: &Layer) -> &'static str {
    if layer.reading == Reading::Events { "Siniestros" } else { "Sitios" }
}

/// Every hexagon of the city at one scale, with its colours. They are the same wherever the
/// person looks, so a colour never changes its meaning while the map moves.
pub async fn hexagons(caller: Caller, RawQuery(query): RawQuery) -> Out<Json<Value>> {
    caller.require(READ)?;
    let asked = Asked::read(query.as_deref());
    let layer = known(asked.one("layer").unwrap_or_default())?;
    let scale = asked.number("zoom").unwrap_or_default();
    let (_, size, name) = SIZES.into_iter().find(|(from, ..)| scale >= *from).unwrap_or(SIZES[2]);
    let wanted = Wanted {
        filters: View::read(&asked, layer).filters,
        revision: asked.one("revision").map(str::to_owned),
        ..Wanted::default()
    };
    let area = around(layer.city);
    let found = caller.get::<Geo>().hexagons(&caller, layer, size, area, &wanted).await?;
    let most = found.maximum.max(1);
    let features = found.cells.iter().filter_map(|(cell, count)| {
        Some(json!({
            "type": "Feature",
            "properties": { "count": count, "share": *count as f64 / most as f64 },
            "geometry": { "type": "Polygon", "coordinates": [corners(cell)?] },
        }))
    });
    let starts = starts(most);
    let labels = ranges(&starts, traza_kit::fmt::int);
    let classes = starts.iter().zip(labels).zip(ramp(starts.len()));
    let classes = classes
        .map(|((from, label), color)| json!({ "from": from, "label": label, "color": color }));
    Ok(Json(json!({
        "type": "FeatureCollection",
        "features": features.collect::<Vec<_>>(),
        "title": format!("{} en cada hexágono de {name}", counted(layer)),
        "classes": classes.collect::<Vec<_>>(),
    })))
}

/// The zones of a city with their names, to write them on the map.
pub async fn names(caller: Caller, Path(city): Path<String>) -> Out<Json<Value>> {
    caller.require(READ)?;
    Ok(Json(labels(&caller, &city)?))
}

fn labels(caller: &Caller, city: &str) -> Result<Value> {
    let city = CITIES.iter().find(|known| known.id == city);
    let city = city.ok_or_else(|| Error::missing("GEO_CITY_UNKNOWN", "Esa ciudad no existe."))?;
    let zones = LAYERS
        .iter()
        .filter(|layer| layer.reading == Reading::PopulationZones && layer.city.id == city.id);
    let mut features = Vec::new();
    for layer in zones {
        for zone in names::of(caller, layer)?.iter() {
            features.push(json!({
                "type": "Feature",
                "properties": { "name": zone.name },
                "geometry": { "type": "Point", "coordinates": zone.place },
            }));
        }
    }
    Ok(json!({ "type": "FeatureCollection", "features": features }))
}

//! The JSON contract of the layers and of the readings a person keeps.

use http::{Method, StatusCode, header};
use traza_cases::work::Revision;
use traza_kit::{Error, Result};
use traza_web::{
    Body, Caller, Created, Json, Key, Out, Path, Response, Routes,
    axum::{extract::RawQuery, response::IntoResponse},
};

use crate::{
    address::{self, Parameters},
    briefs::{self, Preview, Request, Save},
    catalog::{self, Catalog},
    grid::Bounds,
    hexagons::Hexagons,
    layers,
    selection::Selection,
    service::{Geo, known},
};

const GET: Method = Method::GET;
const POST: Method = Method::POST;
/// Permission to read any layer.
pub const READ: &str = "geography:read";

pub fn routes() -> Routes {
    Routes::new()
        .api(GET, "/v1/geo/catalog", "geo.catalog", catalog)
        .api(GET, "/v1/geo/layers/{layer_id}/tiles/{revision_id}/{z}/{x}/{y}", "geo.tile", tile)
        .api(GET, "/v1/geo/layers/{layer_id}/selection", "geo.selection", selection)
        .api(GET, "/v1/geo/layers/{layer_id}/hexbins", "geo.hexbins", hexagons)
        .api(POST, "/v1/geo-briefs/preview", "geo_briefs.preview", preview)
        .api(POST, "/v1/geo-briefs", "geo_briefs.save", save)
}

async fn catalog(caller: Caller, RawQuery(query): RawQuery) -> Out<Json<Catalog>> {
    caller.require(READ)?;
    Parameters::none(query.as_deref())?;
    Ok(Json(catalog::catalog(&caller)?))
}

/// The state of a layer is asked every time, so a tile never outlives a decision to pause it.
async fn tile(
    caller: Caller,
    Path([layer, revision, z, x, y]): Path<[String; 5]>,
    RawQuery(query): RawQuery,
) -> Out<Response> {
    caller.require(READ)?;
    address::layer_named(&layer)?;
    address::revision_named(&revision)?;
    let square = [
        address::whole(&z, "z", 20)?,
        address::whole(&x, "x", 1_048_575)?,
        address::whole(&y, "y", 1_048_575)?,
    ];
    Parameters::none(query.as_deref())?;
    let layer = layers::find(&layer)
        .ok_or_else(|| Error::missing("GEO_LAYER_NOT_FOUND", "Esa capa no existe."))?;
    let tile = caller.get::<Geo>().tile(&caller, layer, &revision, square).await?;
    let fresh = (header::CACHE_CONTROL, "no-store");
    Ok(match tile {
        None => (StatusCode::NO_CONTENT, [fresh]).into_response(),
        Some(tile) => {
            let kind = (header::CONTENT_TYPE, "application/vnd.mapbox-vector-tile");
            let packed = (header::CONTENT_ENCODING, "gzip");
            ([fresh, kind, packed], tile.packed.clone()).into_response()
        }
    })
}

async fn selection(
    caller: Caller,
    Path(layer): Path<String>,
    RawQuery(query): RawQuery,
) -> Out<Json<Selection>> {
    caller.require(READ)?;
    address::layer_named(&layer)?;
    let layer = known(&layer)?;
    let wanted = Parameters::of_layer(layer, query.as_deref(), &[])?.wanted(layer)?;
    let found = caller.get::<Geo>().select(&caller, layer, &wanted).await?;
    Ok(Json(Selection::clone(&found)))
}

async fn hexagons(
    caller: Caller,
    Path(layer): Path<String>,
    RawQuery(query): RawQuery,
) -> Out<Json<Hexagons>> {
    caller.require(READ)?;
    address::layer_named(&layer)?;
    let layer = known(&layer)?;
    let others = ["resolution", "west", "south", "east", "north"];
    let asked = Parameters::of_layer(layer, query.as_deref(), &others)?;
    let resolution = asked.number("resolution", 5.0, 10.0)?;
    if resolution.fract() != 0.0 {
        return Err(
            Error::validation(Some("resolution".into()), "REQUEST_VALIDATION_FAILED").into()
        );
    }
    let area = area(&asked)?;
    let wanted = asked.wanted(layer)?;
    let geo = caller.get::<Geo>();
    let found = geo.hexagons(&caller, layer, resolution as u8, area, &wanted).await?;
    Ok(Json(Hexagons::clone(&found)))
}

fn area(asked: &Parameters) -> Result<Bounds> {
    let area = Bounds {
        west: asked.number("west", -180.0, 180.0)?,
        south: asked.number("south", -85.0, 85.0)?,
        east: asked.number("east", -180.0, 180.0)?,
        north: asked.number("north", -85.0, 85.0)?,
    };
    if area.west < area.east && area.south < area.north {
        return Ok(area);
    }
    Err(Error::invalid("GEO_BBOX_INVALID", "El área termina antes de donde empieza."))
}

fn closed(query: Option<&str>) -> Result<()> {
    if query.is_none_or(str::is_empty) {
        return Ok(());
    }
    Err(Error::invalid("QUERY_PARAMETER_INVALID", "Este envío no recibe datos en la dirección."))
}

async fn preview(
    caller: Caller,
    RawQuery(query): RawQuery,
    Body(body): Body<Request>,
) -> Out<Json<Preview>> {
    closed(query.as_deref())?;
    Ok(Json(briefs::preview(&caller, &body).await?))
}

async fn save(
    caller: Caller,
    RawQuery(query): RawQuery,
    Key(key): Key,
    Body(body): Body<Save>,
) -> Out<Created<Revision>> {
    closed(query.as_deref())?;
    Ok(Created(briefs::save(&caller, &key, &body).await?))
}

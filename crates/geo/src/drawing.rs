//! Draws one tile of a layer from the rows of its edition.

use traza_kit::Result;

use crate::{
    grid::{Bounds, world},
    layers::{Layer, Stored},
    store::{Features, Question},
    tile::{Canvas, MARGIN_PART, Tile, Value},
};

/// The part of a layer that falls in a square of the map. `None` when there is nothing in it.
pub fn draw(features: &Features, z: u8, x: u32, y: u32) -> Result<Option<Tile>> {
    let layer = features.layer;
    let drawn: Vec<_> = layer.drawn().collect();
    let names: Vec<&str> = drawn.iter().map(|field| field.name.as_str()).collect();
    let margin = if layer.points { 0.0 } else { MARGIN_PART };
    let question = Question {
        within: Some(Bounds::of_tile(z, x, y, margin)),
        fields: &names,
        outlines: true,
        ..Question::default()
    };
    let mut canvas = Canvas::new(z, x, y, &names);
    features.visit(&question, |found| {
        let values: Vec<Option<Value>> = drawn
            .iter()
            .enumerate()
            .map(|(index, field)| match field.stored {
                Stored::Text | Stored::Date => {
                    found.text(index).map(|text| Value::Text(text.to_owned()))
                }
                Stored::Decimal => found.number(index).map(Value::Decimal),
                _ => found.whole(index).map(Value::Whole),
            })
            .collect();
        if layer.points {
            canvas.point(found.id(), found.place(), &values);
        } else {
            canvas.area(found.id(), &found.outline()?, found.place(), &values);
        }
        Ok(())
    })?;
    canvas.finish(layer.tile_layer)
}

/// Squares of one scale that a box touches, with the margin of its drawing.
pub fn squares(layer: &Layer, bounds: &Bounds, z: u8) -> impl Iterator<Item = (u32, u32)> + use<> {
    let count = 1_u32 << z;
    let margin = if layer.points { 0.0 } else { MARGIN_PART };
    let index =
        move |part: f64| (part * f64::from(count)).floor().clamp(0.0, f64::from(count - 1)) as u32;
    let margin = margin / f64::from(count);
    let [left, top] = world([bounds.west, bounds.north]);
    let [right, bottom] = world([bounds.east, bounds.south]);
    let rows = index(top - margin)..=index(bottom + margin);
    let columns = index(left - margin)..=index(right + margin);
    columns.flat_map(move |x| rows.clone().map(move |y| (x, y)))
}

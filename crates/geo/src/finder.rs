//! What the search box of the application finds in the map: layers, zones and facilities.

use traza_kit::{Result, text};
use traza_web::{Caller, Finder, Hit};

use crate::{
    api::READ,
    layers::{LAYERS, Layer, Reading},
    names::{self, Named},
    service::{Geo, Standing},
    ui::view::View,
};

/// Finds places by their name and layers by what they are about.
pub struct Places;

impl Finder for Places {
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        if !caller.can(READ) {
            return Ok(Vec::new());
        }
        let mut hits = Vec::new();
        for named in names::find(caller, None, query, limit)? {
            if let Some(layer) = shown_in(caller, &named)? {
                hits.push(Hit {
                    group: "Lugares del mapa",
                    detail: format!("{}, {}", named.kind, named.layer.city.name),
                    href: View::open(layer).at(named.place).address(),
                    title: named.name,
                });
            }
        }
        hits.extend(about(caller, query, limit)?);
        Ok(hits)
    }
}

fn is_ready(caller: &Caller, layer: &'static Layer) -> Result<bool> {
    Ok(matches!(caller.get::<Geo>().standing(caller, layer)?, Standing::Ready(_)))
}

/// The layer that says the most about a place: who lives there, if the census is here.
fn shown_in(caller: &Caller, named: &Named) -> Result<Option<&'static Layer>> {
    let census = LAYERS.iter().find(|layer| {
        layer.reading == Reading::CensusBlocks && layer.city.id == named.layer.city.id
    });
    for layer in census.into_iter().chain([named.layer]) {
        if is_ready(caller, layer)? {
            return Ok(Some(layer));
        }
    }
    Ok(None)
}

/// Layers with every word of the text in their name, their subject or their city.
fn about(caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
    let words = text::words(query);
    let mut hits = Vec::new();
    if words.is_empty() {
        return Ok(hits);
    }
    for layer in LAYERS.iter() {
        let known = [&layer.name, layer.theme.label(), layer.city.name, "mapa"].join(" ");
        let known = text::words(&known);
        let fits = words.iter().all(|word| known.iter().any(|known| known.starts_with(word)));
        if fits && hits.len() < limit && is_ready(caller, layer)? {
            hits.push(Hit {
                group: "Capas del mapa",
                title: layer.name.clone(),
                detail: layer.city.name.into(),
                href: View::open(layer).address(),
            });
        }
    }
    Ok(hits)
}

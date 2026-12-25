//! Places with a name: the zones of the population projection and the facilities. They are what a
//! person can look for here, because no layer brings street addresses.

use std::sync::Arc;

use traza_kit::{Result, text};
use traza_web::App;

use crate::{
    grid::Bounds,
    ground::{self, Place},
    layers::{City, LAYERS, Layer, Reading},
    selection::Circle,
    service::{Geo, Standing, blocking},
    store::{Edition, Question},
};

/// Words that stay in small letters in the middle of a name.
const SMALL: [&str; 9] = ["de", "del", "la", "las", "el", "los", "y", "en", "al"];
/// Initials that people write in capitals.
const INITIALS: [&str; 12] =
    ["CAI", "CAMI", "CAPS", "CDC", "EPS", "ESE", "ICBF", "IED", "IPS", "SENA", "UPA", "UPZ"];

/// Something with a name and a place.
#[derive(Debug, Clone)]
pub struct Named {
    pub layer: &'static Layer,
    pub name: String,
    /// What it is, such as `Zona` or `Salud`.
    pub kind: String,
    pub place: Place,
    /// The name without accents or capitals, with a space before every word.
    folded: String,
}

/// Sources write many names in capitals. This gives them back their usual letters.
pub fn readable(name: &str) -> String {
    let name = name.split_whitespace().collect::<Vec<_>>().join(" ");
    if name.chars().any(char::is_lowercase) {
        return name;
    }
    let word = |(index, word): (usize, &str)| {
        if INITIALS.contains(&word.trim_matches(|c: char| !c.is_alphanumeric())) {
            return word.to_owned();
        }
        let small = word.to_lowercase();
        if index > 0 && SMALL.contains(&small.as_str()) {
            return small;
        }
        let first = small.find(char::is_alphabetic).unwrap_or(0);
        let (before, rest) = small.split_at(first);
        let mut letters = rest.chars();
        let raised = letters.next().map(char::to_uppercase).into_iter().flatten();
        before.chars().chain(raised).chain(letters).collect()
    };
    name.split(' ').enumerate().map(word).collect::<Vec<String>>().join(" ")
}

/// Every name of an edition. `None` for the layers that have none.
fn list(edition: &Edition) -> Result<Vec<Named>> {
    let fields: &[&str] = match edition.layer.reading {
        Reading::PopulationZones => &["upz_name"],
        Reading::Sites => &["name", "group"],
        _ => return Ok(Vec::new()),
    };
    let mut names = Vec::new();
    edition.features()?.visit(&Question { fields, ..Question::default() }, |found| {
        if let Some(name) = found.text(0) {
            let kind = match fields {
                [_, _] => found.text(1).map_or_else(|| "Equipamiento".into(), readable),
                _ => "Zona".into(),
            };
            let name = readable(name);
            let folded = text::words(&name).iter().flat_map(|word| [" ", word]).collect();
            names.push(Named { layer: edition.layer, name, kind, place: found.place(), folded });
        }
        Ok(())
    })?;
    names.sort_by(|a, b| a.folded.cmp(&b.folded));
    Ok(names)
}

/// The names of a layer, if it can be read now.
pub fn of(app: &App, layer: &'static Layer) -> Result<Arc<Vec<Named>>> {
    let geo = app.get::<Geo>();
    let Standing::Ready(edition) = geo.standing(app, layer)? else { return Ok(Arc::default()) };
    let key = format!("{}/{}", layer.id, edition.revision());
    if let Some(names) = geo.names.get(&key) {
        return Ok(names);
    }
    let names = Arc::new(blocking(|| list(&edition))?);
    geo.names.put(key, names.clone(), 1);
    Ok(names)
}

fn named_layers(city: Option<&'static City>) -> impl Iterator<Item = &'static Layer> {
    LAYERS.iter().filter(move |layer| {
        matches!(layer.reading, Reading::PopulationZones | Reading::Sites)
            && city.is_none_or(|city| layer.city.id == city.id)
    })
}

/// Whether some layer of a city has names, loaded or not.
pub fn any(city: &'static City) -> bool {
    named_layers(Some(city)).next().is_some()
}

/// Names in which some word begins like each word of the text. The ones that begin like the text
/// itself come first, and zones before facilities.
pub fn find(
    app: &App,
    city: Option<&'static City>,
    looked: &str,
    limit: usize,
) -> Result<Vec<Named>> {
    let words: Vec<String> =
        text::words(looked).into_iter().map(|word| format!(" {word}")).collect();
    let whole = words.concat();
    let mut found = Vec::new();
    if whole.trim().len() < 2 {
        return Ok(found);
    }
    for layer in named_layers(city) {
        let names = of(app, layer)?;
        let fits = |named: &&Named| words.iter().all(|word| named.folded.contains(word.as_str()));
        found.extend(names.iter().filter(fits).cloned());
    }
    found.sort_by_key(|named| {
        (!named.folded.starts_with(&whole), named.layer.reading != Reading::PopulationZones)
    });
    found.truncate(limit);
    Ok(found)
}

/// The zone of the city that holds a place, by its name.
pub fn zone(app: &App, city: &'static City, place: Place) -> Result<Option<String>> {
    let layer = named_layers(Some(city)).find(|layer| layer.reading == Reading::PopulationZones);
    let Some(layer) = layer else { return Ok(None) };
    let Standing::Ready(edition) = app.get::<Geo>().standing(app, layer)? else { return Ok(None) };
    let [lon, lat] = place;
    let question = Question {
        within: Some(Bounds { west: lon, south: lat, east: lon, north: lat }),
        fields: &["upz_name"],
        outlines: true,
        ..Question::default()
    };
    let mut name = None;
    blocking(|| {
        edition.features()?.visit(&question, |zone| {
            if name.is_none() && zone.outline()?.holds(place) {
                name = zone.text(0).map(readable);
            }
            Ok(())
        })
    })?;
    Ok(name)
}

/// Facilities inside a circle with their distance to its centre in metres, the nearest first.
pub fn near(app: &App, layer: &'static Layer, circle: Circle) -> Result<Vec<(Named, f64)>> {
    let names = of(app, layer)?;
    let inside = names.iter().filter_map(|named| {
        let apart = ground::distance(circle.center(), named.place);
        (apart <= circle.radius_m).then(|| (named.clone(), apart))
    });
    let mut near: Vec<_> = inside.collect();
    near.sort_by(|a, b| a.1.total_cmp(&b.1));
    Ok(near)
}

//! What the address of the page asks to see.
//!
//! An address may be old, shared or written by hand, so nothing in it is an error: numbers are
//! kept within what the layer allows, and what cannot be understood falls back to how the layer
//! opens.

use traza_kit::choice;
use url::form_urlencoded::{self, Serializer};

use crate::{
    ground::Place,
    layers::{Ask, Filter, Layer, Reading},
    selection::{Circle, Filters},
    service::Wanted,
};

choice! {
    /// The parts of the page.
    pub enum Tab {
        Map = "map" => "Mapa",
        Table = "table" => "Lectura sin mapa",
        Layers = "review" => "Capas",
    }
}

/// Smallest change of a radius, in metres.
pub const STEP: u32 = 50;
/// Metres in one degree of latitude.
const DEGREE: f64 = 111_195.0;

/// The names and values of an address, as they came.
pub struct Asked(Vec<(String, String)>);

impl Asked {
    pub fn read(query: Option<&str>) -> Self {
        let pairs = form_urlencoded::parse(query.unwrap_or_default().as_bytes()).into_owned();
        Self(pairs.filter(|(_, value)| !value.trim().is_empty()).take(200).collect())
    }

    pub fn one(&self, name: &str) -> Option<&str> {
        self.0.iter().find(|(key, _)| key == name).map(|(_, value)| value.trim())
    }

    pub fn all<'a>(&'a self, name: &'a str) -> impl Iterator<Item = &'a str> {
        self.0.iter().filter(move |(key, _)| key == name).map(|(_, value)| value.trim())
    }

    pub fn number(&self, name: &str) -> Option<f64> {
        self.one(name)?.parse().ok().filter(|value: &f64| value.is_finite())
    }

    pub fn tab(&self) -> Tab {
        self.one("tab").and_then(Tab::parse).unwrap_or(Tab::Map)
    }
}

/// A place with six decimals, about ten centimetres. `None` when it is not on the map.
fn place(lon: f64, lat: f64) -> Option<Place> {
    let six = |value: f64| (value * 1e6).round() / 1e6;
    (lon.abs() <= 180.0 && lat.abs() <= 85.0).then(|| [six(lon), six(lat)])
}

/// Two numbers in the forms people copy, such as `4.6097, -74.0817` or `4,6097 -74,0817`.
pub fn pair(text: &str) -> Option<(f64, f64)> {
    let apart: Vec<&str> = text
        .split(|c: char| c == ';' || c.is_whitespace())
        .filter(|part| !part.is_empty())
        .collect();
    let (first, second) = match apart[..] {
        [one] => one.split_once(',')?,
        [first, second] => (first, second),
        _ => return None,
    };
    let number = |part: &str| -> Option<f64> {
        part.trim_end_matches([',', '°']).replace(',', ".").parse().ok()
    };
    Some((number(first)?, number(second)?))
}

/// The place that two numbers name. In Colombia the latitude is between 5 south and 14 north, so
/// their order is never a doubt.
pub fn coordinates(text: &str) -> Option<Place> {
    let (first, second) = pair(text)?;
    let known = |lon: f64, lat: f64| {
        ((-82.0..=-66.0).contains(&lon) && (-5.0..=14.0).contains(&lat)).then_some((lon, lat))
    };
    let (lon, lat) = known(second, first).or_else(|| known(first, second))?;
    place(lon, lat)
}

/// A part of one layer, and how to look at it.
#[derive(Debug, Clone, PartialEq)]
pub struct View {
    pub tab: Tab,
    pub layer: &'static Layer,
    /// Reads the whole layer. The circle is remembered for when the person wants it back.
    pub whole: bool,
    pub place: Place,
    pub radius_m: u32,
    pub filters: Filters,
    /// First place of a comparison. The circle is the second one.
    pub from: Option<Place>,
    /// What the person is looking for by name.
    pub search: String,
}

/// Smallest and largest radius the page offers for a layer.
pub fn radii(layer: &Layer) -> (u32, u32) {
    (if layer.reading == Reading::Buildings { 100 } else { 200 }, layer.max_radius_m)
}

/// The two ends of a range as they are kept in a filter.
fn ends(values: &[String]) -> Option<(i64, i64)> {
    let [low, high] = values else { return None };
    Some((low.parse().ok()?, high.parse().ok()?))
}

impl View {
    /// How a layer opens when nobody says more.
    pub fn open(layer: &'static Layer) -> Self {
        let (whole, radius_m) = match layer.reading {
            Reading::Events => (true, 500),
            // A zone has several square kilometres, so a small circle would hold none.
            Reading::PopulationZones => (true, 2000),
            Reading::Buildings => (false, 250),
            _ => (false, 500),
        };
        Self {
            tab: Tab::Map,
            layer,
            whole,
            place: layer.city.center,
            radius_m,
            filters: filters(&Asked(Vec::new()), layer),
            from: None,
            search: String::new(),
        }
    }

    pub fn read(asked: &Asked, layer: &'static Layer) -> Self {
        let opening = Self::open(layer);
        let given = asked.number("lon").zip(asked.number("lat"));
        let given = given.and_then(|(lon, lat)| place(lon, lat));
        let whole = match asked.one("alcance") {
            Some("capa") => true,
            Some(_) => false,
            None => given.is_none() && opening.whole,
        };
        let radius = asked.number("radius_m").map_or(opening.radius_m, |radius| radius as u32);
        let from = asked.one("a").and_then(|text| {
            let (lon, lat) = text.split_once(',')?;
            place(lon.parse().ok()?, lat.parse().ok()?)
        });
        Self {
            tab: asked.tab(),
            whole,
            place: given.unwrap_or(opening.place),
            radius_m: within(layer, radius),
            filters: filters(asked, layer),
            from: from.filter(|_| !whole),
            search: asked.one("buscar").unwrap_or_default().chars().take(80).collect(),
            ..opening
        }
    }

    pub fn circle(&self) -> Option<Circle> {
        (!self.whole).then(|| self.circle_at(self.place))
    }

    /// The first circle of a comparison, once the second one is somewhere else.
    pub fn first(&self) -> Option<Circle> {
        self.from.filter(|from| !self.whole && *from != self.place).map(|from| self.circle_at(from))
    }

    fn circle_at(&self, [lon, lat]: Place) -> Circle {
        Circle { lon, lat, radius_m: f64::from(self.radius_m) }
    }

    pub fn wanted(&self) -> Wanted {
        Wanted { circle: self.circle(), filters: self.filters.clone(), ..Wanted::default() }
    }

    /// Smallest and largest value a range keeps now.
    pub fn span(&self, filter: &Filter, all: (i64, i64)) -> (i64, i64) {
        self.filters.get(filter.name).and_then(|values| ends(values)).unwrap_or(all)
    }

    /// The same circle around another place.
    pub fn at(&self, [lon, lat]: Place) -> Self {
        let place = place(lon, lat).unwrap_or(self.place);
        Self { place, whole: false, search: String::new(), ..self.clone() }
    }

    /// The same circle some metres to the east and to the north.
    pub fn moved(&self, east: f64, north: f64) -> Self {
        let [lon, lat] = self.place;
        let wide = DEGREE * lat.to_radians().cos();
        self.at([lon + east / wide, lat + north / DEGREE])
    }

    /// Another layer of the same city, around the same place.
    pub fn on(&self, layer: &'static Layer) -> Self {
        let opening = Self::open(layer);
        Self {
            tab: self.tab,
            whole: self.whole && opening.whole,
            place: self.place,
            radius_m: if self.whole { opening.radius_m } else { within(layer, self.radius_m) },
            from: self.from.filter(|_| !self.whole),
            ..opening
        }
    }

    pub fn shown_as(&self, tab: Tab) -> Self {
        Self { tab, search: String::new(), ..self.clone() }
    }

    pub fn compared_from(&self, from: Option<Place>) -> Self {
        Self { from, search: String::new(), ..self.clone() }
    }

    /// The same part of every place of the layer.
    pub fn everywhere(&self) -> Self {
        Self { whole: true, from: None, search: String::new(), ..self.clone() }
    }

    /// The same places, as the layer opens. `None` when nothing was changed.
    pub fn unfiltered(&self) -> Option<Self> {
        let filters = Self::open(self.layer).filters;
        (filters != self.filters).then(|| Self { filters, search: String::new(), ..self.clone() })
    }

    /// The parameters that open this same view.
    pub fn query(&self) -> String {
        let mut out = Serializer::new(String::new());
        if self.tab != Tab::Map {
            out.append_pair("tab", self.tab.as_str());
        }
        out.append_pair("layer", &self.layer.id);
        if self.whole {
            out.append_pair("alcance", "capa");
        } else {
            out.append_pair("lon", &self.place[0].to_string());
            out.append_pair("lat", &self.place[1].to_string());
            out.append_pair("radius_m", &self.radius_m.to_string());
        }
        self.append_filters(&mut out);
        if let Some([lon, lat]) = self.from {
            out.append_pair("a", &format!("{lon},{lat}"));
        }
        out.finish()
    }

    /// Only what differs from how the layer opens.
    pub fn append_filters(&self, out: &mut Serializer<'_, String>) {
        for filter in self.layer.filters() {
            match filter.ask {
                Ask::Range(least, most) => {
                    let (low, high) = self.span(&filter, (least, most));
                    if (low, high) != filter.default.unwrap_or((least, most)) {
                        out.append_pair(&format!("{}_from", filter.name), &low.to_string());
                        out.append_pair(&format!("{}_to", filter.name), &high.to_string());
                    }
                }
                Ask::Set(_) => {
                    for value in self.filters.get(filter.name).into_iter().flatten() {
                        out.append_pair(filter.name, value);
                    }
                }
            }
        }
    }

    pub fn address(&self) -> String {
        format!("/geo?{}", self.query())
    }
}

/// The nearest radius the page offers.
fn within(layer: &Layer, radius: u32) -> u32 {
    let (least, most) = radii(layer);
    (radius.clamp(least, most) + STEP / 2) / STEP * STEP
}

fn filters(asked: &Asked, layer: &Layer) -> Filters {
    let mut chosen = Filters::new();
    for filter in layer.filters() {
        match filter.ask {
            Ask::Range(least, most) => {
                let end = |name: &str, usual: i64| {
                    let value = asked.number(&format!("{}_{name}", filter.name));
                    value.map_or(usual, |value| value as i64).clamp(least, most)
                };
                let (low, high) = filter.default.unwrap_or((least, most));
                let (from, to) = (end("from", low), end("to", high));
                let (low, high) = (from.min(to), from.max(to));
                if (low, high) != (least, most) {
                    chosen.insert(filter.name.into(), vec![low.to_string(), high.to_string()]);
                }
            }
            Ask::Set(options) => {
                let marked: Vec<String> = options
                    .iter()
                    .filter(|(key, _)| asked.all(filter.name).any(|value| value == *key))
                    .map(|(key, _)| (*key).to_owned())
                    .collect();
                if !marked.is_empty() && marked.len() < options.len() {
                    chosen.insert(filter.name.into(), marked);
                }
            }
        }
    }
    chosen
}

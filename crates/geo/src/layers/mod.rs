//! What is known about each layer before reading it: its source, the columns it keeps, what they
//! mean, and how it may be drawn, counted and filtered.
//!
//! These definitions are reviewed by hand. Their digest travels in every published edition, so an
//! edition built under an older definition is recognised and retired.

mod bogota;
mod census;
mod population;
mod zones;

use std::sync::LazyLock;

use chrono::{Datelike, NaiveDate};
use serde_json::{Map, Value, json};
use traza_kit::{Error, Result, choice};

pub use population::{AGES, Table, total_of};

/// A city with layers. The bounds are a generous envelope that only refuses misplaced geometry;
/// they are not an official limit.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct City {
    pub id: &'static str,
    pub name: &'static str,
    pub divipola: &'static str,
    /// West, south, east and north.
    pub bounds: [f64; 4],
    pub center: [f64; 2],
}

pub static CITIES: [City; 5] = [
    City {
        id: "bogota",
        name: "Bogotá D.C.",
        divipola: "11001",
        bounds: [-74.50, 3.70, -73.95, 4.87],
        center: [-74.0817, 4.6097],
    },
    City {
        id: "medellin",
        name: "Medellín",
        divipola: "05001",
        bounds: [-75.75, 6.12, -75.42, 6.42],
        center: [-75.5736, 6.2442],
    },
    City {
        id: "cali",
        name: "Santiago de Cali",
        divipola: "76001",
        bounds: [-76.76, 3.25, -76.42, 3.56],
        center: [-76.5320, 3.4516],
    },
    City {
        id: "barranquilla",
        name: "Barranquilla",
        divipola: "08001",
        bounds: [-74.90, 10.85, -74.72, 11.08],
        center: [-74.7964, 10.9685],
    },
    City {
        id: "bucaramanga",
        name: "Bucaramanga",
        divipola: "68001",
        bounds: [-73.21, 7.03, -73.03, 7.20],
        center: [-73.1198, 7.1193],
    },
];

const BOGOTA: &City = &CITIES[0];

choice! {
    /// What a layer is about. The order is the order of the page.
    pub enum Theme {
        Population = "population" => "Población",
        Buildings = "buildings" => "Construcciones",
        RoadSafety = "road_safety" => "Seguridad vial",
        Land = "land" => "Suelo y valor",
        Hazard = "hazard" => "Amenazas",
        Facilities = "facilities" => "Equipamientos",
    }
}

choice! {
    /// How the features of a layer add up.
    pub enum Reading {
        CensusBlocks = "census_blocks" => "Manzanas censales",
        PopulationZones = "population_zones" => "Zonas de proyección de población",
        Buildings = "buildings" => "Construcciones",
        Events = "events" => "Hechos con fecha",
        Zones = "zones" => "Zonas",
        Sites = "sites" => "Sitios",
    }
}

choice! {
    /// What a column holds.
    pub enum Meaning {
        Count = "count" => "Conteo",
        Measure = "measure" => "Medida",
        Category = "category" => "Categoría",
        Date = "date" => "Fecha",
        Hour = "hour" => "Hora",
        Code = "code" => "Código",
        Flag = "flag" => "Sí o no",
    }
}

choice! {
    /// How a column is stored.
    pub enum Stored {
        Text = "VARCHAR" => "Texto",
        Small = "SMALLINT" => "Entero",
        Integer = "INTEGER" => "Entero",
        Big = "BIGINT" => "Entero",
        Decimal = "DOUBLE" => "Decimal",
        Date = "DATE" => "Fecha",
    }
}

impl Stored {
    pub const fn is_whole(self) -> bool {
        matches!(self, Self::Small | Self::Integer | Self::Big)
    }
    pub const fn is_number(self) -> bool {
        self.is_whole() || matches!(self, Self::Decimal)
    }
}

choice! {
    /// A column that is worked out from another one.
    pub enum Derived {
        Hour = "hour_of_text" => "Hora del texto",
        Weekday = "weekday_of_date" => "Día de la semana de la fecha",
        Month = "year_month_of_date" => "Mes de la fecha",
    }
}

/// Code of the source and the text people read.
pub type Categories = &'static [(&'static str, &'static str)];

/// One column of a layer.
#[derive(Debug, Clone, PartialEq)]
pub struct Field {
    /// Name of the column at the source.
    pub source: String,
    pub name: String,
    pub meaning: Meaning,
    pub stored: Stored,
    pub label: String,
    pub unit: Option<&'static str>,
    /// Values outside are treated as not published, and counted.
    pub range: Option<(i64, i64)>,
    pub categories: Categories,
    /// Whether the value travels in the drawing. Everything else never leaves the server.
    pub drawn: bool,
    pub derived: Option<Derived>,
}

impl Field {
    pub fn new(
        source: impl Into<String>,
        name: impl Into<String>,
        meaning: Meaning,
        stored: Stored,
        label: impl Into<String>,
    ) -> Self {
        Self {
            source: source.into(),
            name: name.into(),
            meaning,
            stored,
            label: label.into(),
            unit: None,
            range: None,
            categories: &[],
            drawn: false,
            derived: None,
        }
    }

    #[must_use]
    fn unit(mut self, unit: &'static str) -> Self {
        self.unit = Some(unit);
        self
    }
    #[must_use]
    fn range(mut self, low: i64, high: i64) -> Self {
        self.range = Some((low, high));
        self
    }
    #[must_use]
    fn categories(mut self, categories: Categories) -> Self {
        self.categories = categories;
        self
    }
    #[must_use]
    fn drawn(mut self) -> Self {
        self.drawn = true;
        self
    }
    #[must_use]
    fn derived(mut self, from: Derived) -> Self {
        self.derived = Some(from);
        self
    }

    /// What people read for a stored value.
    pub fn meaning_of<'a>(&'a self, value: &'a str) -> &'a str {
        self.categories.iter().find(|(key, _)| *key == value).map_or(value, |(_, label)| label)
    }

    fn definition(&self) -> Value {
        json!({
            "source": self.source,
            "name": self.name,
            "kind": self.meaning,
            "sql_type": self.stored,
            "label": self.label,
            "unit": self.unit,
            "minimum": self.range.map(|(low, _)| low),
            "maximum": self.range.map(|(_, high)| high),
            "categories": pairs(self.categories),
            "missing_values": [],
            "tile": self.drawn,
            "transform": self.derived,
        })
    }
}

/// Something to know about a reading. First the reviewed text, which is kept with the figures,
/// and then the same for somebody who does not make maps.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Note(pub &'static str, pub &'static str);

impl Note {
    /// What the pages say instead of a reviewed text.
    pub fn plainly<'a>(notes: &[Self], text: &'a str) -> &'a str {
        notes.iter().find(|known| known.0 == text).map_or(text, |known| known.1)
    }
}

/// Where the features of a layer come from: one map service that answers in pages.
#[derive(Debug, Clone, PartialEq)]
pub struct Source {
    pub service_url: String,
    pub scope_filter: String,
    pub title: String,
    pub publisher: &'static str,
    pub landing_page: &'static str,
    pub terms_url: Option<&'static str>,
    pub content_period: &'static str,
    pub content_date: Option<NaiveDate>,
    /// Name of the network rule that lets this source through.
    pub host_policy: &'static str,
    pub page_size: u32,
    /// Detail the source may drop, in metres, for borders drawn at centimetre scale.
    pub offset_m: Option<f64>,
}

/// One layer of one city.
#[derive(Debug, Clone, PartialEq)]
pub struct Layer {
    pub id: String,
    pub city: &'static City,
    pub theme: Theme,
    pub reading: Reading,
    /// Published title, kept in every edition.
    pub title: String,
    /// What the pages call it.
    pub name: String,
    /// Published description, kept in every edition.
    pub description: String,
    /// What the pages say of it.
    pub about: String,
    pub points: bool,
    pub source: Source,
    pub fields: Vec<Field>,
    pub tile_layer: &'static str,
    pub zooms: &'static [u8],
    pub notes: Vec<Note>,
    pub max_radius_m: u32,
    /// How many features a reading may list. Zero when it never lists them.
    pub id_limit: usize,
    pub map_field: &'static str,
    pub breaks: &'static [i64],
    pub zone_category: Option<&'static str>,
    pub zone_value: Option<&'static str>,
    pub value_edges: &'static [i64],
    /// Categories from the most to the least severe.
    pub precedence: &'static [&'static str],
    pub table: Option<&'static Table>,
}

impl Layer {
    pub fn field(&self, name: &str) -> Option<&Field> {
        self.fields.iter().find(|field| field.name == name)
    }

    /// A column that the definition is known to have.
    pub fn known_field(&self, name: &str) -> Result<&Field> {
        self.field(name)
            .ok_or_else(|| Error::internal(format!("layer {} has no column {name}", self.id)))
    }

    /// Columns this layer asks its map service for.
    pub fn source_columns(&self) -> Vec<String> {
        let mut names: Vec<String> = Vec::new();
        match self.table {
            Some(table) => names.extend([table.code_field, table.name_field].map(str::to_owned)),
            None => {
                for field in &self.fields {
                    if !names.contains(&field.source) {
                        names.push(field.source.clone());
                    }
                }
            }
        }
        names
    }

    pub fn drawn(&self) -> impl Iterator<Item = &Field> {
        self.fields.iter().filter(|field| field.drawn)
    }

    pub fn min_zoom(&self) -> u8 {
        self.zooms.first().copied().unwrap_or(0)
    }
    pub fn max_zoom(&self) -> u8 {
        self.zooms.last().copied().unwrap_or(0)
    }

    pub fn is_hazard(&self) -> bool {
        self.theme == Theme::Hazard
    }

    /// Where the published figures come from. For a projection that is its table, not its limits.
    pub fn described_source(&self) -> Value {
        self.table.map_or_else(|| self.source.describe(), Table::describe)
    }

    /// Digest of the whole definition.
    pub fn digest(&self) -> String {
        let mut definition = json!({
            "layer_id": self.id,
            "city": self.city.describe(),
            "theme": self.theme,
            "analytics": self.reading,
            "title": self.title,
            "description": self.description,
            "geometry_kind": self.geometry(),
            "source": self.source.definition(),
            "fields": self.fields.iter().map(Field::definition).collect::<Vec<_>>(),
            "tile_layer_name": self.tile_layer,
            "tile_zooms": self.zooms,
            "method_notes": self.notes.iter().map(|note| note.0).collect::<Vec<_>>(),
            "max_radius_m": self.max_radius_m,
            "feature_id_limit": self.id_limit,
            "map_field": self.map_field,
            "map_breaks": self.breaks,
            "zone_category": self.zone_category,
            "zone_value": self.zone_value,
            "zone_value_edges": self.value_edges,
            "hazard_precedence": self.precedence,
            "extra": {},
        });
        if let (Some(table), Some(object)) = (self.table, definition.as_object_mut()) {
            object.insert("table_projection".into(), table.definition());
        }
        traza_kit::digest(&definition)
    }

    pub fn geometry(&self) -> &'static str {
        if self.points { "point" } else { "polygon" }
    }

    /// Questions a person may use to keep only part of the features.
    pub fn filters(&self) -> Vec<Filter> {
        let set = |name: &'static str, label| Filter {
            name,
            label,
            ask: Ask::Set(self.field(name).map_or(&[][..], |field| field.categories)),
            default: None,
        };
        let range = |name, label, low, high, default| Filter {
            name,
            label,
            ask: Ask::Range(low, high),
            default,
        };
        match self.reading {
            Reading::Buildings => vec![range("floors", "Pisos", 1, 150, None)],
            Reading::Events => {
                let year = i64::from(traza_kit::time::today().year());
                vec![
                    range("year", "Años", 2015, year, Some((2022, year))),
                    range("hour", "Hora del día", 0, 23, None),
                    set("severity", "Gravedad"),
                    set("crash_class", "Clase"),
                ]
            }
            _ => Vec::new(),
        }
    }
}

/// A way to keep only part of the features of a layer.
#[derive(Debug, Clone, PartialEq)]
pub struct Filter {
    pub name: &'static str,
    pub label: &'static str,
    pub ask: Ask,
    /// What the page starts with.
    pub default: Option<(i64, i64)>,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Ask {
    Range(i64, i64),
    Set(Categories),
}

impl City {
    pub fn describe(&self) -> Value {
        json!({
            "city_id": self.id,
            "name": self.name,
            "divipola": self.divipola,
            "bounds": self.bounds,
            "center": self.center,
        })
    }
}

impl Source {
    pub fn describe(&self) -> Value {
        json!({
            "title": self.title,
            "publisher": self.publisher,
            "service_url": self.service_url,
            "landing_page": self.landing_page,
            "terms_url": self.terms_url,
            "scope_filter": self.scope_filter,
            "content_period": self.content_period,
            "content_date": self.content_date,
        })
    }

    fn definition(&self) -> Value {
        let mut out = self.describe();
        if let Some(object) = out.as_object_mut() {
            object.insert("host_policy_id".into(), self.host_policy.into());
            object.insert("page_size".into(), self.page_size.into());
            object.insert("max_allowable_offset_m".into(), json!(self.offset_m));
        }
        out
    }
}

pub(crate) fn pairs(categories: Categories) -> Value {
    if categories.is_empty() {
        return Value::Null;
    }
    let pairs = categories.iter().map(|(key, label)| ((*key).to_owned(), Value::from(*label)));
    Value::Object(pairs.collect::<Map<_, _>>())
}

/// Every layer, in the order of the catalogue.
pub static LAYERS: LazyLock<Vec<Layer>> = LazyLock::new(|| {
    let mut layers = vec![
        population::layer(),
        census::layer(BOGOTA),
        bogota::buildings(),
        bogota::crashes(),
        zones::land_value(),
        zones::land_use(),
        zones::stratification(),
    ];
    layers.extend(zones::hazards());
    layers.push(bogota::facilities());
    layers.extend(CITIES[1..].iter().map(census::layer));
    layers
});

/// The layer with this identity.
pub fn find(id: &str) -> Option<&'static Layer> {
    LAYERS.iter().find(|layer| layer.id == id)
}

/// The hazard layers of the same city.
pub fn hazards(city: &City) -> impl Iterator<Item = &'static Layer> {
    let city = city.id;
    LAYERS.iter().filter(move |layer| layer.is_hazard() && layer.city.id == city)
}

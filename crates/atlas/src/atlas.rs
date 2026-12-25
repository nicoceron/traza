//! Everything the State publishes, in one list: tables of the national catalogue, geographic
//! layers and services, and the portals that live outside. It is read once when Traza starts.

use std::{
    collections::{BTreeMap, HashMap, HashSet},
    sync::LazyLock,
};

use chrono::NaiveDate;
use rayon::prelude::*;
use traza_kit::{Error, Result, choice, text::words};
use traza_territory::places::{self, Place};

use crate::{
    column::Sure,
    hub::{self, HUBS, Hub},
    layer::{self, Layer},
    model::{Record, model},
    plan::Plan,
    portal::{self, Portal},
    search::Index,
    source::{self, TABLES_SEEN, Table},
    table::{self, Level, Reading},
    terms::Terms,
    title::tidy,
};

choice! {
    pub enum Sort {
        Table = "tabla" => "Tablas",
        Layer = "mapa" => "Mapas y capas",
        Portal = "portal" => "Portales",
    }
}

choice! {
    /// How recent the rows of a source are, on the day the catalogue was read.
    pub enum Fresh {
        Month = "mes" => "Actualizada en el último mes",
        Year = "ano" => "Actualizada en el último año",
        Old = "antigua" => "Sin cambios hace más de un año",
        Unknown = "sin-fecha" => "Sin fecha",
    }
}

/// Where the entry comes from, by its place in its own list.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum At {
    Table(usize),
    Layer(usize),
    Portal(usize),
}

/// One source, with what every kind has in common.
#[derive(Debug)]
pub struct Entry {
    pub id: String,
    pub at: At,
    pub title: String,
    pub publisher: String,
    pub record: Option<&'static Record>,
    pub sure: Sure,
    pub place: Option<&'static Place>,
    pub rows: i64,
    pub views: i64,
    pub updated: Option<NaiveDate>,
    pub fresh: Fresh,
    pub terms: Terms,
    /// Each row is one person.
    pub people: bool,
}

impl Entry {
    pub fn sort(&self) -> Sort {
        match self.at {
            At::Table(_) => Sort::Table,
            At::Layer(_) => Sort::Layer,
            At::Portal(_) => Sort::Portal,
        }
    }

    pub fn href(&self) -> String {
        format!("/sources/{}", self.id)
    }

    pub fn topic(&self) -> Option<&'static str> {
        self.record.map(|record| record.topic.id)
    }
}

pub struct Atlas {
    pub tables: Vec<Table>,
    pub readings: Vec<Reading>,
    pub plans: Vec<Plan>,
    pub layers: Vec<Layer>,
    pub maps: Vec<layer::Reading>,
    /// The words with which owners limit the use of some layers.
    pub limits: Vec<String>,
    pub portals: Vec<Portal>,
    pub entries: Vec<Entry>,
    ids: HashMap<String, usize>,
    /// Tables that have each key.
    hubs: HashMap<&'static str, Vec<usize>>,
    /// Tables whose rows say in which department or municipality they are, with the department of
    /// their publisher when it only works there.
    placed: Vec<(u32, Option<&'static str>)>,
    index: Index,
}

static ATLAS: LazyLock<std::result::Result<Atlas, Error>> = LazyLock::new(Atlas::load);

/// The whole catalogue. The first call reads it, which takes a second or two.
pub fn atlas() -> Result<&'static Atlas> {
    ATLAS.as_ref().map_err(Clone::clone)
}

impl Atlas {
    fn load() -> Result<Self> {
        let model = model();
        let tables = source::tables()?;
        let readings: Vec<Reading> =
            tables.par_iter().map(|table| table::read(model, table)).collect();
        let (layers, limits) = source::layers()?;
        let maps: Vec<layer::Reading> =
            layers.par_iter().map(|layer| layer::read(model, layer, &limits)).collect();
        let portals = portal::portals(model);
        let seen = day(TABLES_SEEN);
        let mut entries: Vec<Entry> = Vec::with_capacity(tables.len() + layers.len() + 72);
        entries.extend(tables.iter().zip(&readings).enumerate().map(|(at, (table, reading))| {
            let updated = table.data_at.as_deref().and_then(day);
            Entry {
                id: table.id.clone(),
                at: At::Table(at),
                title: tidy(&table.name),
                publisher: office(&table.publisher),
                record: reading.record,
                sure: reading.sure,
                place: match &reading.place {
                    table::Place::Fixed(code) => places::get(code),
                    _ => None,
                },
                rows: table.rows,
                views: table.views,
                updated,
                fresh: fresh(updated, seen),
                terms: Terms::of_table(table.license.as_deref()),
                people: reading.people,
            }
        }));
        entries.extend(layers.iter().zip(&maps).enumerate().map(|(at, (layer, map))| {
            let changed = layer.meta_at.as_deref().or(layer.published.as_deref());
            let updated = changed.and_then(day);
            Entry {
                id: layer.id.clone(),
                at: At::Layer(at),
                title: tidy(&map.title),
                publisher: layer.publisher.as_deref().map(office).unwrap_or_default(),
                record: map.record,
                sure: map.sure,
                place: map.place,
                rows: 0,
                views: 0,
                updated,
                fresh: fresh(updated, seen),
                terms: map.terms,
                people: false,
            }
        }));
        entries.extend(portals.iter().enumerate().map(|(at, portal)| Entry {
            id: portal.id.clone(),
            at: At::Portal(at),
            title: portal.name.to_owned(),
            publisher: portal.office.to_owned(),
            record: portal.record,
            sure: Sure::Checked,
            place: None,
            rows: 0,
            views: 0,
            updated: None,
            fresh: Fresh::Unknown,
            terms: Terms::Unstated,
            people: false,
        }));
        let plans = tables
            .par_iter()
            .zip(&readings)
            .map(|(table, reading)| {
                Plan::of(table, reading, Terms::of_table(table.license.as_deref()))
            })
            .collect();
        let mut hubs: HashMap<&'static str, Vec<usize>> = HashMap::new();
        for (at, reading) in readings.iter().enumerate() {
            for hub in keys(reading) {
                hubs.entry(hub.id).or_default().push(at);
            }
        }
        let placed = (0..).zip(&readings).zip(&entries).filter(|((_, reading), _)| {
            matches!(reading.place, table::Place::Column { level, .. } if level != Level::Point)
        });
        let placed = placed.map(|((at, _), entry)| (at, home(&entry.publisher))).collect();
        let ids = entries.iter().enumerate().map(|(at, entry)| (entry.id.clone(), at)).collect();
        let mut atlas = Self {
            tables,
            readings,
            plans,
            layers,
            maps,
            limits,
            portals,
            entries,
            ids,
            hubs,
            placed,
            index: Index::default(),
        };
        atlas.index = atlas.words();
        Ok(atlas)
    }

    /// What each source says of itself, with how much it counts.
    fn words(&self) -> Index {
        let places: Vec<String> = self
            .entries
            .iter()
            .map(|entry| entry.place.map(Place::full).unwrap_or_default())
            .collect();
        let texts: Vec<Vec<(f32, &str)>> = self
            .entries
            .iter()
            .zip(&places)
            .map(|(entry, place)| self.texts(entry, place))
            .collect();
        Index::new(&texts)
    }

    fn texts<'a>(&'a self, entry: &'a Entry, place: &'a str) -> Vec<(f32, &'a str)> {
        let mut texts = vec![
            (6.0, entry.title.as_str()),
            (4.0, entry.id.as_str()),
            (3.0, entry.record.map_or("", |record| record.label)),
            (2.5, entry.publisher.as_str()),
            (2.5, place),
            (1.5, entry.record.map_or("", |record| record.topic.label)),
        ];
        match entry.at {
            At::Table(at) => {
                let table = &self.tables[at];
                texts.push((1.0, &table.about));
                texts.extend(table.tags.iter().map(|tag| (2.0, tag.as_str())));
                texts.extend(table.cols.iter().map(|col| (0.8, col.name.as_str())));
            }
            At::Layer(at) => {
                let layer = &self.layers[at];
                texts.push((1.0, &layer.about));
                texts.push((1.0, &layer.name));
                texts.extend(layer.themes.iter().map(|theme| (1.5, theme.as_str())));
            }
            At::Portal(at) => texts.push((2.0, self.portals[at].about)),
        }
        texts
    }

    pub fn entry(&self, id: &str) -> Option<&Entry> {
        self.ids.get(id).map(|at| &self.entries[*at])
    }

    pub fn table(&self, id: &str) -> Option<(&Table, &Reading, &Plan)> {
        match self.entry(id)?.at {
            At::Table(at) => Some((&self.tables[at], &self.readings[at], &self.plans[at])),
            _ => None,
        }
    }

    /// Scores of the entries that answer a question, or nothing when it has no words. The code of
    /// a source finds only that source, alone or inside a copied address.
    pub fn score(&self, query: &str) -> Option<(HashMap<usize, f32>, bool)> {
        let mut codes = query.split(|c: char| !c.is_ascii_alphanumeric() && c != '-');
        if let Some(at) = codes.find_map(|code| self.ids.get(code)) {
            return Some((HashMap::from([(*at, 1.0)]), false));
        }
        let (name, place) = place(query).unzip();
        let covers = self.placed.iter().filter(|(_, home)| {
            place.is_some_and(|place| home.is_none_or(|home| place.code.starts_with(home)))
        });
        let covers: Vec<u32> = covers.map(|(at, _)| *at).collect();
        let found = self.index.find(query, name.as_deref().unwrap_or_default(), &covers)?;
        let scores = found.scores.into_iter().map(|(at, score)| {
            let at = at as usize;
            (at, score * self.entries[at].use_of())
        });
        Some((scores.collect(), found.partial))
    }

    /// Other tables that share a key with this one, the most telling key first.
    pub fn joins(&self, table: usize) -> Vec<Join> {
        let own = &self.entries[table];
        let mut shown = HashSet::new();
        keys(&self.readings[table])
            .into_iter()
            .map(|hub| {
                let same = |other: &&usize| {
                    **other != table
                        && (hub.national || self.entries[**other].publisher == own.publisher)
                };
                let mut tables: Vec<usize> =
                    self.hubs.get(hub.id).into_iter().flatten().filter(same).copied().collect();
                let total = tables.len();
                tables.sort_by(|a, b| {
                    let rank = |at: &usize| {
                        let entry = &self.entries[*at];
                        (entry.updated.is_some(), entry.use_of())
                    };
                    rank(b).partial_cmp(&rank(a)).unwrap_or(std::cmp::Ordering::Equal)
                });
                // One table of each class says more than eight of the same.
                let mut classes = HashSet::new();
                classes.insert(own.record.map(|record| record.id));
                let best: Vec<usize> = tables
                    .iter()
                    .copied()
                    .filter(|at| !shown.contains(at))
                    .filter(|at| classes.insert(self.entries[*at].record.map(|record| record.id)))
                    .take(BEST)
                    .collect();
                let best =
                    if best.is_empty() { tables.into_iter().take(BEST).collect() } else { best };
                shown.extend(best.iter().copied());
                Join { hub, total, best }
            })
            .filter(|join| join.total > 0)
            .collect()
    }

    /// Tables that hold a key.
    pub fn with_key(&self, hub: &str) -> &[usize] {
        self.hubs.get(hub).map_or(&[], Vec::as_slice)
    }

    /// Entries of each class, of any kind.
    pub fn classes(&self) -> BTreeMap<&'static str, usize> {
        let mut count = BTreeMap::new();
        for record in self.entries.iter().filter_map(|entry| entry.record) {
            *count.entry(record.id).or_default() += 1;
        }
        count
    }
}

/// The department of an office that only works there: `Alcaldía de Pereira, Risaralda`.
fn home(publisher: &str) -> Option<&'static str> {
    let (_, department) = publisher.rsplit_once(", ")?;
    places::named(places::Level::Department, department, None).map(|place| place.code)
}

/// The words of a question that name a department or a municipality, and which one.
fn place(query: &str) -> Option<(String, &'static Place)> {
    let words = words(query);
    let named = |from: usize, to: usize| {
        let name = words[from..to].join(" ");
        let place = places::named(places::Level::Municipality, &name, None)
            .or_else(|| places::named(places::Level::Department, &name, None))?;
        Some((name, place))
    };
    // The longest name first: `San José del Guaviare` before `Guaviare`.
    let spans = (1..=words.len().min(6)).rev();
    let mut names =
        spans.flat_map(|size| (0..=words.len() - size).map(move |from| (from, from + size)));
    names.find_map(|(from, to)| named(from, to))
}

/// Tables shown beside each key.
const BEST: usize = 6;

/// Tables that share one key with another.
pub struct Join {
    pub hub: &'static Hub,
    pub total: usize,
    pub best: Vec<usize>,
}

/// The keys of a table, each one once.
pub fn keys(reading: &Reading) -> Vec<&'static Hub> {
    let own: HashSet<&str> = reading.columns.iter().filter_map(|column| column.hub()).collect();
    HUBS.iter().filter(|hub| own.contains(hub.id)).collect()
}

pub fn key(id: &str) -> Option<&'static Hub> {
    hub::hub(id)
}

impl Entry {
    /// How much it is worth looking at: used, big and kept up to date.
    pub(crate) fn use_of(&self) -> f32 {
        let size = |number: i64| (1.0 + number.max(0) as f32).ln();
        let fresh = match self.fresh {
            Fresh::Month => 0.5,
            Fresh::Year => 0.3,
            Fresh::Old | Fresh::Unknown => 0.0,
        };
        let kind = match self.at {
            At::Table(_) => 1.0,
            At::Portal(_) => 1.1,
            At::Layer(_) => 0.6,
        };
        kind * (1.0 + fresh + 0.05 * size(self.rows) + 0.06 * size(self.views))
    }
}

/// `Alcaldía de Manizales, Caldas`, without the city of the national offices.
fn office(name: &str) -> String {
    let name = tidy(name);
    let short = name.strip_suffix(", Bogotá D.C").or_else(|| name.strip_suffix(", Bogotá D.C."));
    short.unwrap_or(&name).to_owned()
}

fn day(text: &str) -> Option<NaiveDate> {
    text.get(..10)?.parse().ok()
}

fn fresh(updated: Option<NaiveDate>, seen: Option<NaiveDate>) -> Fresh {
    match seen.zip(updated).map(|(seen, updated)| (seen - updated).num_days()) {
        None => Fresh::Unknown,
        Some(..=31) => Fresh::Month,
        Some(..=366) => Fresh::Year,
        Some(_) => Fresh::Old,
    }
}

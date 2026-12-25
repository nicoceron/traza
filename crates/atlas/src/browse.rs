//! Finds sources by words and by what they have in common, and counts what every filter would
//! leave. The list of the Atlas and the pages where someone chooses a source use it.

use std::{collections::HashMap, hash::Hash};

use serde::Deserialize;
use traza_kit::{Result, Str, choice, text::fold, unchecked};
use traza_territory::places::{self, Level, Place};

use crate::{
    atlas::{At, Atlas, Entry, Fresh, Sort, atlas},
    hub::{HUBS, Hub},
    model::{Record, Topic},
    terms::Terms,
};

pub const PAGE: usize = 25;

choice! {
    pub enum Order {
        Useful = "util" => "Lo más útil primero",
        Rows = "filas" => "Más filas primero",
        Recent = "reciente" => "Cambió hace menos",
        Views = "visitas" => "Más consultadas",
        Name = "nombre" => "Por nombre",
    }
}

/// What someone asks for, as it appears in the address.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Filters {
    pub q: Option<Str<1, 200>>,
    #[serde(rename = "tipo")]
    pub sort: Option<Sort>,
    #[serde(rename = "tema")]
    pub topic: Option<Str<1, 40>>,
    #[serde(rename = "clase")]
    pub class: Option<Str<1, 40>>,
    /// A department or a municipality by its DIVIPOLA code.
    #[serde(rename = "lugar")]
    pub place: Option<Str<1, 8>>,
    #[serde(rename = "entidad")]
    pub office: Option<Str<1, 300>>,
    #[serde(rename = "fecha")]
    pub fresh: Option<Fresh>,
    #[serde(rename = "licencia")]
    pub terms: Option<Str<1, 40>>,
    /// A key that finds the same thing in other tables.
    #[serde(rename = "llave")]
    pub key: Option<Str<1, 40>>,
    #[serde(rename = "orden")]
    pub order: Option<Order>,
    #[serde(rename = "pagina")]
    pub page: Option<usize>,
    /// Address that the first version of Traza gave to a source.
    pub asset: Option<Str<1, 80>>,
}
unchecked!(Filters);

impl Filters {
    /// Whether it asks for less than everything.
    pub fn narrow(&self) -> bool {
        self.q.is_some()
            || self.sort.is_some()
            || self.topic.is_some()
            || self.class.is_some()
            || self.place.is_some()
            || self.office.is_some()
            || self.fresh.is_some()
            || self.terms.is_some()
            || self.key.is_some()
    }

    /// The filters this entry does not meet, one bit each.
    fn misses(&self, entry: &Entry, keyed: Option<&[usize]>) -> u16 {
        let mut misses = 0;
        let mut must = |by: u16, met: bool| {
            if !met {
                misses |= by;
            }
        };
        must(SORT, self.sort.is_none_or(|sort| entry.sort() == sort));
        must(FRESH, self.fresh.is_none_or(|fresh| entry.fresh == fresh));
        must(TOPIC, self.topic.as_deref().is_none_or(|topic| entry.topic() == Some(topic)));
        let class = entry.record.map(|record| record.id);
        must(CLASS, self.class.as_deref().is_none_or(|id| class == Some(id)));
        must(OFFICE, self.office.as_deref().is_none_or(|office| entry.publisher == office));
        must(TERMS, self.terms.as_deref().is_none_or(|terms| entry.terms.id() == terms));
        let code = entry.place.map_or("", |place| place.code);
        must(PLACE, self.place.as_deref().is_none_or(|place| code.starts_with(place)));
        must(
            KEY,
            keyed.is_none_or(|tables| match entry.at {
                At::Table(at) => tables.binary_search(&at).is_ok(),
                At::Layer(_) | At::Portal(_) => false,
            }),
        );
        misses
    }
}

const WORDS: u16 = 1;
const SORT: u16 = 1 << 1;
const TOPIC: u16 = 1 << 2;
const CLASS: u16 = 1 << 3;
const PLACE: u16 = 1 << 4;
const OFFICE: u16 = 1 << 5;
const FRESH: u16 = 1 << 6;
const TERMS: u16 = 1 << 7;
const KEY: u16 = 1 << 8;

/// One page of sources and what else could be asked.
pub struct Found {
    pub total: usize,
    /// Rows of all the tables found, not only of this page.
    pub rows: i64,
    pub page: usize,
    pub pages: usize,
    pub entries: Vec<&'static Entry>,
    /// Nothing says every word, so these say only some of them.
    pub partial: bool,
    /// Every table found, by its place in the catalogue.
    pub tables: Vec<usize>,
    pub facets: Facets,
}

/// How many sources each value would leave if it were chosen, with the other filters as they are.
/// The most common first.
pub struct Facets {
    pub sorts: Vec<(Sort, usize)>,
    pub topics: Vec<(&'static Topic, usize)>,
    pub classes: Vec<(&'static Record, usize)>,
    /// Departments or, once one is chosen, its municipalities.
    pub places: Vec<(&'static Place, usize)>,
    pub offices: Vec<(&'static str, usize)>,
    pub fresh: Vec<(Fresh, usize)>,
    pub terms: Vec<(Terms, usize)>,
    pub keys: Vec<(&'static Hub, usize)>,
}

pub fn find(filters: &Filters) -> Result<Found> {
    let atlas = atlas()?;
    let words = filters.q.as_deref().and_then(|query| atlas.score(query));
    let keyed = filters.key.as_deref().map(|key| atlas.with_key(key));
    let misses: Vec<u16> = atlas
        .entries
        .iter()
        .enumerate()
        .map(|(at, entry)| {
            let said = words.as_ref().is_none_or(|(scores, _)| scores.contains_key(&at));
            filters.misses(entry, keyed) | if said { 0 } else { WORDS }
        })
        .collect();
    let mut hits: Vec<usize> = (0..misses.len()).filter(|at| misses[*at] == 0).collect();
    let score = |at: usize| match &words {
        Some((scores, _)) => scores.get(&at).copied().unwrap_or_default(),
        None => atlas.entries[at].use_of(),
    };
    sort(atlas, &mut hits, filters.order.unwrap_or(Order::Useful), score);

    let pages = hits.len().div_ceil(PAGE).max(1);
    let page = filters.page.unwrap_or(1).clamp(1, pages);
    let tables = hits.iter().filter_map(|at| match atlas.entries[*at].at {
        At::Table(table) => Some(table),
        At::Layer(_) | At::Portal(_) => None,
    });
    Ok(Found {
        total: hits.len(),
        rows: hits.iter().map(|at| atlas.entries[*at].rows).sum(),
        page,
        pages,
        entries: hits
            .iter()
            .skip((page - 1) * PAGE)
            .take(PAGE)
            .map(|at| &atlas.entries[*at])
            .collect(),
        partial: words.is_some_and(|(_, partial)| partial),
        tables: tables.collect(),
        facets: Facets::count(atlas, filters, &misses),
    })
}

fn sort(atlas: &Atlas, hits: &mut [usize], order: Order, score: impl Fn(usize) -> f32) {
    let entry = |at: &usize| &atlas.entries[*at];
    match order {
        Order::Useful => hits.sort_by(|a, b| score(*b).total_cmp(&score(*a))),
        Order::Rows => hits.sort_by_key(|at| std::cmp::Reverse(entry(at).rows)),
        Order::Recent => hits.sort_by_key(|at| std::cmp::Reverse(entry(at).updated)),
        Order::Views => hits.sort_by_key(|at| std::cmp::Reverse(entry(at).views)),
        Order::Name => hits.sort_by_cached_key(|at| fold(&entry(at).title)),
    }
}

impl Facets {
    fn count(atlas: &'static Atlas, filters: &Filters, misses: &[u16]) -> Self {
        let others =
            |by: u16| misses.iter().zip(&atlas.entries).filter(move |(miss, _)| **miss & !by == 0);
        let entries = |by: u16| others(by).map(|(_, entry)| entry);
        let department = filters.place.as_deref().map(|code| &code[..code.len().min(2)]);
        let place = |entry: &Entry| {
            let place = entry.place?;
            match department {
                None => Some(place.department()),
                Some(code) if place.code.starts_with(code) && place.code.len() >= 5 => {
                    places::get(&place.code[..5]).filter(|place| place.level != Level::Department)
                }
                Some(_) => None,
            }
        };
        let keys = HUBS.iter().map(|hub| {
            let with = atlas.with_key(hub.id).iter();
            (hub, with.filter(|table| misses[**table] & !KEY == 0).count())
        });
        let mut keys: Vec<_> = keys.filter(|(_, count)| *count > 0).collect();
        keys.sort_by_key(|(_, count)| std::cmp::Reverse(*count));
        Self {
            sorts: tally(entries(SORT).map(Entry::sort), |sort| *sort),
            topics: tally(
                entries(TOPIC).filter_map(|entry| entry.record.map(|record| record.topic)),
                |topic| topic.id,
            ),
            classes: tally(entries(CLASS).filter_map(|entry| entry.record), |record| record.id),
            places: tally(entries(PLACE).filter_map(place), |place| place.code),
            offices: tally(
                entries(OFFICE)
                    .map(|entry| entry.publisher.as_str())
                    .filter(|office| !office.is_empty()),
                |office| *office,
            ),
            fresh: tally(entries(FRESH).map(|entry| entry.fresh), |fresh| *fresh),
            terms: tally(entries(TERMS).map(|entry| entry.terms), |terms| *terms),
            keys,
        }
    }
}

/// How many times each value appears, the most common first.
fn tally<T: Copy, K: Eq + Hash + Ord>(
    values: impl Iterator<Item = T>,
    key: impl Fn(&T) -> K,
) -> Vec<(T, usize)> {
    let mut count: HashMap<K, (T, usize)> = HashMap::new();
    for value in values {
        count.entry(key(&value)).or_insert((value, 0)).1 += 1;
    }
    let mut count: Vec<(T, usize)> = count.into_values().collect();
    count.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| key(&a.0).cmp(&key(&b.0))));
    count
}

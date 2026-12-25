//! What is different between two looks at the same thing.

use std::collections::{BTreeMap, HashSet};

use chrono::{NaiveDate, TimeDelta};
use serde::{Deserialize, Serialize};
use traza_kit::{fmt, text::mentions};
use traza_market::followed::{Item, List, Look};

use super::news::{Finding, What};

/// Days that something is remembered after it is gone, so that it is not new when it comes back.
const MEMORY: TimeDelta = TimeDelta::days(400);
/// Days before somebody began to follow that they also see.
const BEFORE: TimeDelta = TimeDelta::days(7);
/// News of one table that a look keeps one by one.
const EACH: usize = 60;

/// Everything that the last looks saw, by table.
#[derive(Debug, Default, Serialize, Deserialize)]
pub struct Seen(BTreeMap<String, Known>);

#[derive(Debug, Default, Serialize, Deserialize)]
struct Known {
    /// The last look had more than what fits.
    #[serde(default)]
    cut: bool,
    /// Oldest day of that look. What is older can appear later without being new.
    #[serde(default)]
    floor: Option<NaiveDate>,
    items: BTreeMap<String, Kept>,
}

#[derive(Debug, Serialize, Deserialize)]
struct Kept {
    /// Last day on which it was there.
    on: NaiveDate,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    facts: BTreeMap<String, String>,
}

impl Seen {
    /// Whether something of a table was seen before.
    pub fn knows(&self, list: &str, key: &str) -> bool {
        self.0.get(list).is_some_and(|known| known.items.contains_key(key))
    }

    /// Whether some table has more than what a look can compare.
    pub fn cut(&self) -> bool {
        self.0.values().any(|known| known.cut)
    }
}

/// Compares a look with what was `seen` before it, and says what it changes. The first look has
/// nothing to compare with: it only tells what happened in the last days.
pub fn compare(seen: Option<Seen>, look: Look, today: NaiveDate) -> (Seen, Vec<Finding>) {
    let first = seen.is_none();
    let mut seen = seen.unwrap_or_default();
    let mut news = Vec::new();
    for list in look.lists {
        // A table that Traza did not look at before is not full of news either.
        let unknown = !seen.0.contains_key(list.name);
        let known = seen.0.entry(list.name.to_owned()).or_default();
        let new = |known: &Known, item: &Item| {
            let recent = item.on.is_some_and(|on| (today - BEFORE..=today).contains(&on));
            let hidden = known.cut && item.on.is_none_or(|on| known.floor.is_none_or(|f| on <= f));
            !item.key.is_empty() && if unknown { first && recent } else { !hidden }
        };
        news.extend(one(known, list, today, first, new));
    }
    (seen, news)
}

fn one(
    known: &mut Known,
    list: List,
    today: NaiveDate,
    first: bool,
    new: impl Fn(&Known, &Item) -> bool,
) -> Vec<Finding> {
    let List { dataset, items, cut, .. } = list;
    let floor = items.iter().filter_map(|item| item.on).min().filter(|_| cut);
    let (mut changed, mut found) = (Vec::new(), Vec::new());
    let mut here = HashSet::new();
    for item in items {
        // The sources repeat rows.
        if !here.insert(item.key.clone()) {
            continue;
        }
        if let Some(kept) = known.items.get_mut(&item.key) {
            kept.on = today;
            for (name, value) in &item.facts {
                let before = kept.facts.insert((*name).to_owned(), value.clone());
                if let Some(before) = before.filter(|before| before != value) {
                    changed.push(change(&item, name, before, value, dataset));
                }
            }
            continue;
        }
        let tell = new(known, &item);
        let facts = item.facts.iter().map(|(name, value)| ((*name).to_owned(), value.clone()));
        known.items.insert(item.key.clone(), Kept { on: today, facts: facts.collect() });
        if tell {
            found.push(appearance(item, dataset, first));
        }
    }
    known.cut = cut;
    known.floor = floor;
    known.items.retain(|_, kept| today - kept.on < MEMORY);
    changed.extend(found);
    let more = changed.len().saturating_sub(EACH) as i64;
    if more > 0 {
        changed.truncate(EACH);
        changed.push(Finding {
            kind: What::More,
            what: fmt::count(more, "novedad más", "novedades más"),
            first,
            ..Finding::of(dataset)
        });
    }
    changed
}

fn change(item: &Item, name: &str, before: String, now: &str, dataset: &str) -> Finding {
    Finding {
        kind: What::Changed,
        what: format!("Cambió {name}"),
        title: Some(item.title.clone()).filter(|title| !title.is_empty()),
        before: Some(before),
        now: Some(now.to_owned()),
        href: item.href.clone(),
        ..Finding::of(dataset)
    }
}

fn appearance(item: Item, dataset: &str, first: bool) -> Finding {
    let some = |text: String| Some(text).filter(|text| !text.is_empty());
    // `Publicó su gasto de enero a junio` already says what it is about.
    let title = some(item.title).filter(|title| !mentions(&item.news, title));
    Finding {
        kind: What::New,
        what: item.news,
        title,
        detail: some(item.detail),
        href: item.href,
        first,
        ..Finding::of(dataset)
    }
}

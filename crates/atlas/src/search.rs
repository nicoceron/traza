//! Finds sources by the words a person would use. The index lives in memory and is built from
//! names, classes, publishers, descriptions and columns every time Traza starts.

use std::{
    collections::{HashMap, HashSet},
    sync::LazyLock,
};

use rayon::prelude::*;
use traza_kit::text::words;

use crate::words::is_joiner;

/// How much a word that means the same counts against the one that was asked.
const ALIKE: f32 = 0.6;

/// What a table that covers the whole country gets for a place it does not name. Less than any
/// table that does.
const COVERS: f32 = 1.0;

/// Words that people use for the same thing, by each one of them.
static SYNONYMS: LazyLock<HashMap<String, Vec<String>>> = LazyLock::new(|| {
    let mut alike: HashMap<String, Vec<String>> = HashMap::new();
    for line in include_str!("../model/synonyms.txt").lines().filter(|line| !line.starts_with('#'))
    {
        let group: Vec<String> = terms(line).collect();
        for word in &group {
            let others = group.iter().filter(|other| *other != word).cloned();
            alike.entry(word.clone()).or_default().extend(others);
        }
    }
    alike
});

/// Where a word appears and how much it says there.
#[derive(Debug, Clone, Copy)]
struct Place {
    entry: u32,
    weight: f32,
}

/// Words in order, so that the ones that begin alike are together.
#[derive(Default)]
pub struct Index {
    words: Vec<(Box<str>, Vec<Place>)>,
    entries: usize,
}

/// What a search found.
#[derive(Debug, Default)]
pub struct Found {
    /// Entry and score, in no order.
    pub scores: HashMap<u32, f32>,
    /// Nothing had every word, so these only have some of them.
    pub partial: bool,
}

impl Index {
    /// What each entry says, every text with its weight.
    pub fn new(entries: &[Vec<(f32, &str)>]) -> Self {
        let said: Vec<HashMap<String, f32>> =
            entries.par_iter().map(|texts| weigh(texts)).collect();
        let mut words: HashMap<String, Vec<Place>> = HashMap::new();
        for (entry, said) in (0..).zip(said) {
            for (word, weight) in said {
                words.entry(word).or_default().push(Place { entry, weight });
            }
        }
        let mut words: Vec<(Box<str>, Vec<Place>)> =
            words.into_iter().map(|(word, places)| (word.into(), places)).collect();
        words.sort_unstable_by(|a, b| a.0.cmp(&b.0));
        Self { words, entries: entries.len() }
    }

    /// Entries that say every word. The last one may be half written.
    ///
    /// `place` are the words of the question that name one, and `covers` the entries that also
    /// answer about it without naming it, because each row says where it is.
    pub fn find(&self, query: &str, place: &str, covers: &[u32]) -> Option<Found> {
        let asked: Vec<String> = terms(query).collect();
        if asked.is_empty() {
            return None;
        }
        let mut place: HashSet<String> = terms(place).collect();
        if asked.iter().all(|word| place.contains(word)) {
            place.clear();
        }
        let half = !query.ends_with(char::is_whitespace);
        let found: Vec<HashMap<u32, f32>> = asked
            .iter()
            .enumerate()
            .map(|(at, word)| {
                let mut scores = self.meaning(word, half && at + 1 == asked.len());
                if place.contains(word) {
                    covers.iter().for_each(|entry| {
                        scores.entry(*entry).or_insert(COVERS);
                    });
                }
                scores
            })
            .collect();
        let mut scores: HashMap<u32, (usize, f32)> = HashMap::new();
        for word in &found {
            for (entry, score) in word {
                let total = scores.entry(*entry).or_default();
                *total = (total.0 + 1, total.1 + score);
            }
        }
        let whole = scores.values().any(|(words, _)| *words == asked.len());
        let most = scores.values().map(|(words, _)| *words).max().unwrap_or(0);
        let scores = scores
            .into_iter()
            .filter(|(_, (words, _))| *words == most)
            .map(|(entry, (_, score))| (entry, score))
            .collect();
        Some(Found { scores, partial: !whole })
    }

    /// Entries that say the word or another one that means the same.
    fn meaning(&self, word: &str, half: bool) -> HashMap<u32, f32> {
        let mut scores = self.word(word, half);
        for other in SYNONYMS.get(word).into_iter().flatten() {
            for (entry, score) in self.word(other, false) {
                let best = scores.entry(entry).or_default();
                *best = best.max(score * ALIKE);
            }
        }
        scores
    }

    fn word(&self, word: &str, half: bool) -> HashMap<u32, f32> {
        let from = self.words.partition_point(|(other, _)| &**other < word);
        let mut scores: HashMap<u32, f32> = HashMap::new();
        for (other, places) in self.words[from..].iter().take_while(|(w, _)| w.starts_with(word)) {
            let exact = other.len() == word.len();
            if !exact && (!half || word.len() < 3) {
                continue;
            }
            // A rare word tells more than a common one.
            let rare = (self.entries as f32 / places.len() as f32).ln() + 1.0;
            let near = if exact { 1.0 } else { 0.7 * word.len() as f32 / other.len() as f32 };
            for place in places {
                let score = place.weight * rare * near;
                let best = scores.entry(place.entry).or_default();
                *best = best.max(score);
            }
        }
        scores
    }
}

fn weigh(texts: &[(f32, &str)]) -> HashMap<String, f32> {
    let mut said: HashMap<String, f32> = HashMap::new();
    for (weight, text) in texts {
        for word in terms(text) {
            let total = said.entry(word).or_default();
            // Saying it again adds, though much less than the first time.
            *total = total.max(*weight) + total.min(*weight) * 0.15;
        }
    }
    said
}

/// The words of a text without joiners, plurals or accents.
fn terms(text: &str) -> impl Iterator<Item = String> {
    words(text).into_iter().filter(|word| word.len() > 1 && !is_joiner(word)).map(stem)
}

/// `hospitales`, `clientes` and `jueces` meet `hospital`, `cliente` and `juez`.
fn stem(word: String) -> String {
    let small = word.len() <= 3 || !word.is_ascii() || word.bytes().any(|b| b.is_ascii_digit());
    if small {
        return word;
    }
    if let Some(root) = word.strip_suffix("ces") {
        return format!("{root}z");
    }
    let word = word.strip_suffix('s').unwrap_or(&word);
    let word = if word.len() > 4 { word.strip_suffix('e').unwrap_or(word) } else { word };
    word.to_owned()
}

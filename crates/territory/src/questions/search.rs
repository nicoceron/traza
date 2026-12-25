//! Finding questions with the words of a person, who may type a topic or a whole question.

use std::cmp::Reverse;

use super::{Line, Question, all};
use crate::{
    brief::care::Annex,
    estimates::{Estimate, folded},
};

/// Questions that have figures about some words.
pub struct Found {
    /// The ones that say more of the words go first, above all in their own text.
    pub questions: Vec<&'static Question<'static>>,
    /// Whether they are about everything someone typed. Otherwise they are about a part of it.
    pub whole: bool,
    words: Vec<Word>,
}

/// Words that say nothing about what someone looks for: they join others or fit every survey.
const COMMON: &[&str] = &[
    "a",
    "al",
    "cifra",
    "cifras",
    "colombia",
    "colombiana",
    "colombianas",
    "colombiano",
    "colombianos",
    "como",
    "con",
    "cual",
    "cuales",
    "cuando",
    "cuanta",
    "cuantas",
    "cuanto",
    "cuantos",
    "dato",
    "datos",
    "de",
    "del",
    "desde",
    "donde",
    "e",
    "el",
    "en",
    "encuesta",
    "encuestas",
    "entre",
    "es",
    "gente",
    "hasta",
    "hay",
    "la",
    "las",
    "le",
    "les",
    "lo",
    "los",
    "me",
    "mi",
    "mis",
    "ni",
    "no",
    "nos",
    "o",
    "pais",
    "para",
    "por",
    "que",
    "quien",
    "quienes",
    "se",
    "si",
    "sin",
    "sobre",
    "son",
    "su",
    "sus",
    "tan",
    "tener",
    "tengo",
    "tiene",
    "tienen",
    "tu",
    "tus",
    "u",
    "un",
    "una",
    "unas",
    "unos",
    "y",
];

/// The beginning of each word to look for, so that `hoteles` finds `hotel`.
pub fn stems(typed: &[String]) -> Vec<String> {
    let stem = |word: &String| {
        let singular = ["es", "s"].iter().filter_map(|end| word.strip_suffix(end));
        singular.into_iter().find(|stem| stem.len() >= 4).unwrap_or(word).to_owned()
    };
    let looked_for = typed.iter().filter(|word| !COMMON.contains(&word.as_str()));
    let mut stems: Vec<String> = looked_for.map(stem).collect();
    if stems.is_empty() {
        // Someone may still be typing: `la` is also the beginning of `lavar`.
        stems = typed.to_vec();
    }
    stems.sort_unstable();
    stems.dedup();
    stems
}

/// A word that someone typed and how the texts may write it.
enum Word {
    Start(String),
    /// What is left without its ending, when no text has a word that starts like the whole one.
    Root(String),
}

/// Endings that a word takes: `gasta` is also `gasto`, and `viajan`, `viajes`.
const ENDINGS: &[&str] =
    &["a", "an", "ar", "aron", "as", "e", "en", "er", "es", "ieron", "ir", "o", "os"];

impl Word {
    fn new(start: String) -> Self {
        let roots = ENDINGS.iter().filter_map(|end| start.strip_suffix(end));
        let root = roots.filter(|root| root.len() > 1).min_by_key(|root| root.len());
        let root = root.map(str::to_owned);
        let word = Self::Start(start);
        match root {
            Some(root) if !all().iter().any(|question| question.has(&word)) => Self::Root(root),
            _ => word,
        }
    }

    fn is_in(&self, text: &str) -> bool {
        match self {
            Self::Start(start) => text.contains(&format!(" {start}")),
            Self::Root(root) => text.split(' ').any(|word| {
                word.strip_prefix(root.as_str()).is_some_and(|end| ENDINGS.contains(&end))
            }),
        }
    }

    /// How well it tells questions apart. One that half of them have tells nothing.
    fn weight(&self) -> u32 {
        let having = all().iter().filter(|question| question.has(self)).count();
        (all().len() / (having + 1)).checked_ilog2().unwrap_or(0)
    }
}

impl Question<'_> {
    /// Whether its text or one of its figures has a word.
    fn has(&self, word: &Word) -> bool {
        word.is_in(&self.folded) || self.figures().any(|row| word.is_in(row.words()))
    }

    /// The weight of the words that one of its figures is about, and of those in its own text.
    fn weighs(&self, words: &[(Word, u32)]) -> (u32, u32) {
        let (own, missing): (Vec<_>, Vec<_>) =
            words.iter().partition(|(word, _)| word.is_in(&self.folded));
        let own: u32 = own.iter().map(|(_, weight)| weight).sum();
        let more = |row: &Estimate| -> u32 {
            let mentioned = missing.iter().filter(|(word, _)| word.is_in(row.words()));
            mentioned.map(|(_, weight)| weight).sum()
        };
        let figures =
            if missing.is_empty() { 0 } else { self.figures().map(more).max().unwrap_or(0) };
        (own + figures, own)
    }
}

/// Questions of one survey, or of all of them, about what someone typed.
pub fn about(typed: &[String], family: Option<&str>) -> Found {
    let weighed = |start| {
        let word = Word::new(start);
        let weight = word.weight();
        (word, weight)
    };
    let mut words: Vec<(Word, u32)> = stems(typed).into_iter().map(weighed).collect();
    if words.iter().any(|(_, weight)| *weight > 0) {
        words.retain(|(_, weight)| *weight > 0);
    } else {
        words.iter_mut().for_each(|(_, weight)| *weight = 1);
    }
    let every: u32 = words.iter().map(|(_, weight)| weight).sum();
    let asked = all().iter().filter(|question| family.is_none_or(|name| question.family == name));
    let mut found: Vec<_> = asked.map(|question| (question.weighs(&words), question)).collect();
    let most = found.iter().map(|((weight, _), _)| *weight).max().unwrap_or(0);
    let whole = most == every;
    // Below half of the best one, what they share with the search is only in passing.
    let least = if whole { every } else { most.div_ceil(2) };
    found.retain(|((weight, _), _)| *weight > 0 && *weight >= least);
    found.sort_by_key(|(weights, _)| Reverse(*weights));
    Found {
        whole: whole && !found.is_empty(),
        questions: found.into_iter().map(|(_, question)| question).collect(),
        words: words.into_iter().map(|(word, _)| word).collect(),
    }
}

impl Found {
    /// The figures a case starts with: complete rows of one table for each of the first
    /// questions. Rows that count what someone typed go before the ones that only answer a
    /// question about it.
    pub fn figures(&self, questions: usize, most: usize) -> Vec<&'static Estimate<'static>> {
        let asked = &self.questions[..self.questions.len().min(questions)];
        let each = most / asked.len().max(1);
        let mut kept: Vec<&Estimate> = Vec::new();
        for question in asked {
            let tables = question.tables.iter();
            let mut tables =
                tables.filter(|table| table.annex.is_none_or(|annex| annex == Annex::COMPLETE));
            let first = tables.clone().next();
            let own = tables.find(|table| table.rows.iter().any(|line| self.counted(line)));
            let Some(table) = own.or(first) else { continue };
            let before = kept.len();
            for line in table.rows.iter().filter(|line| own.is_none() || self.counted(line)) {
                let cells: Vec<&Estimate> = line.cells.iter().flatten().copied().collect();
                let own = kept.len() - before;
                if kept.len() + cells.len() <= most && (own == 0 || own + cells.len() <= each) {
                    kept.extend(cells);
                }
            }
        }
        kept
    }

    /// Whether a row counts what someone typed, whatever its question and its topic say.
    fn counted(&self, line: &Line) -> bool {
        line.cells.iter().flatten().any(|row| {
            let own = folded(&[&row.label, &row.population, &row.geography.label]);
            self.words.iter().all(|word| word.is_in(&own))
        })
    }
}

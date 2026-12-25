//! The words Traza understands: the things tables describe, what they say about them, the names
//! fixed by national forms, and the classes of tables. Everything comes from `model/*.txt`, so
//! it can be read and corrected without touching the program.

mod load;

use std::{collections::HashMap, sync::LazyLock};

use crate::{
    source::Kind,
    words::{Vocabulary, Word, without_form},
};

/// What kind of thing a column talks about.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Class {
    Place,
    Person,
    Company,
    Office,
    Act,
    Money,
    Thing,
    Group,
    Idea,
}

/// A thing that tables describe.
#[derive(Debug)]
pub struct Thing {
    pub id: &'static str,
    pub label: &'static str,
    pub class: Class,
    /// The key that finds the same thing in other tables.
    pub hub: Option<&'static str>,
}

/// What a value does in its row.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Role {
    Key,
    Name,
    Class,
    Flag,
    Text,
    Time,
    Place,
    Contact,
    Measure,
    Link,
    /// A characteristic of a person.
    Trait,
    Shape,
    /// Left behind by a program. It means nothing outside its file.
    Tech,
}

/// What a column says about its thing.
#[derive(Debug)]
pub struct Trait {
    pub id: &'static str,
    pub label: &'static str,
    pub role: Role,
    pub convert: &'static str,
}

/// Whether a column may leave its publisher.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Privacy {
    Open,
    /// A company in some rows and a person in others. Only the rows of companies can come.
    Mixed,
    /// About someone's health, origin, beliefs or orientation. Only in totals, never per person.
    Sensitive,
    /// Points to one person. Traza never brings it.
    Personal,
}

/// A name with a fixed meaning.
#[derive(Debug)]
pub struct Phrase {
    pub words: Vec<String>,
    /// Whatever follows is only one of its cases: `gp *`.
    pub open: bool,
    whole: bool,
    kind: Option<Kind>,
    /// `None` when it speaks about whatever the table is about.
    pub thing: Option<&'static Thing>,
    pub says: &'static Trait,
    pub detail: Option<&'static str>,
    pub convert: Option<&'static str>,
    /// Only when the values do not come in the unit that the name suggests.
    pub unit: Option<&'static str>,
    pub privacy: Option<Privacy>,
}

/// Tables of one form whose columns were read one by one beside what their publisher explains.
#[derive(Debug, Default)]
pub struct Checked {
    /// Whether each row is a person, when the rules could not tell.
    pub people: Option<bool>,
    /// What the rules had read wrong, by the name of the column in the source. `None` leaves a
    /// column as it was published, because nobody says what it means.
    columns: HashMap<&'static str, Option<Phrase>>,
}

impl Checked {
    pub fn column(&self, field: &str) -> Option<Option<&Phrase>> {
        self.columns.get(field).map(Option::as_ref)
    }
}

impl Phrase {
    /// Whether it asks for the whole name.
    pub fn whole(&self) -> bool {
        self.whole
    }

    fn fits(&self, kind: Kind) -> bool {
        self.kind.is_none_or(|wanted| wanted == kind)
    }
}

/// What one row of a table is.
#[derive(Debug)]
pub struct Record {
    pub id: &'static str,
    pub label: &'static str,
    pub row: &'static str,
    pub thing: &'static Thing,
    pub topic: &'static Topic,
    pub titles: Vec<Cue>,
    /// `thing` or `thing.trait` or `thing.trait@detail` expected among its columns.
    pub columns: Vec<&'static str>,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Topic {
    pub id: &'static str,
    pub label: &'static str,
    /// Categories of the portal that hold this topic, folded.
    pub categories: Vec<String>,
    /// Words in the names of the offices that publish it.
    pub offices: Vec<Vec<String>>,
}

/// Words in a title that point to a class.
#[derive(Debug)]
pub struct Cue {
    pub words: Vec<String>,
    pub weight: Weight,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Weight {
    /// Common enough to say little by itself.
    Weak,
    Plain,
    /// It settles the matter.
    Certain,
}

#[derive(Debug, Clone, Copy)]
pub enum Term {
    Thing(&'static Thing),
    Says(&'static Trait),
}

pub struct Model {
    pub vocabulary: Vocabulary,
    pub things: &'static [Thing],
    pub says: &'static [Trait],
    pub topics: &'static [Topic],
    pub records: Vec<Record>,
    terms: HashMap<String, Vec<(Vec<String>, Term)>>,
    /// Where the cues of the classes that start with a word are: class and cue.
    cues: HashMap<String, Vec<(usize, usize)>>,
    phrases: HashMap<String, Vec<Phrase>>,
    /// Names that only mean something written exactly so.
    exact: HashMap<String, Vec<Phrase>>,
    /// Names whose meaning depends on what the table is, by class and name.
    within: HashMap<(&'static str, String), Vec<Phrase>>,
    /// Tables whose class was decided by reading them.
    reviewed: HashMap<&'static str, usize>,
    /// Tables read by hand, with the place of their form in `forms`.
    checked: HashMap<&'static str, usize>,
    forms: Vec<Checked>,
}

static MODEL: LazyLock<Model> = LazyLock::new(load::model);

pub fn model() -> &'static Model {
    &MODEL
}

impl Model {
    pub fn thing(&self, id: &str) -> Option<&'static Thing> {
        self.things.iter().find(|thing| thing.id == id)
    }

    pub fn says(&self, id: &str) -> Option<&'static Trait> {
        self.says.iter().find(|says| says.id == id)
    }

    /// The class someone gave a table after reading it, when the rules could not tell.
    pub fn reviewed(&'static self, table: &str) -> Option<&'static Record> {
        self.records.get(*self.reviewed.get(table)?)
    }

    /// What someone found by reading every column of a table.
    pub fn checked(&self, table: &str) -> Option<&Checked> {
        self.forms.get(*self.checked.get(table)?)
    }

    pub fn record(&self, id: &str) -> Option<&Record> {
        self.records.iter().find(|record| record.id == id)
    }

    /// The longest phrase in `words`, with the place where it starts.
    pub fn phrase(&self, words: &[Word], kind: Kind) -> Option<(usize, &Phrase)> {
        let mut best: Option<(usize, &Phrase)> = None;
        for (at, word) in words.iter().enumerate() {
            for phrase in self.phrases.get(&word.text).into_iter().flatten() {
                let whole = phrase.words.len() == words.len();
                if phrase.whole && !whole
                    || !phrase.fits(kind)
                    || !starts(&words[at..], &phrase.words)
                {
                    continue;
                }
                let rank = |p: &Phrase| (p.words.len(), p.whole, p.kind.is_some());
                if best.is_none_or(|(_, other)| rank(phrase) > rank(other)) {
                    best = Some((at, phrase));
                }
            }
        }
        best
    }

    /// The meaning of a name written exactly so, in any table or in tables of one class.
    pub fn exact(&self, name: &str, record: Option<&str>, kind: Kind) -> Option<&Phrase> {
        let name = plain(name);
        let list = match record {
            None => self.exact.get(&name),
            Some(record) => {
                let id = self.records.iter().find(|other| other.id == record)?.id;
                self.within.get(&(id, name))
            }
        };
        let fits = list?.iter().filter(|phrase| phrase.fits(kind));
        fits.max_by_key(|phrase| phrase.kind.is_some())
    }

    /// The cues that `words` contain, each one once, with the place of its class.
    pub fn cues(&self, words: &[Word]) -> Vec<(usize, &Cue)> {
        let mut found: Vec<(usize, usize)> = words
            .iter()
            .enumerate()
            .flat_map(|(at, word)| {
                let starting = self.cues.get(&word.text).into_iter().flatten().copied();
                starting.filter(move |(class, cue)| {
                    starts(&words[at..], &self.records[*class].titles[*cue].words)
                })
            })
            .collect();
        found.sort_unstable();
        found.dedup();
        found.into_iter().map(|(class, cue)| (class, &self.records[class].titles[cue])).collect()
    }

    /// The longest thing or characteristic that starts at the first word.
    pub fn term(&self, words: &[Word]) -> Option<(usize, Term)> {
        self.terms
            .get(&words.first()?.text)?
            .iter()
            .filter(|(pattern, _)| starts(words, pattern))
            .max_by_key(|(pattern, _)| pattern.len())
            .map(|(pattern, term)| (pattern.len(), *term))
    }
}

/// A name in lower case, without accents or marks: `Cód. Mpio` is `cod mpio`.
fn plain(name: &str) -> String {
    traza_kit::text::words(without_form(name)).join(" ")
}

fn starts(words: &[Word], pattern: &[String]) -> bool {
    words.len() >= pattern.len()
        && words.iter().zip(pattern).all(|(word, wanted)| word.text == *wanted)
}

//! The words Traza understands: the things tables describe, what they say about them, the names
//! fixed by national forms, and the classes of tables. Everything comes from `model/*.txt`, so
//! it can be read and corrected without touching the program.

use std::{collections::HashMap, sync::LazyLock};

use crate::{
    source::Kind,
    words::{Vocabulary, Word},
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

/// A name with a fixed meaning.
#[derive(Debug)]
pub struct Phrase {
    pub words: Vec<String>,
    whole: bool,
    kind: Option<Kind>,
    /// `None` when it speaks about whatever the table is about.
    pub thing: Option<&'static Thing>,
    pub says: &'static Trait,
    pub detail: Option<&'static str>,
    pub convert: Option<&'static str>,
    pub personal: bool,
    pub sensitive: bool,
}

impl Phrase {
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
    pub titles: Vec<Vec<String>>,
    /// `thing` or `thing.trait` or `thing.trait@detail` expected among its columns.
    pub columns: Vec<&'static str>,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Topic {
    pub id: &'static str,
    pub label: &'static str,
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
    phrases: HashMap<String, Vec<Phrase>>,
}

static MODEL: LazyLock<Model> = LazyLock::new(Model::load);

pub fn model() -> &'static Model {
    &MODEL
}

const THINGS: &str = include_str!("../model/things.txt");
const TRAITS: &str = include_str!("../model/traits.txt");
const WORDS: &str = include_str!("../model/words.txt");
const PHRASES: &str = include_str!("../model/phrases.txt");
const RECORDS: &str = include_str!("../model/records.txt");
const TOPICS: &str = include_str!("../model/topics.txt");

impl Model {
    pub fn thing(&self, id: &str) -> Option<&'static Thing> {
        self.things.iter().find(|thing| thing.id == id)
    }

    pub fn says(&self, id: &str) -> Option<&'static Trait> {
        self.says.iter().find(|says| says.id == id)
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
                if phrase.whole && !whole || !phrase.fits(kind) || !starts(&words[at..], &phrase.words) {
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

    /// The longest thing or characteristic that starts at the first word.
    pub fn term(&self, words: &[Word]) -> Option<(usize, Term)> {
        self.terms
            .get(&words.first()?.text)?
            .iter()
            .filter(|(pattern, _)| starts(words, pattern))
            .max_by_key(|(pattern, _)| pattern.len())
            .map(|(pattern, term)| (pattern.len(), *term))
    }

    fn load() -> Self {
        let mut vocabulary = Vocabulary::default();
        for line in lines(WORDS) {
            let (word, variants) = line.split_once(':').expect("word: variants");
            vocabulary.learn(word);
            variants.split_whitespace().for_each(|written| vocabulary.variant(written, word));
        }
        let things: Vec<(Thing, &str)> = lines(THINGS).map(thing).collect();
        let says: Vec<(Trait, &str)> = lines(TRAITS).map(says).collect();
        let texts = things.iter().map(|(_, words)| *words).chain(says.iter().map(|(_, w)| *w));
        let patterns = lines(PHRASES).map(|line| line.split("=>").next().unwrap_or_default());
        for text in texts.chain(patterns) {
            text.split(|c: char| !c.is_alphanumeric()).for_each(|word| vocabulary.learn(word));
        }
        vocabulary.close();

        let mut terms: HashMap<String, Vec<(Vec<String>, Term)>> = HashMap::new();
        let mut add = |text: &str, term: Term, vocabulary: &Vocabulary| {
            for written in text.split(',') {
                let words = pattern(vocabulary, written);
                if let Some(first) = words.first() {
                    terms.entry(first.clone()).or_default().push((words, term));
                }
            }
        };
        let (things, thing_words): (Vec<Thing>, Vec<&str>) = things.into_iter().unzip();
        let (says, says_words): (Vec<Trait>, Vec<&str>) = says.into_iter().unzip();
        let (things, says): (&'static [Thing], &'static [Trait]) = (things.leak(), says.leak());
        for (says, text) in says.iter().zip(says_words) {
            add(text, Term::Says(says), &vocabulary);
        }
        for (thing, text) in things.iter().zip(thing_words) {
            add(text, Term::Thing(thing), &vocabulary);
        }

        let topics: &'static [Topic] = lines(TOPICS)
            .map(|line| {
                let [id, label] = cells(line);
                Topic { id, label }
            })
            .collect::<Vec<_>>()
            .leak();
        let mut phrases: HashMap<String, Vec<Phrase>> = HashMap::new();
        for line in lines(PHRASES) {
            let phrase = phrase(line, &vocabulary, things, says);
            if let Some(first) = phrase.words.first() {
                phrases.entry(first.clone()).or_default().push(phrase);
            }
        }
        let records = lines(RECORDS).map(|line| record(line, &vocabulary, things, topics)).collect();
        Self { vocabulary, things, says, topics, records, terms, phrases }
    }
}

fn starts(words: &[Word], pattern: &[String]) -> bool {
    words.len() >= pattern.len() && words.iter().zip(pattern).all(|(word, wanted)| word.text == *wanted)
}

fn pattern(vocabulary: &Vocabulary, text: &str) -> Vec<String> {
    vocabulary.read(text).into_iter().map(|word| word.text).collect()
}

fn lines(text: &'static str) -> impl Iterator<Item = &'static str> {
    text.lines().map(str::trim).filter(|line| {
        !line.is_empty() && (!line.starts_with('#') || line.starts_with("# =") && line.contains("=>"))
    })
}

fn cells<const N: usize>(line: &'static str) -> [&'static str; N] {
    let mut cells = line.splitn(N, '|').map(str::trim);
    std::array::from_fn(|_| cells.next().unwrap_or_else(|| panic!("incomplete line: {line}")))
}

fn thing(line: &'static str) -> (Thing, &'static str) {
    let [id, label, class, words, hub] = cells(line);
    let class = match class {
        "place" => Class::Place,
        "person" => Class::Person,
        "company" => Class::Company,
        "office" => Class::Office,
        "act" => Class::Act,
        "money" => Class::Money,
        "thing" => Class::Thing,
        "group" => Class::Group,
        "idea" => Class::Idea,
        other => panic!("unknown class {other}"),
    };
    (Thing { id, label, class, hub: (!hub.is_empty()).then_some(hub) }, words)
}

fn says(line: &'static str) -> (Trait, &'static str) {
    let [id, label, role, words, convert] = cells(line);
    let role = match role {
        "key" => Role::Key,
        "name" => Role::Name,
        "class" => Role::Class,
        "flag" => Role::Flag,
        "text" => Role::Text,
        "time" => Role::Time,
        "place" => Role::Place,
        "contact" => Role::Contact,
        "measure" => Role::Measure,
        "link" => Role::Link,
        "trait" => Role::Trait,
        "shape" => Role::Shape,
        "tech" => Role::Tech,
        other => panic!("unknown role {other}"),
    };
    (Trait { id, label, role, convert }, words)
}

fn phrase(
    line: &'static str,
    vocabulary: &Vocabulary,
    things: &'static [Thing],
    all: &'static [Trait],
) -> Phrase {
    let (written, meaning) = line.split_once("=>").expect("pattern => meaning");
    let written = written.trim();
    let whole = written.starts_with("= ");
    let written = written.trim_start_matches("= ");
    let (written, kind) = match written.rsplit_once('/') {
        Some((text, "n")) => (text, Some(Kind::Number)),
        Some((text, "t" | "texto")) => (text, Some(Kind::Text)),
        _ => (written, None),
    };
    let mut meaning = meaning.trim();
    let (mut convert, mut personal, mut sensitive) = (None, false, false);
    while let Some((rest, mark)) = meaning.rsplit_once(' ')
        && let Some(sign) = mark.chars().next().filter(|c| matches!(c, '#' | '!'))
    {
        match (sign, &mark[1..]) {
            ('#', name) => convert = Some(name),
            (_, "personal") => personal = true,
            (_, "sensitive") => sensitive = true,
            (_, other) => panic!("unknown mark {other}"),
        }
        meaning = rest.trim();
    }
    let (target, detail) = match meaning.split_once('@') {
        Some((target, detail)) => (target, Some(detail)),
        None => (meaning, None),
    };
    let (thing, says) = target.split_once('.').expect("thing.trait");
    let known = |id| things.iter().find(|thing| thing.id == id).unwrap_or_else(|| panic!("{line}"));
    Phrase {
        words: pattern(vocabulary, written),
        whole,
        kind,
        thing: (thing != "*").then(|| known(thing)),
        says: all.iter().find(|other| other.id == says).unwrap_or_else(|| panic!("{line}")),
        detail,
        convert,
        personal,
        sensitive,
    }
}

fn record(
    line: &'static str,
    vocabulary: &Vocabulary,
    things: &'static [Thing],
    topics: &'static [Topic],
) -> Record {
    let [id, label, row, thing, topic, titles, columns] = cells(line);
    Record {
        id,
        label,
        row,
        thing: things.iter().find(|other| other.id == thing).unwrap_or_else(|| panic!("{line}")),
        topic: topics.iter().find(|other| other.id == topic).unwrap_or_else(|| panic!("{line}")),
        titles: titles.split(',').map(|text| pattern(vocabulary, text)).collect(),
        columns: columns.split(',').map(str::trim).filter(|text| !text.is_empty()).collect(),
    }
}

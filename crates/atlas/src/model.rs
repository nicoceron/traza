//! The words Traza understands: the things tables describe, what they say about them, the names
//! fixed by national forms, and the classes of tables. Everything comes from `model/*.txt`, so
//! it can be read and corrected without touching the program.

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
    /// What the rules had read wrong, by the name of the column in the source. `None` when
    /// neither its name nor its explanation says what it is.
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
const WITHIN: &str = include_str!("../model/within.txt");
const REVIEWED: &str = include_str!("../model/reviewed.txt");
const COLUMNS: &str = include_str!("../model/columns.txt");
/// Words that publishers use in their descriptions. `examples/lint.rs` writes the list.
const SPANISH: &str = include_str!("../model/spanish.txt");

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

    fn load() -> Self {
        let mut vocabulary = Vocabulary::default();
        for line in lines(WORDS) {
            let (word, variants) = line.split_once(':').expect("word: variants");
            vocabulary.learn(word);
            variants.split_whitespace().for_each(|written| vocabulary.variant(written, word));
        }
        lines(SPANISH).flat_map(str::split_whitespace).for_each(|word| vocabulary.accept(word));
        let things: Vec<(Thing, &str)> = lines(THINGS).map(thing).collect();
        let says: Vec<(Trait, &str)> = lines(TRAITS).map(says).collect();
        let texts = things.iter().map(|(_, words)| *words).chain(says.iter().map(|(_, w)| *w));
        let patterns = lines(PHRASES)
            .filter(|line| !line.starts_with("== "))
            .map(|line| line.split("=>").next().unwrap_or_default());
        for text in texts.chain(patterns) {
            text.split(|c: char| !c.is_alphanumeric()).for_each(|word| vocabulary.learn(word));
        }
        for text in lines(RECORDS).filter_map(|line| line.split('|').nth(5)) {
            text.split(|c: char| !c.is_alphanumeric()).for_each(|word| vocabulary.learn_new(word));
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
                let [id, label, categories, offices] = cells(line);
                let list = |text: &'static str, mark: char| {
                    text.split(mark).map(str::trim).filter(|text| !text.is_empty())
                };
                Topic {
                    id,
                    label,
                    categories: list(categories, ';').map(traza_kit::text::fold).collect(),
                    offices: list(offices, ',').map(|text| pattern(&vocabulary, text)).collect(),
                }
            })
            .collect::<Vec<_>>()
            .leak();
        let mut phrases: HashMap<String, Vec<Phrase>> = HashMap::new();
        let mut exact: HashMap<String, Vec<Phrase>> = HashMap::new();
        for line in lines(PHRASES) {
            let phrase = phrase(line, &vocabulary, things, says);
            if let Some(name) = line.strip_prefix("== ").and_then(|line| line.split("=>").next()) {
                let name = name.trim().trim_end_matches("/n").trim_end_matches("/t");
                exact.entry(plain(name)).or_default().push(phrase);
            } else if let Some(first) = phrase.words.first() {
                phrases.entry(first.clone()).or_default().push(phrase);
            }
        }
        let records: Vec<Record> =
            lines(RECORDS).map(|line| record(line, &vocabulary, things, topics)).collect();
        let mut cues: HashMap<String, Vec<(usize, usize)>> = HashMap::new();
        for (class, record) in records.iter().enumerate() {
            for (at, cue) in record.titles.iter().enumerate() {
                if let Some(first) = cue.words.first() {
                    cues.entry(first.clone()).or_default().push((class, at));
                }
            }
        }
        let mut within: HashMap<(&'static str, String), Vec<Phrase>> = HashMap::new();
        for line in lines(WITHIN) {
            let (classes, rule) = line.split_once(':').expect("classes: name => meaning");
            let name = rule.split("=>").next().unwrap_or_default().trim();
            let name = plain(name.trim_end_matches("/n").trim_end_matches("/t"));
            for class in classes.split_whitespace() {
                let id = records.iter().find(|record| record.id == class);
                let id = id.unwrap_or_else(|| panic!("unknown class {class}")).id;
                let phrase = phrase(rule, &vocabulary, things, says);
                within.entry((id, name.clone())).or_default().push(phrase);
            }
        }
        let mut reviewed: HashMap<&'static str, usize> = HashMap::new();
        for line in lines(REVIEWED) {
            let (class, tables) = line.split_once(':').expect("class: tables");
            let at = records.iter().position(|record| record.id == class.trim());
            let at = at.unwrap_or_else(|| panic!("unknown class {class}"));
            for table in tables.split_whitespace() {
                assert!(reviewed.insert(table, at).is_none(), "{table} was reviewed twice");
            }
        }
        let mut checked: HashMap<&'static str, usize> = HashMap::new();
        let mut forms: Vec<Checked> = Vec::new();
        for line in lines(COLUMNS) {
            if let Some((field, meaning)) = line.split_once("=>") {
                let known = meaning.trim() != "literal";
                let rule = known.then(|| phrase(line, &vocabulary, things, says));
                let form = forms.last_mut().unwrap_or_else(|| panic!("no table for {line}"));
                assert!(form.columns.insert(field.trim(), rule).is_none(), "twice: {line}");
                continue;
            }
            let (tables, people) = line.split_once(':').expect("tables: or field => meaning");
            let people = match people.trim() {
                "" => None,
                "people" => Some(true),
                "not people" => Some(false),
                other => panic!("unknown mark {other}"),
            };
            for table in tables.split_whitespace() {
                assert!(checked.insert(table, forms.len()).is_none(), "{table} was read twice");
            }
            forms.push(Checked { people, ..Checked::default() });
        }
        Self {
            vocabulary,
            things,
            says,
            topics,
            records,
            terms,
            cues,
            phrases,
            exact,
            within,
            reviewed,
            checked,
            forms,
        }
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

fn cue(vocabulary: &Vocabulary, text: &str) -> Cue {
    let weight = match text.chars().next() {
        Some('~') => Weight::Weak,
        Some('!') => Weight::Certain,
        _ => Weight::Plain,
    };
    Cue { words: pattern(vocabulary, text.trim_start_matches(['~', '!'])), weight }
}

fn pattern(vocabulary: &Vocabulary, text: &str) -> Vec<String> {
    vocabulary.read(text).into_iter().map(|word| word.text).collect()
}

fn lines(text: &'static str) -> impl Iterator<Item = &'static str> {
    text.lines().map(str::trim).filter(|line| !line.is_empty() && !line.starts_with('#'))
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
    let whole = written.starts_with('=');
    let written = written.trim_start_matches('=').trim();
    let open = written.ends_with('*');
    let written = written.trim_end_matches('*').trim();
    let (written, kind) = match written.rsplit_once('/') {
        Some((text, "n")) => (text, Some(Kind::Number)),
        Some((text, "t" | "texto")) => (text, Some(Kind::Text)),
        _ => (written, None),
    };
    let (mut meaning, unit) = match meaning.split_once('[') {
        Some((meaning, unit)) => (meaning.trim(), Some(unit.trim_end_matches(']'))),
        None => (meaning.trim(), None),
    };
    let (mut convert, mut privacy) = (None, None);
    while let Some((rest, mark)) = meaning.rsplit_once(' ')
        && let Some(sign) = mark.chars().next().filter(|c| matches!(c, '#' | '!'))
    {
        match (sign, &mark[1..]) {
            ('#', name) => convert = Some(name),
            (_, "personal") => privacy = Some(Privacy::Personal),
            (_, "sensitive") => privacy = Some(Privacy::Sensitive),
            (_, "mixed") => privacy = Some(Privacy::Mixed),
            (_, "open") => privacy = Some(Privacy::Open),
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
        open,
        whole,
        kind,
        thing: (thing != "*").then(|| known(thing)),
        says: all.iter().find(|other| other.id == says).unwrap_or_else(|| panic!("{line}")),
        detail,
        convert,
        unit,
        privacy,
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
        titles: titles.split(',').map(|text| cue(vocabulary, text.trim())).collect(),
        columns: columns.split(',').map(str::trim).filter(|text| !text.is_empty()).collect(),
    }
}

//! Reads the files of `model/`, which people write by hand. A mistake in one of them stops the
//! program as soon as it starts, with the line to correct.

use std::collections::HashMap;

use super::{
    Checked, Class, Cue, Model, Phrase, Privacy, Record, Role, Term, Thing, Topic, Trait, Weight,
    plain,
};
use crate::{source::Kind, words::Vocabulary};

const THINGS: &str = include_str!("../../model/things.txt");
const TRAITS: &str = include_str!("../../model/traits.txt");
const WORDS: &str = include_str!("../../model/words.txt");
const PHRASES: &str = include_str!("../../model/phrases.txt");
const RECORDS: &str = include_str!("../../model/records.txt");
const TOPICS: &str = include_str!("../../model/topics.txt");
const WITHIN: &str = include_str!("../../model/within.txt");
const REVIEWED: &str = include_str!("../../model/reviewed.txt");
const COLUMNS: &str = include_str!("../../model/columns.txt");
/// Words that publishers use in their descriptions. `examples/lint.rs` writes the list.
const SPANISH: &str = include_str!("../../model/spanish.txt");

/// The things and the characteristics that columns speak about.
#[derive(Clone, Copy)]
struct Known {
    things: &'static [Thing],
    says: &'static [Trait],
}

pub(super) fn model() -> Model {
    let things: Vec<(Thing, &str)> = lines(THINGS).map(thing).collect();
    let says: Vec<(Trait, &str)> = lines(TRAITS).map(says).collect();
    let written = things.iter().map(|(_, words)| *words).chain(says.iter().map(|(_, w)| *w));
    let vocabulary = vocabulary(written);
    let (things, thing_words): (Vec<Thing>, Vec<&str>) = things.into_iter().unzip();
    let (says, says_words): (Vec<Trait>, Vec<&str>) = says.into_iter().unzip();
    let known = Known { things: things.leak(), says: says.leak() };

    let mut terms: HashMap<String, Vec<(Vec<String>, Term)>> = HashMap::new();
    let says = known.says.iter().map(Term::Says).zip(says_words);
    for (term, text) in says.chain(known.things.iter().map(Term::Thing).zip(thing_words)) {
        for written in text.split(',') {
            let words = pattern(&vocabulary, written);
            if let Some(first) = words.first() {
                terms.entry(first.clone()).or_default().push((words, term));
            }
        }
    }
    let topics: &'static [Topic] =
        lines(TOPICS).map(|line| topic(line, &vocabulary)).collect::<Vec<_>>().leak();
    let records: Vec<Record> =
        lines(RECORDS).map(|line| record(line, &vocabulary, known.things, topics)).collect();
    let mut cues: HashMap<String, Vec<(usize, usize)>> = HashMap::new();
    for (class, record) in records.iter().enumerate() {
        for (at, cue) in record.titles.iter().enumerate() {
            if let Some(first) = cue.words.first() {
                cues.entry(first.clone()).or_default().push((class, at));
            }
        }
    }
    let (phrases, exact) = phrases(&vocabulary, known);
    let (checked, forms) = checked(&vocabulary, known);
    Model {
        within: within(&vocabulary, known, &records),
        reviewed: reviewed(&records),
        vocabulary,
        things: known.things,
        says: known.says,
        topics,
        records,
        terms,
        cues,
        phrases,
        exact,
        checked,
        forms,
    }
}

/// Every word that the model knows, with the ways publishers write it.
fn vocabulary(written: impl Iterator<Item = &'static str>) -> Vocabulary {
    let mut vocabulary = Vocabulary::default();
    for line in lines(WORDS) {
        let (word, variants) = line.split_once(':').expect("word: variants");
        vocabulary.learn(word);
        variants.split_whitespace().for_each(|written| vocabulary.variant(written, word));
    }
    lines(SPANISH).flat_map(str::split_whitespace).for_each(|word| vocabulary.accept(word));
    let patterns = lines(PHRASES)
        .filter(|line| !line.starts_with("== "))
        .map(|line| line.split("=>").next().unwrap_or_default());
    for text in written.chain(patterns) {
        text.split(|c: char| !c.is_alphanumeric()).for_each(|word| vocabulary.learn(word));
    }
    for text in lines(RECORDS).filter_map(|line| line.split('|').nth(5)) {
        text.split(|c: char| !c.is_alphanumeric()).for_each(|word| vocabulary.learn_new(word));
    }
    vocabulary.close();
    vocabulary
}

type Phrases = HashMap<String, Vec<Phrase>>;

/// Phrases by their first word, and the names that only mean something when they are whole.
fn phrases(vocabulary: &Vocabulary, known: Known) -> (Phrases, Phrases) {
    let (mut phrases, mut exact) = (Phrases::new(), Phrases::new());
    for line in lines(PHRASES) {
        let phrase = phrase(line, vocabulary, known);
        if let Some(line) = line.strip_prefix("== ") {
            exact.entry(name(line)).or_default().push(phrase);
        } else if let Some(first) = phrase.words.first() {
            phrases.entry(first.clone()).or_default().push(phrase);
        }
    }
    (phrases, exact)
}

/// The name on the left of a rule, without the type it asks for.
fn name(rule: &str) -> String {
    let name = rule.split("=>").next().unwrap_or_default().trim();
    plain(name.trim_end_matches("/n").trim_end_matches("/t"))
}

/// What some names mean only in tables of one class.
fn within(
    vocabulary: &Vocabulary,
    known: Known,
    records: &[Record],
) -> HashMap<(&'static str, String), Vec<Phrase>> {
    let mut within: HashMap<_, Vec<Phrase>> = HashMap::new();
    for line in lines(WITHIN) {
        let (classes, rule) = line.split_once(':').expect("classes: name => meaning");
        for class in classes.split_whitespace() {
            let id = records[class_at(records, class)].id;
            let phrase = phrase(rule, vocabulary, known);
            within.entry((id, name(rule))).or_default().push(phrase);
        }
    }
    within
}

fn class_at(records: &[Record], class: &str) -> usize {
    let at = records.iter().position(|record| record.id == class);
    at.unwrap_or_else(|| panic!("unknown class {class}"))
}

/// The class that someone gave to a table after reading it.
fn reviewed(records: &[Record]) -> HashMap<&'static str, usize> {
    let mut reviewed = HashMap::new();
    for line in lines(REVIEWED) {
        let (class, tables) = line.split_once(':').expect("class: tables");
        let at = class_at(records, class.trim());
        for table in tables.split_whitespace() {
            assert!(reviewed.insert(table, at).is_none(), "{table} was reviewed twice");
        }
    }
    reviewed
}

/// The tables that someone read column by column, and what they found.
fn checked(vocabulary: &Vocabulary, known: Known) -> (HashMap<&'static str, usize>, Vec<Checked>) {
    let mut checked = HashMap::new();
    let mut forms: Vec<Checked> = Vec::new();
    for line in lines(COLUMNS) {
        if let Some((field, meaning)) = line.split_once("=>") {
            let rule = (meaning.trim() != "literal").then(|| phrase(line, vocabulary, known));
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
    (checked, forms)
}

fn topic(line: &'static str, vocabulary: &Vocabulary) -> Topic {
    let [id, label, categories, offices] = cells(line);
    let list = |text: &'static str, mark: char| {
        text.split(mark).map(str::trim).filter(|text| !text.is_empty())
    };
    Topic {
        id,
        label,
        categories: list(categories, ';').map(traza_kit::text::fold).collect(),
        offices: list(offices, ',').map(|text| pattern(vocabulary, text)).collect(),
    }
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

fn phrase(line: &'static str, vocabulary: &Vocabulary, known: Known) -> Phrase {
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
    let named =
        |id| known.things.iter().find(|thing| thing.id == id).unwrap_or_else(|| panic!("{line}"));
    Phrase {
        words: pattern(vocabulary, written),
        open,
        whole,
        kind,
        thing: (thing != "*").then(|| named(thing)),
        says: known.says.iter().find(|other| other.id == says).unwrap_or_else(|| panic!("{line}")),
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

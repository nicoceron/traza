//! Says what one column means: which thing it talks about, what it says about it and how sure
//! Traza is. The answer is always a rule that a person can read and correct in `model/`.

mod compare;
mod lead;
mod shape;
mod terms;
mod unit;

pub use shape::is_year;

use crate::{
    model::{Model, Phrase, Privacy, Role, Thing, Trait},
    source::{Column, Kind},
    words::Word,
};
use compare::compare;
use lead::{by_words, from_phrase};
use shape::{
    asks, by_actor, by_description, by_level, by_question, by_shape, by_type, is_unspsc,
    settle_type,
};
use unit::unit;

/// How sure Traza is of a meaning.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Sure {
    /// Kept as published. Only its type is known.
    Literal,
    /// The name or the description suggest it.
    Likely,
    /// A rule names it: the words of a law, a national form or an unambiguous name.
    Rule,
    /// The whole table was read column by column beside what its publisher explains.
    Checked,
}

/// What Traza understood of one column on its own.
#[derive(Debug, Clone)]
pub struct Meaning {
    /// `None` when it speaks about whatever the table is about.
    pub thing: Option<&'static Thing>,
    pub says: Option<&'static Trait>,
    /// What tells it from a similar column, such as `residencia` or `2019`.
    pub detail: String,
    pub convert: &'static str,
    pub unit: Option<&'static str>,
    pub sure: Sure,
    pub why: Why,
    /// Only when a rule says it. The table decides the rest.
    pub privacy: Option<Privacy>,
    /// A law or a national form gave the name its meaning, so no sentence can change it.
    fixed: bool,
}

/// What the meaning rests on.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Why {
    Phrase,
    Words,
    Description,
    Type,
    Nothing,
}

impl Meaning {
    fn new(thing: Option<&'static Thing>, says: &'static Trait, sure: Sure, why: Why) -> Self {
        Self {
            thing,
            says: Some(says),
            detail: String::new(),
            convert: says.convert,
            unit: None,
            sure,
            why,
            privacy: None,
            fixed: false,
        }
    }

    /// Nobody says what it means: it stays as it was published.
    pub fn literal() -> Self {
        Self {
            thing: None,
            says: None,
            detail: String::new(),
            convert: "texto",
            unit: None,
            sure: Sure::Literal,
            why: Why::Nothing,
            privacy: None,
            fixed: false,
        }
    }

    /// Keeps the thing and changes what is said about it.
    pub fn turn(&mut self, says: &'static Trait) {
        self.says = Some(says);
        self.convert = says.convert;
    }
}

/// Reads a column by its name, checks it against its description and then against its type.
///
/// `name` is the published one, except for marks that only the whole table explains, such as the
/// `F` and `M` of a column per sex.
pub fn read(model: &Model, name: &str, column: &Column) -> Meaning {
    let words = model.vocabulary.read(name);
    let meaning = model
        .exact(name, None, column.kind)
        .map(|phrase| Meaning { fixed: true, ..from_phrase(model, Vec::new(), phrase) })
        .or_else(|| by_question(model, name, &words, column.kind))
        .or_else(|| by_actor(model, name, column))
        .or_else(|| by_shape(model, &words, column.kind))
        .or_else(|| by_level(model, name, &words))
        .or_else(|| by_words(model, &words, column.kind))
        .or_else(|| by_description(model, column))
        .or_else(|| by_type(model, column.kind))
        .unwrap_or_else(Meaning::literal);
    settled(model, column, meaning)
}

/// What a name means only in tables of one class.
pub fn read_within(model: &Model, column: &Column, record: &str) -> Option<Meaning> {
    let phrase = model.exact(&column.name, Some(record), column.kind)?;
    Some(read_by(model, column, phrase))
}

/// What a rule written for this very column says.
pub fn read_by(model: &Model, column: &Column, rule: &Phrase) -> Meaning {
    let meaning = Meaning { fixed: true, ..from_phrase(model, Vec::new(), rule) };
    settled(model, column, meaning)
}

fn settled(model: &Model, column: &Column, mut meaning: Meaning) -> Meaning {
    let loose = meaning.says.is_none_or(|says| !matches!(says.role, Role::Trait | Role::Flag));
    if !meaning.fixed
        && loose
        && column.kind == Kind::Text
        && asks(&column.name)
        && let Some(flag) = model.says("marca")
    {
        meaning.turn(flag);
        meaning.detail = join(model.vocabulary.read(&column.name).iter());
        meaning.sure = Sure::Rule;
        return meaning;
    }
    if !meaning.fixed && matches!(meaning.why, Why::Words | Why::Phrase) {
        compare(model, column, &mut meaning);
    }
    settle_type(model, column.kind, &mut meaning);
    // "Orden" as a number is the place in a list and not the level of an office.
    let order =
        matches!(model.vocabulary.read(&column.name).as_slice(), [word] if word.text == "orden");
    if order
        && column.kind == Kind::Number
        && let Some(code) = model.says("codigo")
    {
        meaning.turn(code);
    }
    if !meaning.fixed
        && is_unspsc(column)
        && let Some(code) = model.says("codigo")
    {
        meaning.turn(code);
        meaning.thing = model.thing("producto");
        meaning.convert = "unspsc";
        meaning.sure = Sure::Rule;
    }
    meaning.unit = meaning.unit.or_else(|| unit(&column.name, &column.about, &meaning));
    if !meaning.fixed {
        tidy(model, &column.name, &mut meaning);
    }
    meaning
}

/// In "valor total en pesos" neither "valor" nor "pesos" tells the column from a similar one, and
/// "sin" only does with the word that follows it.
fn tidy(model: &Model, name: &str, meaning: &mut Meaning) {
    let Some(says) = meaning.says else { return };
    let pesos = meaning.unit.is_some_and(|unit| unit.ends_with("pesos"));
    let told = |word: &&str| *word != says.id && !(pesos && matches!(*word, "pesos" | "$" | "cop"));
    let mut detail: Vec<&str> = meaning.detail.split(' ').filter(told).collect();
    let words = model.vocabulary.read(name);
    let lacking = words.windows(2).find(|pair| pair[0].text == "sin").map(|pair| &*pair[1].text);
    if let Some(at) = detail.iter().position(|word| *word == "sin")
        && let Some(next) = lacking
        && detail.get(at + 1) != Some(&next)
    {
        detail.insert(at + 1, next);
    }
    meaning.detail = detail.join(" ");
}

fn join<'a>(words: impl Iterator<Item = &'a Word>) -> String {
    words.map(|word| word.text.as_str()).collect::<Vec<_>>().join(" ")
}

//! Says what one column means: which thing it talks about, what it says about it and how sure
//! Traza is. The answer is always a rule that a person can read and correct in `model/`.

use crate::{
    model::{Class, Model, Phrase, Role, Term, Thing, Trait},
    source::{Column, Kind},
    words::Word,
};

/// How sure Traza is of a meaning.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Sure {
    /// Kept as published. Only its type is known.
    Literal,
    /// The name or the description suggest it.
    Likely,
    /// A rule names it: the words of a law, a national form or an unambiguous name.
    Rule,
    /// Someone compared the values with the documentation of the source.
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
    pub personal: bool,
    pub sensitive: bool,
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
            personal: false,
            sensitive: false,
        }
    }
}

/// Reads a column by its name, then by its description, then by its type.
pub fn read(model: &Model, column: &Column) -> Meaning {
    let words = model.vocabulary.read(&column.name);
    let mut meaning = by_words(model, &words, column.kind)
        .or_else(|| by_description(model, column))
        .or_else(|| by_type(model, column.kind))
        .unwrap_or_else(|| Meaning {
            thing: None,
            says: None,
            detail: String::new(),
            convert: "texto",
            unit: None,
            sure: Sure::Literal,
            why: Why::Nothing,
            personal: false,
            sensitive: false,
        });
    settle_type(model, column.kind, &mut meaning);
    meaning.unit = unit(&column.name, &column.about, &meaning);
    meaning
}

fn by_words(model: &Model, words: &[Word], kind: Kind) -> Option<Meaning> {
    if let Some((at, phrase)) = model.phrase(words, kind) {
        return Some(from_phrase(model, words, at, phrase));
    }
    from_terms(model, words, kind)
}

fn from_phrase(model: &Model, words: &[Word], at: usize, phrase: &Phrase) -> Meaning {
    let rest: Vec<Word> =
        words[..at].iter().chain(&words[at + phrase.words.len()..]).cloned().collect();
    let mut thing = phrase.thing;
    // "Estado civil de la madre" is about the mother, not about any person.
    if thing.is_some_and(|thing| matches!(thing.id, "persona")) || thing.is_none() {
        thing = things(model, &rest).find(|other| other.class == Class::Person).or(thing);
    }
    let named = rest.iter().all(|word| word.known);
    let sure = if named { Sure::Rule } else { Sure::Likely };
    let mut meaning = Meaning::new(thing, phrase.says, sure, Why::Phrase);
    meaning.convert = phrase.convert.unwrap_or(phrase.says.convert);
    meaning.personal = phrase.personal;
    meaning.sensitive = phrase.sensitive;
    let skip = thing.filter(|thing| Some(thing.id) != phrase.thing.map(|t| t.id));
    meaning.detail = detail(phrase.detail, &rest, skip.map(|thing| thing.id));
    meaning
}

fn things<'a>(model: &'a Model, words: &'a [Word]) -> impl Iterator<Item = &'static Thing> + 'a {
    (0..words.len()).filter_map(|at| match model.term(&words[at..]) {
        Some((_, Term::Thing(thing))) => Some(thing),
        _ => None,
    })
}

enum Part {
    Thing(&'static Thing, bool),
    Says(&'static Trait),
    Number,
    Other(String, bool),
}

fn from_terms(model: &Model, words: &[Word], kind: Kind) -> Option<Meaning> {
    let parts = parts(model, words);
    let says: Vec<&'static Trait> =
        parts.iter().filter_map(|part| if let Part::Says(says) = part { Some(*says) } else { None }).collect();
    let numbered = matches!(parts.first(), Some(Part::Number));
    let first = parts.iter().find_map(|part| match part {
        Part::Thing(thing, plural) => Some((*thing, *plural)),
        _ => None,
    });
    let head = head(&says);
    let (thing, says, head_word) = match (head, first) {
        (Some(says), thing) => (thing.map(|(thing, _)| thing), says, true),
        (None, Some((thing, plural))) if numbered => {
            let counted = plural || kind == Kind::Number && thing.class == Class::Group;
            (Some(thing), model.says(if counted { "cantidad" } else { "codigo" })?, true)
        }
        (None, Some((thing, plural))) => (Some(thing), alone(model, thing, plural, kind)?, false),
        (None, None) if numbered => (None, model.says("codigo")?, true),
        (None, None) => return None,
    };
    let unknown = parts.iter().filter(|part| matches!(part, Part::Other(_, false))).count();
    let sure = if unknown == 0 && (head_word || first.is_some()) { Sure::Rule } else { Sure::Likely };
    let mut meaning = Meaning::new(thing, says, sure, Why::Words);
    let mut rest = Vec::new();
    let mut used_thing = false;
    let mut used_says = false;
    for part in &parts {
        match part {
            Part::Thing(other, _) if !used_thing && thing.is_some_and(|t| t.id == other.id) => {
                used_thing = true;
            }
            Part::Thing(other, _) => rest.push(other.id.replace('_', " ")),
            Part::Says(other) if !used_says && other.id == says.id => used_says = true,
            Part::Says(other) => rest.push(other.id.replace('_', " ")),
            Part::Other(text, _) => rest.push(text.clone()),
            Part::Number => {}
        }
    }
    meaning.detail = rest.join(" ");
    Some(meaning)
}

fn parts(model: &Model, words: &[Word]) -> Vec<Part> {
    let mut parts = Vec::new();
    let mut at = 0;
    while at < words.len() {
        let word = &words[at];
        if word.text == "numero" {
            parts.push(Part::Number);
            at += 1;
        } else if let Some((size, term)) = model.term(&words[at..]) {
            let plural = words[at..at + size].iter().any(|word| word.plural);
            parts.push(match term {
                Term::Thing(thing) => Part::Thing(thing, plural),
                Term::Says(says) => Part::Says(says),
            });
            at += size;
        } else {
            let number = word.text.bytes().all(|b| b.is_ascii_digit());
            parts.push(Part::Other(word.text.clone(), word.known || number));
            at += 1;
        }
    }
    parts
}

/// The characteristic that decides, when a name has several.
fn head(says: &[&'static Trait]) -> Option<&'static Trait> {
    let first = *says.first()?;
    let later = |wanted: &dyn Fn(&Trait) -> bool| says[1..].iter().find(|other| wanted(other)).copied();
    let chosen = match first.id {
        // "Total valor pagado" is money; "Cantidad de área" is an area.
        "cantidad" => later(&|other| other.role == Role::Measure && other.id != "cantidad"),
        // "Valor porcentaje" and "valor promedio" keep what qualifies them.
        "valor" => later(&|other| {
            matches!(other.id, "porcentaje" | "tasa" | "area" | "minimo" | "maximo" | "promedio")
        }),
        // "Código tipo de vinculación" is a type, written as a code.
        "codigo" | "nombre" | "descripcion" => {
            later(&|other| matches!(other.role, Role::Class | Role::Trait | Role::Time))
        }
        _ => None,
    };
    Some(chosen.unwrap_or(first))
}

/// What a thing says when it is the whole name.
fn alone(model: &Model, thing: &Thing, plural: bool, kind: Kind) -> Option<&'static Trait> {
    let number = kind == Kind::Number;
    model.says(match thing.class {
        Class::Money if number => "valor",
        Class::Money => "nombre",
        Class::Group if number => "cantidad",
        Class::Group => "marca",
        Class::Idea if number => "resultado",
        Class::Place | Class::Office | Class::Company | Class::Person if number && !plural => {
            "codigo"
        }
        _ if number => "cantidad",
        _ => "nombre",
    })
}

fn by_description(model: &Model, column: &Column) -> Option<Meaning> {
    let sentence = column.about.split(['.', ';', '\n', '(']).next()?;
    let words = model.vocabulary.read(sentence);
    if words.is_empty() || words.len() > 14 {
        return None;
    }
    let mut meaning = by_words(model, &words[..words.len().min(8)], column.kind)?;
    meaning.sure = Sure::Likely;
    meaning.why = Why::Description;
    let name = model.vocabulary.read(&column.name);
    meaning.detail = name.iter().map(|word| word.text.as_str()).collect::<Vec<_>>().join(" ");
    Some(meaning)
}

fn by_type(model: &Model, kind: Kind) -> Option<Meaning> {
    let says = model.says(match kind {
        Kind::Date => "fecha",
        Kind::Link => "enlace",
        Kind::Checkbox => "marca",
        Kind::Point => "coordenada",
        Kind::Shape => "geometria",
        Kind::Text | Kind::Number => return None,
    })?;
    Some(Meaning::new(None, says, Sure::Rule, Why::Type))
}

/// Corrects a meaning that the published type contradicts.
fn settle_type(model: &Model, kind: Kind, meaning: &mut Meaning) {
    let Some(says) = meaning.says else { return };
    let better = match kind {
        Kind::Point => Some("coordenada"),
        Kind::Shape => Some("geometria"),
        Kind::Checkbox if says.role != Role::Flag => Some("marca"),
        Kind::Link if says.role != Role::Link => Some("enlace"),
        Kind::Date if says.role != Role::Time && says.id != "fecha_nacimiento" => Some("fecha"),
        Kind::Number if says.id == "nombre" => Some("codigo"),
        _ => None,
    };
    if let Some(better) = better.and_then(|id| model.says(id))
        && better.id != says.id
    {
        if meaning.detail.is_empty() {
            meaning.detail = says.id.replace('_', " ");
        }
        meaning.says = Some(better);
        meaning.convert = better.convert;
    }
}

fn detail(fixed: Option<&str>, rest: &[Word], skip: Option<&str>) -> String {
    let mut words: Vec<&str> = fixed.into_iter().collect();
    let extra = rest.iter().map(|word| word.text.as_str());
    words.extend(extra.filter(|word| skip.is_none_or(|skip| !skip.contains(word))));
    words.join(" ")
}

/// Units that names and descriptions declare. The first that appears wins.
const UNITS: &[(&str, &[&str])] = &[
    ("hectáreas", &["ha", "has", "hectarea", "hectareas"]),
    ("metros cuadrados", &["m2", "mt2", "mts2", "metros cuadrados"]),
    ("metros cúbicos", &["m3", "mt3", "metros cubicos"]),
    ("kilómetros", &["km", "kms", "kilometros"]),
    ("toneladas", &["ton", "toneladas", "tonelada", "t"]),
    ("kilogramos", &["kg", "kgs", "kilogramos", "kilos"]),
    ("gramos", &["gr", "gramos"]),
    ("centímetros", &["cm", "centimetros"]),
    ("milímetros", &["mm", "milimetros"]),
    ("metros", &["mts", "metros", "ml"]),
    ("miligramos por litro", &["mg/l"]),
    ("microgramos por metro cúbico", &["ug/m3", "μg/m3"]),
    ("toneladas por hectárea", &["t/ha", "ton/ha"]),
    ("litros por segundo", &["l/s", "lps"]),
    ("grados centígrados", &["°c", "c°"]),
    ("kilovatios hora", &["kwh"]),
    ("megavatios", &["mw"]),
    ("galones", &["gal", "galones"]),
    ("decibeles", &["db", "dba", "decibeles"]),
    ("millones de pesos", &["millones"]),
    ("miles de pesos", &["miles"]),
    ("dólares", &["usd", "dolares", "us$"]),
    ("pesos", &["$", "cop", "pesos"]),
    ("meses", &["meses"]),
    ("días", &["dias"]),
    ("años", &["anos"]),
    ("semanas", &["semanas"]),
    ("horas", &["horas"]),
];

fn unit(name: &str, about: &str, meaning: &Meaning) -> Option<&'static str> {
    let says = meaning.says?;
    if !matches!(says.role, Role::Measure) {
        return None;
    }
    if says.id == "porcentaje" {
        return Some("%");
    }
    let wanted = |unit: &str| match says.id {
        "valor" => matches!(unit, "pesos" | "millones de pesos" | "miles de pesos" | "dólares"),
        "area" => matches!(unit, "hectáreas" | "metros cuadrados" | "kilómetros"),
        "duracion" => matches!(unit, "meses" | "días" | "años" | "semanas" | "horas"),
        "cantidad" | "puntaje" | "tasa" => false,
        _ => !unit.contains("pesos") && !matches!(unit, "meses" | "días" | "años" | "semanas"),
    };
    let found = [name, about].into_iter().find_map(|text| {
        let text = format!(" {} ", traza_kit::text::fold(text));
        UNITS
            .iter()
            .filter(|(unit, _)| wanted(unit))
            .find(|(_, forms)| forms.iter().any(|form| contains_word(&text, form)))
            .map(|(unit, _)| *unit)
    });
    found.or((says.id == "valor").then_some("pesos"))
}

fn contains_word(text: &str, word: &str) -> bool {
    text.match_indices(word).any(|(at, _)| {
        let edge = |c: Option<char>| c.is_none_or(|c| !c.is_alphanumeric());
        edge(text[..at].chars().next_back()) && edge(text[at + word.len()..].chars().next())
    })
}

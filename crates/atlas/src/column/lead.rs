//! Which word of a name rules when the model knows one of its phrases.

use super::{Meaning, Sure, Why, join, shape::is_number, terms::from_terms};
use crate::{
    model::{Class, Model, Phrase, Role, Term, Thing, Trait},
    source::Kind,
    words::Word,
};

pub(super) fn by_words(model: &Model, words: &[Word], kind: Kind) -> Option<Meaning> {
    let Some((at, phrase)) = model.phrase(words, kind) else {
        return from_terms(model, words, kind);
    };
    let size = phrase.words.len();
    let covered = (0..=at).any(|start| {
        model
            .term(&words[start..])
            .is_some_and(|(long, _)| long > size && start + long >= at + size)
    });
    if covered && !phrase.whole() {
        return from_terms(model, words, kind);
    }
    let lead = words.iter().take_while(|word| QUALIFIERS.contains(&&*word.text)).count();
    if at > lead
        && !phrase.whole()
        && let Some(meaning) = led(model, words, lead, at, phrase, kind)
    {
        return Some(meaning);
    }
    let after = &words[at + phrase.words.len()..];
    let rest = words[..at].iter().chain(after).cloned().collect();
    let mut meaning = from_phrase(model, rest, phrase);
    // A name begins with what it is. When that word means nothing here, the rest only hints.
    if at > lead && model.term(&words[lead..]).is_none() {
        meaning.sure = Sure::Likely;
    }
    Some(meaning)
}

/// Words that may go before the one that rules.
pub(super) const QUALIFIERS: &[&str] = &[
    "seleccione",
    "elija",
    "escoja",
    "escriba",
    "ingrese",
    "digite",
    "diligencie",
    "cual",
    "ultimo",
    "nuevo",
    "otro",
    "primero",
    "segundo",
    "tercero",
    "antiguo",
    "actual",
    "posible",
    "presunto",
    "principal",
    "gran",
    "no",
    "sin",
    "0",
    "1",
    "2",
    "3",
    "4",
    "5",
];

/// Leading words that say more than the characteristic they stand for.
pub(super) const TELLING: &[&str] = &[
    "saldo", "costo", "precio", "avaluo", "subtotal", "celular", "fax", "tarifa", "video", "foto",
    "gravedad", "nivel", "rango", "escala", "color", "etapa", "fase", "apellido", "sigla",
];

/// In "nombre del ordenador de pago" the first word rules: it is a name and not a payment.
fn led(
    model: &Model,
    words: &[Word],
    lead: usize,
    at: usize,
    phrase: &Phrase,
    kind: Kind,
) -> Option<Meaning> {
    let term = model.term(&words[lead..]);
    // The forms of the transparency law name their own classes.
    let form = matches!(
        phrase.says.id,
        "confidencialidad"
            | "integridad"
            | "disponibilidad"
            | "retencion"
            | "disposicion"
            | "datos_personales"
            | "medio_conservacion"
            | "excepcion"
    );
    if form
        && let Some((_, Term::Says(says))) = term
        && matches!(says.role, Role::Class | Role::Flag | Role::Measure)
    {
        return None;
    }
    let plural = |size: usize| words[lead..lead + size].iter().any(|word| word.plural);
    let mut who = None;
    let (size, says) = match term {
        Some((size, Term::Says(says))) if rules(says, phrase.says) => {
            let time = plural(size) && kind == Kind::Number && is_span(says);
            (size, if time { model.says("duracion")? } else { says })
        }
        Some((size, Term::Thing(thing))) => {
            who = Some(thing);
            let measure = phrase.says.role == Role::Measure;
            let says = match (thing.class, kind) {
                // "Usuario pago" is who paid. "Estudiantes aprobados" are how many passed.
                (Class::Person, Kind::Text) if measure => "nombre",
                (Class::Person | Class::Group | Class::Thing | Class::Act, Kind::Number)
                    if plural(size) && phrase.says.id != "cantidad" =>
                {
                    "cantidad"
                }
                // "Localidad donde ocurre la desaparición" is a place and not how many.
                (Class::Place | Class::Office, Kind::Text) if measure && thing.id != "estacion" => {
                    "nombre"
                }
                (Class::Place, Kind::Text)
                    if is_division(thing)
                        && matches!(phrase.says.role, Role::Name | Role::Text) =>
                {
                    "nombre"
                }
                _ => return None,
            };
            (size, model.says(says)?)
        }
        None if words[lead].text == "numero" => {
            let counted = words.get(lead + 1).is_some_and(|word| word.plural);
            let says = model.says(if counted { "cantidad" } else { "codigo" })?;
            if !(rules(says, phrase.says) || counted && phrase.says.role == Role::Measure) {
                return None;
            }
            (1, says)
        }
        _ => return None,
    };
    let from = lead + size;
    // When both share words, only what follows the first says whose it is.
    let between = if from > at { &words[from..] } else { &words[from..at] };
    let inside = at + phrase.words.len() <= from;
    let thing = who
        .or_else(|| things(model, between).next())
        .or_else(|| phrase.thing.filter(|_| !inside))
        .or_else(|| things(model, &words[from..]).next());
    // "Área del hecho" as text is urban or rural, not a surface.
    if says.id == "area" && kind == Kind::Text {
        let mut meaning =
            Meaning::new(model.thing("zona"), model.says("tipo")?, Sure::Rule, Why::Words);
        meaning.detail = join(words[from..].iter());
        return Some(meaning);
    }
    let named = words.iter().all(|word| word.known || is_number(word));
    let mut meaning =
        Meaning::new(thing, says, if named { Sure::Rule } else { Sure::Likely }, Why::Words);
    let own = |word: &&Word| {
        thing.is_none_or(|thing| {
            thing.id != word.text
                && !model
                    .term(std::slice::from_ref(*word))
                    .is_some_and(|(_, term)| matches!(term, Term::Thing(t) if t.id == thing.id))
        })
    };
    let telling = words[lead..from].iter().filter(|word| TELLING.contains(&&*word.text));
    let rest = words[..lead].iter().chain(telling).chain(words[from..].iter().filter(own));
    meaning.detail = join(rest);
    Some(meaning)
}

/// Whether what the name begins with decides over what a phrase further on says.
fn rules(lead: &Trait, other: &Trait) -> bool {
    if lead.id == other.id {
        return false;
    }
    match lead.role {
        Role::Measure => {
            !matches!(lead.id, "cantidad" | "resultado") || other.role != Role::Measure
        }
        Role::Key | Role::Name => {
            !matches!(other.role, Role::Class | Role::Trait | Role::Time | Role::Flag)
        }
        Role::Text if lead.id == "descripcion" => {
            !matches!(other.role, Role::Class | Role::Trait | Role::Name | Role::Text)
        }
        Role::Shape | Role::Tech => false,
        _ => true,
    }
}

/// Units of time that, in plural, measure how long something takes.
pub(super) fn is_span(says: &Trait) -> bool {
    matches!(says.id, "dia" | "mes" | "anio" | "semana" | "hora" | "semestre" | "trimestre")
}

/// Places with a national code. What follows them qualifies the place.
pub(super) fn is_division(thing: &Thing) -> bool {
    matches!(thing.id, "pais" | "departamento" | "municipio")
}

/// The meaning of a phrase, with the rest of the name to tell it from similar columns.
pub(super) fn from_phrase(model: &Model, rest: Vec<Word>, phrase: &Phrase) -> Meaning {
    let mut thing = phrase.thing;
    // "Estado civil de la madre" is about the mother, not about any person.
    if thing.is_some_and(|thing| matches!(thing.id, "persona")) || thing.is_none() {
        // "Luminarias en zona urbana" counts lamps and "madres en zona urbana" counts mothers.
        let countable = |other: &&'static Thing| {
            other.class == Class::Person
                || phrase.says.id == "cantidad" && matches!(other.class, Class::Thing | Class::Act)
        };
        thing = things(model, &rest).find(countable).or(thing);
    }
    let named = phrase.open || rest.iter().all(|word| word.known || is_number(word));
    let sure = if named { Sure::Rule } else { Sure::Likely };
    let mut meaning = Meaning::new(thing, phrase.says, sure, Why::Phrase);
    meaning.fixed = phrase.whole()
        || phrase.convert.is_some()
        || thing.is_some_and(|thing| matches!(thing.id, "informacion" | "serie_documental"));
    meaning.convert = phrase.convert.unwrap_or(phrase.says.convert);
    meaning.unit = phrase.unit;
    meaning.privacy = phrase.privacy;
    let skip = thing.filter(|thing| Some(thing.id) != phrase.thing.map(|t| t.id));
    meaning.detail = detail(phrase.detail, &rest, skip.map(|thing| thing.id));
    meaning
}

pub(super) fn things<'a>(
    model: &'a Model,
    words: &'a [Word],
) -> impl Iterator<Item = &'static Thing> + 'a {
    (0..words.len()).filter_map(|at| match model.term(&words[at..]) {
        Some((_, Term::Thing(thing))) => Some(thing),
        _ => None,
    })
}

fn detail(fixed: Option<&str>, rest: &[Word], skip: Option<&str>) -> String {
    let mut words: Vec<&str> = fixed.into_iter().collect();
    let extra = rest.iter().map(|word| word.text.as_str());
    words.extend(extra.filter(|word| skip.is_none_or(|skip| !skip.contains(word))));
    words.join(" ")
}

//! Meanings built word by word, when no phrase of the model covers a name.

use super::{
    Meaning, Sure, Why, join,
    lead::{QUALIFIERS, TELLING, is_division, is_span},
    shape::is_number,
};
use crate::{
    model::{Class, Model, Role, Term, Thing, Trait},
    source::Kind,
    words::Word,
};

/// A piece of a name that means something on its own, as written.
enum Part {
    Thing(&'static Thing, String, bool),
    Says(&'static Trait, String, bool),
    Number,
    Other(String, bool),
}

impl Part {
    /// How it tells this column from a similar one.
    fn text(&self) -> Option<&str> {
        match self {
            Self::Thing(_, text, _) | Self::Says(_, text, _) | Self::Other(text, _) => Some(text),
            Self::Number => None,
        }
    }
}

pub(super) fn from_terms(model: &Model, words: &[Word], kind: Kind) -> Option<Meaning> {
    let parts = parts(model, words);
    let says: Vec<&'static Trait> = parts
        .iter()
        .filter_map(|part| if let Part::Says(says, ..) = part { Some(*says) } else { None })
        .collect();
    // "Depósitos nro clientes" counts the clients: what follows the number is what it numbers.
    let told = parts.windows(2).find_map(|pair| match pair {
        [Part::Number, Part::Thing(thing, _, true)] => Some(*thing),
        _ => None,
    });
    let numbered = told.is_some() || matches!(parts.first(), Some(Part::Number));
    let extra =
        parts.iter().filter(|part| matches!(part, Part::Thing(..) | Part::Other(..))).count() > 1;
    let first = told.map(|thing| (thing, true)).or_else(|| {
        parts.iter().find_map(|part| match part {
            Part::Thing(thing, _, plural) => Some((*thing, *plural)),
            _ => None,
        })
    });
    let head = head(&says).filter(|_| !identifies(&parts)).or_else(|| says.first().copied());
    // "Municipio origen" is a municipality, and "DANE depto" its code.
    let head = match (parts.first(), head) {
        (Some(Part::Thing(thing, ..)), Some(says))
            if is_division(thing)
                && kind == Kind::Text
                && says.role == Role::Class
                && !words
                    .iter()
                    .any(|word| matches!(&*word.text, "categoria" | "tipo" | "clase")) =>
        {
            model.says("nombre")
        }
        (_, head) => head,
    };
    // "Proponentes seleccionados" are not a yes or no. Only a name that begins by asking is.
    // So does "la asociación cuenta con bodega", but not "enfermedad que presenta".
    let asks = parts.iter().enumerate().any(|(at, part)| {
        matches!(part, Part::Says(says, text, _) if says.role == Role::Flag
            && (at == 0 || at + 1 < parts.len() && ASKING.contains(&text.as_str())))
    });
    let head = match head {
        Some(says) if says.role == Role::Flag && !asks && first.is_some() => {
            parts.iter().find_map(|part| match part {
                Part::Says(other, ..) if other.role != Role::Flag => Some(*other),
                _ => None,
            })
        }
        head => head,
    };
    let (thing, mut says, head_word) = match (head, first) {
        // "Discapacidad F sordoceguera" as a number counts people, it does not describe one.
        (Some(says), thing)
            if kind == Kind::Number
                && matches!(says.role, Role::Trait | Role::Flag)
                && extra
                && (levels(words) || !matches!(says.id, "estrato" | "edad")) =>
        {
            let counted = model.says("cantidad")?;
            return Some(count(thing.map(|(thing, _)| thing), counted, &parts));
        }
        (Some(says), thing) => (thing.map(|(thing, _)| thing), says, true),
        (None, Some((thing, plural))) if numbered => {
            let counted = plural || kind == Kind::Number && thing.class == Class::Group;
            (Some(thing), model.says(if counted { "cantidad" } else { "codigo" })?, true)
        }
        // "Destino del gasto" is not an amount. "Gasto de personal" is, even written as text.
        (None, Some((thing, _)))
            if thing.class == Class::Money
                && kind == Kind::Text
                && !matches!(parts.first(), Some(Part::Thing(..))) =>
        {
            (Some(thing), model.says("nombre")?, false)
        }
        (None, Some((thing, _)))
            if is_division(thing)
                && kind == Kind::Number
                && words.iter().any(|word| word.text == "dane") =>
        {
            (Some(thing), model.says("codigo")?, true)
        }
        (None, Some((thing, plural))) => {
            let many = plural || words.iter().any(|w| matches!(&*w.text, "hombre" | "mujer"));
            (Some(thing), alone(model, thing, many, extra, kind)?, false)
        }
        (None, None) if numbered => (None, model.says("codigo")?, true),
        (None, None) => return None,
    };
    // "Machos de 24 a 36 meses": how many animals, not how many months.
    let leads = matches!(parts.first(), Some(Part::Thing(thing, _, true)) if counts(thing));
    if kind == Kind::Number && leads && matches!(says.role, Role::Time | Role::Trait) {
        return Some(count(thing, model.says("cantidad")?, &parts));
    }
    // "Número de días", "Meses de plazo": how long and not which day.
    let spans = |part: &Part| matches!(part, Part::Says(says, _, true) if is_span(says));
    let opens = matches!(says.id, "cantidad" | "duracion") || is_span(says);
    if kind == Kind::Number && opens && parts.len() > 1 && parts.iter().any(spans) {
        says = model.says("duracion")?;
    }
    let unknown = parts.iter().filter(|part| matches!(part, Part::Other(_, false))).count();
    // A name begins with what it is. When that word means nothing here, the rest only hints.
    let led = !matches!(parts.first(), Some(Part::Other(text, _))
        if !QUALIFIERS.contains(&text.as_str()) && !text.bytes().all(|b| b.is_ascii_digit()));
    // "Ciudad residencia" names a place; "comuna 02" as a number could count or identify.
    let plain = head_word
        || !extra
        || kind != Kind::Number
        || matches!(thing, Some(thing) if counts(thing));
    let sure = if unknown == 0 && plain && led { Sure::Rule } else { Sure::Likely };
    let mut meaning = Meaning::new(thing, says, sure, Why::Words);
    let mut rest = Vec::new();
    let (mut used_thing, mut used_says) = (false, false);
    for part in &parts {
        match part {
            Part::Thing(other, ..) if !used_thing && thing.is_some_and(|t| t.id == other.id) => {
                used_thing = true;
            }
            Part::Says(other, text, _)
                if !used_says
                    && other.id == says.id
                    && !TELLING.contains(&text.split(' ').next().unwrap_or_default()) =>
            {
                used_says = true;
            }
            _ => rest.extend(part.text()),
        }
    }
    meaning.detail = rest.join(" ");
    Some(meaning)
}

/// Verbs that turn a whole sentence into a yes or no.
const ASKING: &[&str] = &[
    "tiene",
    "posee",
    "cumple",
    "recibe",
    "participa",
    "realizo",
    "utiliza",
    "puede",
    "desea",
    "conoce",
];

/// "Identificador de la orden" is always a key. "Código de tipo" may be a type.
fn identifies(parts: &[Part]) -> bool {
    matches!(parts.first(), Some(Part::Says(says, text, _))
        if says.id == "codigo" && matches!(text.as_str(), "identificador" | "consecutivo"))
}

/// "Estrato 2" and "Edad 5 a 9" name one of several groups. "Estrato" alone holds the value.
fn levels(words: &[Word]) -> bool {
    words.windows(2).any(|pair| {
        matches!(pair[0].text.as_str(), "estrato" | "edad")
            && pair[1].text.len() <= 2
            && is_number(&pair[1])
    }) || words.iter().any(|word| {
        matches!(
            word.text.as_str(),
            "hombre" | "mujer" | "total" | "numero" | "cantidad" | "menor" | "mayor"
        )
    })
}

/// Things that a number can only count.
fn counts(thing: &Thing) -> bool {
    matches!(thing.class, Class::Group | Class::Person | Class::Thing | Class::Act)
}

/// A count of the people or things that the name describes.
fn count(thing: Option<&'static Thing>, says: &'static Trait, parts: &[Part]) -> Meaning {
    let mut meaning = Meaning::new(thing, says, Sure::Likely, Why::Words);
    let mut seen = false;
    let rest = parts.iter().filter_map(|part| match part {
        Part::Thing(other, ..) if !seen && thing.is_some_and(|thing| thing.id == other.id) => {
            seen = true;
            None
        }
        _ => part.text(),
    });
    meaning.detail = rest.collect::<Vec<_>>().join(" ");
    meaning
}

fn parts(model: &Model, words: &[Word]) -> Vec<Part> {
    let mut parts = Vec::new();
    let mut at = 0;
    while at < words.len() {
        let word = &words[at];
        let term = model.term(&words[at..]);
        if word.text == "numero" && term.is_none_or(|(size, _)| size == 1) {
            parts.push(Part::Number);
            at += 1;
        } else if word.text == "ano" && qualifies(words, at) {
            // "Meta año 2026" and "15 a 19 años" qualify something else.
            if word.plural {
                parts.push(Part::Other("anos".to_owned(), true));
            }
            at += 1;
        } else if let Some((size, term)) = term {
            let used = &words[at..at + size];
            let (text, plural) = (join(used.iter()), used.iter().any(|word| word.plural));
            parts.push(match term {
                Term::Thing(thing) => Part::Thing(thing, text, plural),
                Term::Says(says) => Part::Says(says, text, plural),
            });
            at += size;
        } else {
            // A unit is read apart, with the published name.
            if !matches!(
                word.text.as_str(),
                "mm" | "cm" | "m" | "m2" | "m3" | "l" | "s" | "mg" | "kwh" | "gal"
            ) {
                parts.push(Part::Other(word.text.clone(), word.known || is_number(word)));
            }
            at += 1;
        }
    }
    parts
}

/// Whether the word "año" only names a period or an age, and the name has more to say.
fn qualifies(words: &[Word], at: usize) -> bool {
    let digits =
        |at: usize| words.get(at).is_some_and(|word| word.text.bytes().all(|b| b.is_ascii_digit()));
    words.len() > 2 && (digits(at + 1) || at > 0 && digits(at - 1))
}

/// The characteristic that decides, when a name has several.
fn head(says: &[&'static Trait]) -> Option<&'static Trait> {
    let first = *says.first()?;
    let later =
        |wanted: &dyn Fn(&Trait) -> bool| says[1..].iter().find(|other| wanted(other)).copied();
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

/// Things that carry a number of their own. "Contrato" as a number is which one, not how many.
const NUMBERED: &[&str] = &[
    "contrato",
    "convenio",
    "proceso_compra",
    "proyecto",
    "solicitud",
    "expediente",
    "titulo_minero",
    "matricula",
    "evento",
    "norma",
    "documento",
    "licencia",
    "certificado",
    "tramite",
    "programa",
    "programa_academico",
    "producto",
    "servicio",
    "hogar",
    "persona",
    "comparendo",
    "poliza",
    "credito",
    "actividad",
    "actividad_economica",
    "actuacion",
];

/// What a thing says when it is the whole name.
///
/// `many` when it is in plural and `extra` when the name goes on.
pub(super) fn alone(
    model: &Model,
    thing: &Thing,
    many: bool,
    extra: bool,
    kind: Kind,
) -> Option<&'static Trait> {
    let number = kind == Kind::Number;
    let plural = many || extra;
    model.says(match thing.class {
        _ if thing.id == "precio" => "valor",
        Class::Money if number => "valor",
        Class::Money if matches!(thing.id, "gasto" | "ingreso" | "salario" | "presupuesto") => {
            "valor"
        }
        Class::Money => "nombre",
        Class::Thing
            if number
                && matches!(
                    thing.id,
                    "aire" | "agua" | "energia" | "gas" | "mineral" | "suelo" | "telecomunicacion"
                ) =>
        {
            "resultado"
        }
        _ if number && !plural && NUMBERED.contains(&thing.id) => "codigo",
        Class::Group if number => "cantidad",
        Class::Group if matches!(thing.id, "hombre" | "mujer") => "marca",
        Class::Person if number => "cantidad",
        Class::Idea if number => "resultado",
        Class::Place | Class::Office | Class::Company if number && !plural => "codigo",
        // In a wide table a river or a hospital heads the column of whatever was measured.
        Class::Place if number && !many && thing.id != "predio" => "resultado",
        _ if number => "cantidad",
        _ => "nombre",
    })
}

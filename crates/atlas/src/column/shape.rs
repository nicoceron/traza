//! Meanings that come from the shape of a name, from its type or from its description alone.

use super::{Meaning, Sure, Why, join, lead::things, terms::alone};
use crate::{
    about::{self, Said},
    model::{Class, Model, Role},
    source::{Column, Kind},
    words::Word,
};

/// "Código de categoría principal", explained as a code of the United Nations classification.
pub(super) fn is_unspsc(column: &Column) -> bool {
    let name = traza_kit::text::words(&column.name);
    let has = |list: &[&str]| name.iter().any(|word| list.contains(&word.as_str()));
    let about = traza_kit::text::fold(&column.about);
    let united = about.contains("naciones unidas") && about.contains("bien");
    (about.contains("unspsc") || united || has(&["unspsc"]))
        && has(&["codigo", "cod", "categoria", "categorias", "clase", "segmento", "familia"])
        && !has(&["nombre", "descripcion", "desc", "nom", "tipo", "version"])
}

/// `Es Pyme`, `es_ruptura`: a yes or no about what follows.
pub(super) fn by_question(
    model: &Model,
    name: &str,
    words: &[Word],
    kind: Kind,
) -> Option<Meaning> {
    let asks = traza_kit::text::words(name).first().is_some_and(|word| word == "es");
    if !asks || words.is_empty() || !matches!(kind, Kind::Text | Kind::Checkbox | Kind::Number) {
        return None;
    }
    let known = words.iter().all(|word| word.known);
    let sure = if known { Sure::Rule } else { Sure::Likely };
    let mut meaning =
        Meaning::new(things(model, words).next(), model.says("marca")?, sure, Why::Words);
    meaning.detail = join(words.iter());
    Some(meaning)
}

/// `¿El activo se almacena digitalmente?`, `Es crítico (sí/no)`: the name asks a yes or no.
pub(super) fn asks(name: &str) -> bool {
    let name = traza_kit::text::fold(name);
    if ["si/no", "si / no", "s/n)", "(si o no", "si o no)"].iter().any(|mark| name.contains(mark)) {
        return true;
    }
    let Some((_, question)) = name.split_once('¿') else { return false };
    let first = question.split(|c: char| !c.is_alphanumeric()).find(|word| !word.is_empty());
    let open = [
        "cual", "cuales", "que", "como", "donde", "cuando", "cuanto", "cuantos", "cuanta",
        "cuantas", "quien", "quienes", "por", "en", "a", "de", "con", "numero", "tipo",
    ];
    first.is_some_and(|first| !open.contains(&first))
}

/// What a person does to a record: approve it, write it, sign it.
const DONE: &[&str] = &[
    "aprobado",
    "elaborado",
    "revisado",
    "creado",
    "registrado",
    "modificado",
    "autorizado",
    "firmado",
    "digitado",
    "diligenciado",
    "actualizado",
    "cargado",
    "verificado",
    "validado",
    "proyectado",
    "recibido",
    "entregado",
    "reportado",
    "solicitado",
    "asignado",
    "tramitado",
    "radicado",
    "supervisado",
    "publicado",
    "ingresado",
    "realizado",
    "constituido",
    "suscrito",
];

/// `Aprobado por`: the person who did it, unless the description speaks of an office.
pub(super) fn by_actor(model: &Model, name: &str, column: &Column) -> Option<Meaning> {
    let words = traza_kit::text::words(name);
    let [.., done, by] = words.as_slice() else { return None };
    if by != "por" || !DONE.contains(&done.as_str()) || column.kind != Kind::Text {
        return None;
    }
    let office = match about::read(model, &column.about) {
        Some(Said::Thing(thing) | Said::Says(_, Some(thing)))
            if matches!(thing.class, Class::Office | Class::Company) =>
        {
            Some(thing)
        }
        _ => None,
    };
    let sure = if office.is_some() { Sure::Likely } else { Sure::Rule };
    let thing = office.or_else(|| model.thing("responsable"));
    let mut meaning = Meaning::new(thing, model.says("nombre")?, sure, Why::Words);
    meaning.detail = done.clone();
    Some(meaning)
}

const MONTHS: &[&str] = &[
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
];

/// Names that are only a value: `2019`, `enero`, `15 a 19 años`. The table is wide and the
/// column holds the measure for that year, month or age.
pub(super) fn by_shape(model: &Model, words: &[Word], kind: Kind) -> Option<Meaning> {
    if words.is_empty() || !matches!(kind, Kind::Number | Kind::Text) {
        return None;
    }
    let year = |word: &Word| is_year(&word.text);
    let month = |word: &Word| MONTHS.contains(&word.text.as_str());
    let around = ["ano", "hasta", "corte", "parcial", "vigencia", "acumulado"];
    let period =
        words.iter().all(|word| year(word) || month(word) || around.contains(&word.text.as_str()))
            && words.iter().any(|word| year(word) || month(word));
    let digits = is_number;
    let ages = ["ano", "edad", "mayor", "menor", "hasta", "desde", "grupo", "rango", "dia", "mes"];
    let number = |word: &Word| word.text.parse::<u32>().ok().filter(|_| word.text.len() <= 3);
    let range = matches!(words, [a, b] if number(a).zip(number(b)).is_some_and(|(a, b)| a < b));
    let age = range
        || words.iter().any(digits)
            && words
                .iter()
                .any(|word| matches!(word.text.as_str(), "ano" | "edad" | "mayor" | "menor"))
            && words.iter().all(|word| digits(word) || ages.contains(&word.text.as_str()));
    let (says, detail) = if period {
        ("resultado", join(words.iter().filter(|word| year(word) || month(word))))
    } else if age && kind == Kind::Number {
        (
            "cantidad",
            format!(
                "edad {}",
                join(words.iter().filter(|word| !ages[..2].contains(&word.text.as_str())))
            ),
        )
    } else {
        return None;
    };
    let mut meaning = Meaning::new(None, model.says(says)?, Sure::Rule, Why::Words);
    meaning.detail = detail;
    Some(meaning)
}

/// `N4_Primaria`: how many pupils are in one level.
pub(super) fn by_level(model: &Model, name: &str, words: &[Word]) -> Option<Meaning> {
    let mut letters = name.trim().chars();
    let numbered = letters.next().is_some_and(|c| matches!(c, 'n' | 'N'))
        && letters.next().is_some_and(|c| c.is_ascii_digit());
    if !numbered || words.len() < 3 {
        return None;
    }
    let mut meaning = Meaning::new(None, model.says("cantidad")?, Sure::Likely, Why::Words);
    meaning.detail = join(words[1..].iter());
    Some(meaning)
}

/// Digits, or the Roman numerals that number versions and quarters.
pub(super) fn is_number(word: &Word) -> bool {
    word.text.bytes().all(|b| b.is_ascii_digit())
        || matches!(
            word.text.as_str(),
            "i" | "ii" | "iii" | "iv" | "v" | "vi" | "vii" | "viii" | "ix"
        )
}

pub fn is_year(word: &str) -> bool {
    word.len() == 4 && word.parse().is_ok_and(|year: i32| (1900..=2100).contains(&year))
}

/// What the sentence says when the name says nothing.
pub(super) fn by_description(model: &Model, column: &Column) -> Option<Meaning> {
    let number = column.kind == Kind::Number;
    let (says, thing) = match about::read(model, &column.about)? {
        Said::Flag => (model.says("marca")?, None),
        Said::Choice => (model.says("categoria")?, None),
        Said::Count(thing) => (model.says("cantidad")?, thing),
        Said::Says(says, thing) => (says, thing),
        // In a wide table a place or a group heads a column of amounts.
        Said::Thing(thing) => (alone(model, thing, false, true, column.kind)?, Some(thing)),
    };
    // A number cannot be a text nor a text an amount, so the sentence spoke of something else.
    if number && matches!(says.role, Role::Text | Role::Link | Role::Contact)
        || column.kind == Kind::Text
            && says.role == Role::Measure
            && !matches!(says.id, "valor" | "porcentaje" | "tasa" | "promedio" | "puntaje")
    {
        return None;
    }
    let mut meaning = Meaning::new(thing, says, Sure::Likely, Why::Description);
    meaning.detail = join(model.vocabulary.read(&column.name).iter());
    Some(meaning)
}

pub(super) fn by_type(model: &Model, kind: Kind) -> Option<Meaning> {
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
pub(super) fn settle_type(model: &Model, kind: Kind, meaning: &mut Meaning) {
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

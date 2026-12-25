//! Says what one column means: which thing it talks about, what it says about it and how sure
//! Traza is. The answer is always a rule that a person can read and correct in `model/`.

use crate::{
    about::{self, Said},
    model::{Class, Model, Phrase, Privacy, Role, Term, Thing, Trait},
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

    /// Kept as published, because nothing says what it is.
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
    fn turn(&mut self, says: &'static Trait) {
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

/// "Código de categoría principal", explained as a code of the United Nations classification.
fn is_unspsc(column: &Column) -> bool {
    let name = traza_kit::text::words(&column.name);
    let has = |list: &[&str]| name.iter().any(|word| list.contains(&word.as_str()));
    let about = traza_kit::text::fold(&column.about);
    let united = about.contains("naciones unidas") && about.contains("bien");
    (about.contains("unspsc") || united || has(&["unspsc"]))
        && has(&["codigo", "cod", "categoria", "categorias", "clase", "segmento", "familia"])
        && !has(&["nombre", "descripcion", "desc", "nom", "tipo", "version"])
}

/// `Es Pyme`, `es_ruptura`: a yes or no about what follows.
fn by_question(model: &Model, name: &str, words: &[Word], kind: Kind) -> Option<Meaning> {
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
fn asks(name: &str) -> bool {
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
fn by_actor(model: &Model, name: &str, column: &Column) -> Option<Meaning> {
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
fn by_shape(model: &Model, words: &[Word], kind: Kind) -> Option<Meaning> {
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
fn by_level(model: &Model, name: &str, words: &[Word]) -> Option<Meaning> {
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

fn join<'a>(words: impl Iterator<Item = &'a Word>) -> String {
    words.map(|word| word.text.as_str()).collect::<Vec<_>>().join(" ")
}

/// Digits, or the Roman numerals that number versions and quarters.
fn is_number(word: &Word) -> bool {
    word.text.bytes().all(|b| b.is_ascii_digit())
        || matches!(
            word.text.as_str(),
            "i" | "ii" | "iii" | "iv" | "v" | "vi" | "vii" | "viii" | "ix"
        )
}

pub fn is_year(word: &str) -> bool {
    word.len() == 4 && word.parse().is_ok_and(|year: i32| (1900..=2100).contains(&year))
}

fn by_words(model: &Model, words: &[Word], kind: Kind) -> Option<Meaning> {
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
const QUALIFIERS: &[&str] = &[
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
const TELLING: &[&str] = &[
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
fn is_span(says: &Trait) -> bool {
    matches!(says.id, "dia" | "mes" | "anio" | "semana" | "hora" | "semestre" | "trimestre")
}

/// Places with a national code. What follows them qualifies the place.
fn is_division(thing: &Thing) -> bool {
    matches!(thing.id, "pais" | "departamento" | "municipio")
}

/// Compares what the name suggests with what the publisher explains.
fn compare(model: &Model, column: &Column, meaning: &mut Meaning) {
    let (Some(said), Some(says)) = (about::read(model, &column.about), meaning.says) else {
        return;
    };
    let text = column.kind == Kind::Text;
    let number = column.kind == Kind::Number;
    let measure = says.role == Role::Measure;
    let keyed = || {
        traza_kit::text::words(&column.name).iter().any(|word| {
            matches!(
                word.as_str(),
                "codigo"
                    | "cod"
                    | "id"
                    | "nit"
                    | "numero"
                    | "no"
                    | "num"
                    | "nro"
                    | "dane"
                    | "dv"
                    | "consecutivo"
                    | "identificador"
                    | "identificacion"
                    | "orden"
            )
        })
    };
    let points = |thing: Option<&Thing>| thing.is_some_and(|thing| thing.class == Class::Person);
    if let Said::Says(other, thing) = said
        && !number
        && (other.id == "documento"
            || points(thing) && matches!(other.id, "nombre" | "telefono" | "correo"))
        && matches!(says.role, Role::Name | Role::Text | Role::Key | Role::Measure)
        && meaning.thing.is_none_or(|own| own.class == Class::Person || own.class == Class::Money)
    {
        meaning.privacy = Some(Privacy::Personal);
    }
    let named =
        model.vocabulary.read(&column.name).iter().any(|word| {
            matches!(word.text.as_str(), "nombre" | "descripcion" | "apellido" | "sigla")
        });
    let paid = || {
        let text = traza_kit::text::fold(&format!("{} {}", column.name, column.about));
        MONEY.iter().any(|word| text.contains(word))
    };
    let priced = || traza_kit::text::fold(&column.about).trim_start().starts_with("costo");
    let turned = match said {
        Said::Flag
            if text && !named && matches!(says.role, Role::Measure | Role::Name | Role::Text) =>
        {
            model.says("marca")
        }
        Said::Choice
            if text
                && !named
                && matches!(says.role, Role::Measure | Role::Name)
                && meaning.thing.is_none_or(|thing| thing.class != Class::Place)
                && !traza_kit::text::fold(&column.about).trim_start().starts_with("nombre") =>
        {
            model.says("categoria")
        }
        // Counts are often saved as text. The sentence says it is a total.
        Said::Count(_)
            if text
                && !named
                && (says.id == "nombre" && opens(&column.about, &["cantidad", "total"])
                    || says.id == "marca" && opens(&column.about, COUNTING)) =>
        {
            model.says("cantidad")
        }
        Said::Count(_)
            if number
                && (matches!(says.role, Role::Key | Role::Name | Role::Text)
                    || says.id == "resultado" && opens(&column.about, COUNTING))
                && !keyed() =>
        {
            let money = opens(&column.about, SPENDING);
            model.says(if money { "valor" } else { "cantidad" })
        }
        Said::Says(other, _) if other.id == "valor" && says.id != "valor" => {
            let loose = matches!(says.id, "cantidad" | "resultado")
                || matches!(says.id, "duracion" | "hora") && priced()
                || says.role == Role::Name && !named
                || says.role == Role::Key && number && !keyed();
            (loose && paid()).then_some(other)
        }
        Said::Says(other, _) if text && measure && is_word(other.role) => Some(other),
        // "Proceso de compra: identificador del proceso" is its code and not its name.
        Said::Says(other, _)
            if text
                && says.id == "nombre"
                && !named
                && other.role == Role::Key
                && opens(&column.about, CODING) =>
        {
            Some(other)
        }
        Said::Says(other, _)
            if number
                && other.role == Role::Measure
                && matches!(says.role, Role::Key | Role::Name | Role::Text)
                && !keyed() =>
        {
            Some(other)
        }
        _ => None,
    };
    if let Some(turned) = turned {
        if turned.role == Role::Flag || turned.role == Role::Class {
            let name = model.vocabulary.read(&column.name);
            meaning.detail = join(name.iter());
        }
        meaning.turn(turned);
        meaning.sure = Sure::Rule;
        return;
    }
    match said {
        Said::Says(other, thing) => {
            let same = other.id == says.id || alike(other.role, says.role);
            if !same {
                meaning.sure = meaning.sure.min(Sure::Likely);
            } else if meaning.sure == Sure::Likely && same_thing(thing, meaning.thing) {
                meaning.sure = Sure::Rule;
            }
        }
        Said::Count(thing) => match (says.id == "cantidad", same_thing(thing, meaning.thing)) {
            (true, true) if meaning.sure == Sure::Likely => meaning.sure = Sure::Rule,
            (false, _) if !measure && number => meaning.sure = meaning.sure.min(Sure::Likely),
            _ => {}
        },
        _ => {}
    }
}

/// Whether one of the first words of a sentence is in the list.
fn opens(about: &str, list: &[&str]) -> bool {
    traza_kit::text::words(about).iter().take(5).any(|word| list.contains(&word.as_str()))
}

/// How a sentence says that a column is a code. "Identificación" says less.
const CODING: &[&str] =
    &["codigo", "numero", "no", "nro", "id", "identificador", "consecutivo", "nit"];

const COUNTING: &[&str] = &["cantidad", "numero", "casos", "total", "conteo", "suma"];

/// "Total de recursos ejecutados" is money and not how many.
const SPENDING: &[&str] =
    &["recursos", "gastos", "ingresos", "inversion", "costos", "pagos", "pesos", "ventas"];

/// Words that only an amount of money needs. "Valor medido" is not money.
const MONEY: &[&str] = &[
    "peso",
    "$",
    " cop",
    "monto",
    "costo",
    "precio",
    "presupuest",
    "pago",
    "pagad",
    "recaud",
    "ingreso",
    "dinero",
    "millon",
    "gasto",
    "recurso",
    "financ",
    "invers",
    "deuda",
    "credito",
    "saldo",
    "factur",
    "econom",
    "salari",
    "fiscal",
    "tarifa",
    "subsidi",
    "compra",
    "contrato",
    "venta",
    "multa",
    "impuesto",
    "avaluo",
    "cuantia",
];

fn same_thing(a: Option<&Thing>, b: Option<&Thing>) -> bool {
    a.is_some_and(|a| b.is_some_and(|b| a.id == b.id))
}

fn is_word(role: Role) -> bool {
    matches!(
        role,
        Role::Key
            | Role::Name
            | Role::Class
            | Role::Time
            | Role::Text
            | Role::Contact
            | Role::Place
            | Role::Link
    )
}

/// Roles that people use one for the other: "Nombre de la categoría", "Descripción del estado".
fn alike(a: Role, b: Role) -> bool {
    let word = |role| matches!(role, Role::Name | Role::Text | Role::Class | Role::Flag);
    a == b
        || word(a) && word(b)
        || matches!((a, b), (Role::Key, Role::Name | Role::Class) | (Role::Class, Role::Trait))
        || matches!((a, b), (Role::Name | Role::Class, Role::Key) | (Role::Trait, Role::Class))
        || matches!((a, b), (Role::Name | Role::Text, Role::Trait))
}

/// The meaning of a phrase, with the rest of the name to tell it from similar columns.
fn from_phrase(model: &Model, rest: Vec<Word>, phrase: &Phrase) -> Meaning {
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

fn things<'a>(model: &'a Model, words: &'a [Word]) -> impl Iterator<Item = &'static Thing> + 'a {
    (0..words.len()).filter_map(|at| match model.term(&words[at..]) {
        Some((_, Term::Thing(thing))) => Some(thing),
        _ => None,
    })
}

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

fn from_terms(model: &Model, words: &[Word], kind: Kind) -> Option<Meaning> {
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
fn alone(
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

/// What the sentence says when the name says nothing.
fn by_description(model: &Model, column: &Column) -> Option<Meaning> {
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

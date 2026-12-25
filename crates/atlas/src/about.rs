//! Reads the sentence with which a publisher explains a column. Names are short and mislead.
//! The sentence tells which kind of value to expect: "Define si…", "Número de…", "Nombre del…".

use traza_kit::text::fold;

use crate::{
    model::{Class, Model, Role, Term, Thing, Trait},
    words::Word,
};

/// What a sentence says a column holds.
#[derive(Debug, Clone, Copy)]
pub enum Said {
    /// It answers yes or no.
    Flag,
    /// One of a few values that the sentence lists or opposes.
    Choice,
    /// How many there are of something.
    Count(Option<&'static Thing>),
    /// One characteristic of something.
    Says(&'static Trait, Option<&'static Thing>),
    /// The thing itself, without saying what about it.
    Thing(&'static Thing),
}

/// Ways to begin that say nothing yet: "Este campo hace referencia a la…".
const OPENERS: &[&str] = &[
    "corresponde",
    "corresponden",
    "este",
    "esta",
    "campo",
    "columna",
    "dato",
    "elemento",
    "pertenece",
    "pertenecen",
    "hace",
    "hacen",
    "referencia",
    "se",
    "refiere",
    "refieren",
    "es",
    "son",
    "indica",
    "indicar",
    "indique",
    "senala",
    "senalar",
    "define",
    "definir",
    "establece",
    "determina",
    "identifica",
    "identifique",
    "identificar",
    "informa",
    "muestra",
    "describe",
    "describa",
    "contiene",
    "especifica",
    "especifique",
    "registra",
    "relaciona",
    "relacione",
    "presenta",
    "menciona",
    "mencione",
    "detalla",
    "refleja",
    "representa",
    "permite",
    "conocer",
    "saber",
    "determinar",
    "establecer",
    "brevemente",
    "a",
    "al",
    "el",
    "la",
    "los",
    "las",
    "un",
    "una",
    "de",
    "del",
    "que",
    "cual",
    "con",
    "en",
    "lo",
    "su",
    "aqui",
];

/// What people number to name it, not to count it: "número de contrato".
const NAMED: &[&str] = &[
    "identificacion",
    "documento",
    "cedula",
    "contrato",
    "radicado",
    "radicacion",
    "matricula",
    "facturacion",
    "factura",
    "telefono",
    "celular",
    "contacto",
    "resolucion",
    "proceso",
    "acta",
    "predial",
    "nit",
    "registro",
    "placa",
    "serie",
    "serial",
    "orden",
    "consecutivo",
    "unico",
    "interno",
    "cuenta",
    "expediente",
    "caso",
    "comparendo",
    "licencia",
    "catastral",
    "convenio",
    "certificado",
    "poliza",
    "inscripcion",
    "ficha",
    "folio",
    "ley",
    "decreto",
    "acto",
    "norma",
    "articulo",
    "referencia",
    "solicitud",
    "secuencial",
    "secuencia",
    "item",
    "fila",
    "id",
    "version",
    "asignado",
    "cdp",
    "rnt",
    "chasis",
    "motor",
    "guia",
    "lote",
    "sorteo",
    "titulo",
    "predio",
    "manzana",
    "identificador",
    "correspondiente",
];

pub fn read(model: &Model, about: &str) -> Option<Said> {
    let whole = fold(about);
    let sentence = fold(about.split(['.', ';', '\n', '(']).find(|part| part.trim().len() > 2)?);
    if doubts(&sentence) || YES_NO.iter().any(|mark| whole.contains(mark)) {
        return Some(if opposes(&sentence) { Said::Choice } else { Said::Flag });
    }
    if lists(model, &sentence) {
        return Some(Said::Choice);
    }
    let rest: Vec<&str> = sentence
        .split(|c: char| !c.is_alphanumeric() && c != '%' && c != '/')
        .filter(|word| !word.is_empty())
        .skip_while(|word| OPENERS.contains(word))
        // The model keeps "nombres" for columns that only say that: they are people's.
        .map(|word| if word == "nombres" { "nombre" } else { word })
        .take(14)
        .collect();
    let words = model.vocabulary.read(&rest.join(" "));
    let first = words.first()?;
    // "Nombre del proyecto" names a project. "Nombre con el que…" does not say what it names.
    let owned = |used: usize| {
        let next = rest.iter().skip(used).find(|word| !PART_OF_NAME.contains(word));
        next.is_none_or(|next| {
            matches!(*next, "de" | "del" | "y" | "o" | "la" | "el") || rest.len() <= used + 2
        })
    };
    let next = |words: &[Word], far: usize| {
        (0..words.len().min(far)).find_map(|at| match model.term(&words[at..]) {
            Some((_, Term::Thing(thing))) => Some(thing),
            _ => None,
        })
    };
    let term = model.term(&words);
    match (first.text.as_str(), term) {
        ("numero", term) => {
            let after = words.iter().skip(1).find(|word| word.text != "total");
            let named = after.is_none_or(|word| !word.plural && NAMED.contains(&&*word.text));
            match term {
                Some((size, Term::Says(says))) if size > 1 => Some(identity(model, says, &words)),
                _ if named => Some(Said::Says(model.says("codigo")?, next(&words[1..], 3))),
                _ => Some(Said::Count(next(&words[1..], 4))),
            }
        }
        (_, Some((size, Term::Says(says)))) if says.id == "cantidad" => {
            match model.term(&words[size..]) {
                Some((more, Term::Says(other))) if other.id == "valor" => {
                    Some(Said::Says(other, next(&words[size + more..], 4)))
                }
                Some((_, Term::Thing(thing)))
                    if thing.class == Class::Money
                        && (first.text != "cantidad" || thing.id != "ingreso") =>
                {
                    Some(Said::Says(model.says("valor")?, Some(thing)))
                }
                _ => Some(Said::Count(next(&words[size..], 4))),
            }
        }
        (_, Some((_, Term::Says(says)))) if says.id == "documento" => {
            Some(identity(model, says, &words))
        }
        // "Área urbana del municipio" is a zone and not a surface.
        (_, Some((size, Term::Says(says))))
            if says.id == "area"
                && words.get(size).is_some_and(|word| {
                    matches!(&*word.text, "urbano" | "rural" | "geografico" | "metropolitano")
                }) =>
        {
            Some(Said::Thing(model.thing("zona")?))
        }
        // "Relación de…" lists things. It is not a ratio.
        (_, Some((_, Term::Says(says)))) if UNCLEAR.contains(&&*first.text) => {
            let _ = says;
            None
        }
        (_, Some((size, Term::Says(says)))) => {
            Some(Said::Says(says, owned(1).then(|| next(&words[size..], 3)).flatten()))
        }
        (_, Some((_, Term::Thing(thing)))) if thing.class == Class::Money && spends(&words) => {
            Some(Said::Says(model.says("valor")?, Some(thing)))
        }
        // "Recursos asignados por…" are an amount.
        _ if first.text == "recurso" && first.plural => {
            Some(Said::Says(model.says("valor")?, model.thing("presupuesto")))
        }
        // "Mujeres que…", "Viviendas ubicadas en…": how many of them there are.
        (_, Some((_, Term::Thing(thing)))) if first.plural => Some(Said::Count(Some(thing))),
        (_, Some((_, Term::Thing(thing)))) => Some(Said::Thing(thing)),
        (_, None) if first.plural => Some(Said::Count(next(&words[1..], 4))),
        _ => None,
    }
}

/// What follows "nombre" or "primer" before saying whose name it is.
const PART_OF_NAME: &[&str] =
    &["completo", "completos", "unico", "nombre", "apellido", "apellidos"];

/// Written anywhere, they say that the answer is yes or no.
const YES_NO: &[&str] = &[
    "si/no",
    "si / no",
    "si o no",
    "(si, no",
    "s/n)",
    "(si y no",
    "(sn)",
    "1=si",
    "1 = si",
    "1: si",
    "1:si",
    "1. si",
    "1.si",
    "1- si",
    "1-si",
    "1 - si",
    "si son o no",
    "si es o no",
];

/// Words with one meaning in a name and another at the start of a sentence.
const UNCLEAR: &[&str] = &["relacion", "medida", "condicion", "mecanismo", "forma", "medio"];

/// "Costo total de…" and "Presupuesto aprobado para…" are amounts.
fn spends(words: &[Word]) -> bool {
    matches!(&*words[0].text, "costo" | "inversion" | "presupuesto" | "ingreso" | "pago" | "gasto")
}

/// "Número de documento" identifies a person only when the sentence says so.
fn identity(model: &Model, says: &'static Trait, words: &[Word]) -> Said {
    let person = (0..words.len().min(8)).find_map(|at| match model.term(&words[at..]) {
        Some((_, Term::Thing(thing))) if thing.class == Class::Person => Some(thing),
        _ => None,
    });
    let personal = words
        .iter()
        .any(|word| matches!(&*word.text, "identidad" | "cedula" | "ciudadania" | "nuip"));
    let whose = person.filter(|_| says.id == "documento" || says.role == Role::Contact);
    match model.says("codigo") {
        Some(code) if says.id == "documento" && person.is_none() && !personal => {
            Said::Says(code, None)
        }
        _ => Said::Says(says, whose),
    }
}

/// "Define si", "Si/No", "Marque con X": two possible answers.
fn doubts(sentence: &str) -> bool {
    let words: Vec<&str> =
        sentence.split(|c: char| !c.is_alphanumeric()).filter(|word| !word.is_empty()).collect();
    let opened = words.iter().take_while(|word| OPENERS.contains(word)).count();
    let next = words.get(opened).copied().unwrap_or_default();
    let after = words.get(opened + 1).copied().unwrap_or_default();
    match next {
        "variable" => words.iter().take(5).any(|word| word.starts_with("dicotomic")),
        "si" => after != "aplica" || words.len() < 5,
        "sino" | "marque" | "marcar" | "presencia" | "existencia" | "ausencia" => true,
        "s" => after == "n",
        "no" => after == "si",
        _ => false,
    }
}

/// "… es centralizada o descentralizada": the answer is one of the two words.
fn opposes(sentence: &str) -> bool {
    let Some((before, after)) = sentence.rsplit_once(" o ") else { return false };
    let after = after.split_whitespace().count();
    let is = [" es ", " son ", " fue ", " esta ", " pertenece ", " corresponde "]
        .iter()
        .any(|verb| before.contains(verb));
    is && (1..=3).contains(&after) && !sentence.ends_with(" o no") && !sentence.ends_with("si o no")
}

/// "Masculino / Femenino", "Diurna, nocturna y mixta": only the values.
fn lists(model: &Model, sentence: &str) -> bool {
    let sentence = sentence.replace(" o ", ",").replace(" y ", ",").replace(" - ", ",");
    let parts: Vec<&str> =
        sentence.split([',', '/', '|']).map(str::trim).filter(|part| !part.is_empty()).collect();
    let short = |part: &&str| part.split_whitespace().count() <= 2 && part.len() > 1;
    let term = |part: &&str| model.term(&model.vocabulary.read(part)).is_some();
    let distinct = parts.iter().enumerate().all(|(at, part)| !parts[..at].contains(part));
    parts.len() >= 2
        && parts.iter().all(short)
        && distinct
        && parts.iter().filter(|part| term(part)).count() * 2 <= parts.len()
}

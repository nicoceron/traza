//! What the publisher explains of a column, against what its name suggests.

use super::{Meaning, Sure, join};
use crate::{
    about::{self, Said},
    model::{Class, Model, Privacy, Role, Thing, Trait},
    source::{Column, Kind},
};

/// Compares what the name suggests with what the publisher explains.
pub(super) fn compare(model: &Model, column: &Column, meaning: &mut Meaning) {
    let (Some(said), Some(says)) = (about::read(model, &column.about), meaning.says) else {
        return;
    };
    guard(said, says, column.kind, meaning);
    if let Some(better) = better(model, column, said, says, meaning.thing) {
        if better.role == Role::Flag || better.role == Role::Class {
            let name = model.vocabulary.read(&column.name);
            meaning.detail = join(name.iter());
        }
        meaning.turn(better);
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
            (false, _) if says.role != Role::Measure && column.kind == Kind::Number => {
                meaning.sure = meaning.sure.min(Sure::Likely);
            }
            _ => {}
        },
        _ => {}
    }
}

/// Marks as personal what the sentence says that is of a person.
fn guard(said: Said, says: &Trait, kind: Kind, meaning: &mut Meaning) {
    let Said::Says(other, thing) = said else { return };
    let person = |thing: Option<&Thing>| thing.is_some_and(|thing| thing.class == Class::Person);
    let points = other.id == "documento"
        || person(thing) && matches!(other.id, "nombre" | "telefono" | "correo" | "direccion");
    let fits = says.id == other.id
        || matches!(says.role, Role::Name | Role::Text | Role::Key | Role::Measure);
    let own = meaning.thing.is_none_or(|own| matches!(own.class, Class::Person | Class::Money));
    if points && fits && own && (kind != Kind::Number || other.id == "telefono") {
        meaning.privacy = Some(Privacy::Personal);
        if person(thing) && says.id == other.id {
            meaning.thing = meaning.thing.or(thing);
        }
    }
}

/// What the column says according to its sentence, when it corrects the name.
fn better(
    model: &Model,
    column: &Column,
    said: Said,
    says: &'static Trait,
    thing: Option<&'static Thing>,
) -> Option<&'static Trait> {
    let text = column.kind == Kind::Text;
    let number = column.kind == Kind::Number;
    let measure = says.role == Role::Measure;
    let about = traza_kit::text::fold(&column.about);
    let named =
        model.vocabulary.read(&column.name).iter().any(|word| {
            matches!(word.text.as_str(), "nombre" | "descripcion" | "apellido" | "sigla")
        });
    match said {
        Said::Flag
            if text && !named && matches!(says.role, Role::Measure | Role::Name | Role::Text) =>
        {
            model.says("marca")
        }
        Said::Choice
            if text
                && !named
                && matches!(says.role, Role::Measure | Role::Name)
                && thing.is_none_or(|thing| thing.class != Class::Place)
                && !about.trim_start().starts_with("nombre") =>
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
                && !keyed(&column.name) =>
        {
            let money = opens(&column.about, SPENDING);
            model.says(if money { "valor" } else { "cantidad" })
        }
        Said::Says(other, _) if other.id == "valor" && says.id != "valor" => {
            let priced = about.trim_start().starts_with("costo");
            let loose = matches!(says.id, "cantidad" | "resultado")
                || matches!(says.id, "duracion" | "hora") && priced
                || says.role == Role::Name && !named
                || says.role == Role::Key && number && !keyed(&column.name);
            let text = traza_kit::text::fold(&format!("{} {}", column.name, column.about));
            let paid = MONEY.iter().any(|word| text.contains(word));
            (loose && paid).then_some(other)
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
                && !keyed(&column.name) =>
        {
            Some(other)
        }
        _ => None,
    }
}

/// Whether the name says that the column is a code or a running number.
fn keyed(name: &str) -> bool {
    const KEYS: &[&str] = &[
        "codigo",
        "cod",
        "id",
        "nit",
        "numero",
        "no",
        "num",
        "nro",
        "dane",
        "dv",
        "consecutivo",
        "identificador",
        "identificacion",
        "orden",
    ];
    traza_kit::text::words(name).iter().any(|word| KEYS.contains(&word.as_str()))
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

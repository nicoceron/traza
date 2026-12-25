//! Whose the name, the telephone or the age of a column is when its name does not say it.

use super::privacy::{OF_ONE, OF_SOMEONE};
use crate::{
    about::{self, Said},
    column::{Meaning, Sure},
    model::{Class, Model, Privacy, Term, Thing, Trait},
    source::{Column, Kind, Table},
};

/// Names that, where each row is someone, hold the number that identifies them.
const CARDS: &[&str] = &[
    "documento",
    "identificador",
    "identificacion",
    "numero documento",
    "num documento",
    "nro documento",
    "no documento",
    "doc",
    "cc",
    "documento identidad",
    "documento de identidad",
    "numero de documento",
    "numero identificacion",
    "numero de identificacion",
];

/// In a table of people "Documento" is the number of somebody's card.
pub(super) fn cards(
    model: &Model,
    subject: Option<&'static Thing>,
    cols: &[Column],
    meanings: &mut [Meaning],
) {
    let person =
        |thing: Option<&'static Thing>| thing.is_some_and(|thing| thing.class == Class::Person);
    for (meaning, col) in meanings.iter_mut().zip(cols) {
        let Some(says) = meaning.says else { continue };
        let name = traza_kit::text::words(&col.name).join(" ");
        let about = traza_kit::text::words(&col.about);
        let other = about.iter().any(|word| {
            matches!(word.as_str(), "tipo" | "archivo" | "clase" | "fila" | "contrato" | "norma")
        });
        let own = person(meaning.thing) || meaning.thing.is_none() && person(subject);
        let card = CARDS.contains(&name.as_str())
            && (own || meaning.thing.is_none_or(|thing| thing.id == "documento"));
        if card
            && !other
            && matches!(says.id, "codigo" | "nombre" | "documento")
            && let Some(number) = model.says("documento")
        {
            meaning.says = Some(number);
            meaning.convert = number.convert;
            meaning.thing = model.thing("persona").filter(|_| !own).or(meaning.thing);
            meaning.sure = Sure::Rule;
        }
    }
}

/// Words that open a title before it says who is in the list.
const LISTING: &[&str] = &[
    "listado",
    "lista",
    "directorio",
    "base",
    "dato",
    "registro",
    "relacion",
    "censo",
    "consolidado",
    "informacion",
    "general",
    "asistencia",
];

/// The people a table lists, when its title begins with them: "Listado de ediles", "Directorio de
/// artistas".
fn listed(model: &Model, title: &str) -> Option<&'static Thing> {
    let words = model.vocabulary.read(title);
    let at = words.iter().position(|word| {
        !LISTING.contains(&word.text.as_str()) && !word.text.bytes().all(|b| b.is_ascii_digit())
    })?;
    match model.term(&words[at..])? {
        (_, Term::Thing(thing)) if words[at].plural && thing.class == Class::Person => Some(thing),
        _ => None,
    }
}

/// Whether the title lists people and a column gives their names: "Presidentes de juntas". With a
/// NIT, each row is the company or the office they represent.
pub(super) fn lists_them(model: &Model, title: &str, meanings: &[Meaning]) -> bool {
    let says = |meaning: &Meaning, id: &str| meaning.says.is_some_and(|says| says.id == id);
    listed(model, title).is_some_and(|them| {
        !meanings.iter().any(|meaning| says(meaning, "nit"))
            && meanings.iter().any(|meaning| {
                says(meaning, "nombre")
                    && meaning.thing.is_some_and(|one| one.id == them.id || one.id == "persona")
            })
    })
}

/// A surname is always somebody's, whatever the table is about. In a register of merchants the
/// other rows are companies.
pub(super) fn surnames(
    model: &Model,
    subject: Option<&'static Thing>,
    cols: &[Column],
    meanings: &mut [Meaning],
) {
    for (meaning, col) in meanings.iter_mut().zip(cols) {
        let surname = model.vocabulary.read(&col.name).iter().any(|word| word.text == "apellido");
        let class = meaning.thing.or(subject).map(|thing| thing.class);
        if col.kind != Kind::Text || !surname || class == Some(Class::Person) {
            continue;
        }
        let merchant = class == Some(Class::Company);
        if !merchant {
            meaning.thing = model.thing("persona");
        }
        if let Some(name) = model.says("nombre") {
            meaning.says = Some(name);
            meaning.convert = name.convert;
        }
        meaning.privacy = Some(if merchant { Privacy::Mixed } else { Privacy::Personal });
    }
}

/// Whether the publisher explains that a name or a telephone is not of a person.
fn of_office(model: &Model, about: &str) -> bool {
    let words = traza_kit::text::words(about);
    let has = |list: &[&str]| words.iter().any(|word| list.contains(&word.as_str()));
    let other = match about::read(model, about) {
        Some(Said::Says(_, Some(thing))) => thing.class != Class::Person,
        _ => false,
    };
    other
        || has(&["entidad", "organizacion", "asociacion", "asojuntas", "junta", "jac", "edificio"])
            && !has(&["presidente", "representante", "persona", "propietario", "administrador"])
}

/// Whose a name, a telephone or an address is when its column does not say it: of the people that
/// the title lists, or of the president or the owner named beside it. A board of neighbours has
/// no office, and a pet has no address.
pub(super) fn of_whoever(
    model: &Model,
    subject: Option<&'static Thing>,
    table: &Table,
    meanings: &mut [Meaning],
) {
    if subject.is_some_and(|thing| thing.class == Class::Person) {
        return;
    }
    let listed = listed(model, &table.name);
    let named = meanings.iter().find_map(|meaning| {
        let one = meaning.thing.filter(|thing| thing.class == Class::Person)?;
        (meaning.says?.id == "nombre").then_some(one)
    });
    let home = subject.is_some_and(|t| matches!(t.id, "animal" | "vehiculo" | "impuesto"));
    let reached = home || subject.is_some_and(|t| matches!(t.id, "organizacion" | "predio"));
    for (meaning, col) in meanings.iter_mut().zip(&table.cols) {
        let whose = match meaning.says.map_or("", |says| says.id) {
            "nombre" if col.kind == Kind::Text => listed,
            "telefono" | "correo" => listed.or(named.filter(|_| reached)),
            "direccion" => listed.or(named.filter(|_| home)),
            _ => None,
        };
        let loose = meaning.thing.is_none_or(|thing| thing.id == "persona");
        if whose.is_some() && loose && !of_office(model, &col.about) {
            meaning.thing = whose;
        }
    }
}

/// The person a table speaks of without saying so: the patient in one of diseases, the victim in
/// one of crimes. Nobody else when the table is about people.
pub(super) fn whose(
    model: &Model,
    subject: Option<&'static Thing>,
    name: &str,
) -> Option<&'static Thing> {
    match subject.map_or((Class::Idea, ""), |thing| (thing.class, thing.id)) {
        (Class::Person, _) => None,
        (_, "enfermedad" | "procedimiento" | "vacunacion" | "medicamento") => {
            model.thing("paciente")
        }
        (_, "delito") => model.thing(if holds(name) { "agresor" } else { "victima" }),
        _ => model.thing("persona"),
    }
}

/// Whether a table of crimes lists who was caught or accused, and not who suffered them.
fn holds(name: &str) -> bool {
    traza_kit::text::words(name).iter().any(|word| {
        ["captura", "aprehen", "deteni", "procesad", "imputad", "sindicad", "condenad", "agresor"]
            .iter()
            .any(|start| word.starts_with(start))
    })
}

/// Whether an animal, and not a person, has this sex or this age.
fn of_beast(subject: Option<&'static Thing>, says: &Trait) -> bool {
    subject.is_some_and(|thing| matches!(thing.id, "animal" | "especie"))
        && matches!(says.id, "sexo" | "edad" | "grupo_edad" | "fecha_nacimiento")
}

/// Whose age, sex or origin a column gives when its name does not say.
pub(super) fn of_someone(
    subject: Option<&'static Thing>,
    who: Option<&'static Thing>,
    meanings: &mut [Meaning],
) {
    let class = subject.map_or(Class::Idea, |thing| thing.class);
    if class == Class::Group || subject.is_some_and(|thing| thing.id == "institucion_educativa") {
        return;
    }
    // A house and a company have an age, and a product comes from a country.
    let old = !matches!(class, Class::Act | Class::Idea | Class::Money);
    for meaning in meanings {
        let anyone = meaning.thing.is_some_and(|thing| thing.id == "persona");
        let Some(says) = meaning
            .says
            .filter(|says| OF_ONE.contains(&says.id) || anyone && OF_SOMEONE.contains(&says.id))
        else {
            continue;
        };
        if of_beast(subject, says) {
            meaning.thing = meaning.thing.filter(|_| !anyone);
        } else if anyone
            || meaning.thing.is_none() && !(old && matches!(says.id, "edad" | "nacionalidad"))
        {
            meaning.thing = who;
        }
    }
}

/// In a table of people, what describes a person is of the one in the row, and so are the people
/// they belong to and the population they are part of.
pub(super) fn of_each(
    model: &Model,
    subject: Option<&'static Thing>,
    who: Option<&'static Thing>,
    meanings: &mut [Meaning],
) {
    for meaning in meanings {
        let Some(says) = meaning.says else { continue };
        let theirs = OF_ONE.contains(&says.id) || OF_SOMEONE.contains(&says.id);
        let belongs = match meaning.thing.map_or("", |thing| thing.id) {
            "" | "pueblo" | "poblacion" if theirs && !of_beast(subject, says) => says.id,
            "" if meaning.detail == "consecutivo" => says.id,
            "pueblo" if says.id != "codigo" => "etnia",
            "poblacion"
                if matches!(says.id, "nombre" | "tipo" | "categoria" | "estado" | "marca") =>
            {
                "poblacion_especial"
            }
            _ => continue,
        };
        if let Some(says) = model.says(belongs).filter(|_| belongs != says.id) {
            meaning.says = Some(says);
            meaning.convert = says.convert;
        }
        meaning.thing = who;
    }
}

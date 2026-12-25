//! Whether a table is about people, and how much care each of its columns asks for.

use super::extent::period;
use crate::{
    column::Meaning,
    model::{Class, Privacy, Record, Role, Thing, Trait},
    source::{Column, Kind},
};

/// What identifies a person when the column speaks about one.
pub(super) const POINTS_TO: &[&str] = &[
    "documento",
    "nit",
    "nombre",
    "telefono",
    "correo",
    "direccion",
    "fecha_nacimiento",
    "imagen",
    "contacto",
    "placa",
];

pub(super) fn privacy(
    meaning: &Meaning,
    column: &Column,
    subject: Option<&'static Thing>,
    people: bool,
) -> Privacy {
    if let Some(known) = meaning.privacy {
        return known;
    }
    let Some(says) = meaning.says else { return Privacy::Open };
    let person =
        |thing: Option<&'static Thing>| thing.is_some_and(|thing| thing.class == Class::Person);
    let about_person = match meaning.thing {
        Some(_) => person(meaning.thing),
        // Contact data of nobody knows whom is treated as somebody's.
        None => person(subject) || people || subject.is_none() && says.role == Role::Contact,
    };
    let home = people
        && matches!(says.id, "coordenada" | "latitud" | "longitud" | "direccion")
        && meaning
            .thing
            .is_none_or(|thing| matches!(thing.id, "lugar" | "vivienda" | "hogar" | "predio"));
    // A count or a yes or no about people points to nobody.
    let value = column.kind != Kind::Checkbox && says.role != Role::Measure;
    // Among people, any code of theirs tells one from another.
    let own = person(meaning.thing) || meaning.thing.is_none() && person(subject);
    let theirs = people && own && says.id == "codigo" && column.kind != Kind::Checkbox;
    if says.id == "documento"
        || value && about_person && POINTS_TO.contains(&says.id)
        || theirs
        || home
    {
        return Privacy::Personal;
    }
    let ill = people
        && meaning.thing.is_some_and(|thing| {
            matches!(thing.id, "enfermedad" | "medicamento" | "procedimiento" | "vacunacion")
        });
    if meaning.convert == "delicado" || ill && value || delicate(says, column, people) {
        return Privacy::Sensitive;
    }
    // Contractors, merchants and those who pay a tax are companies in some rows and people in others.
    let taxed = subject.is_some_and(|subject| subject.id == "impuesto");
    let either = |thing: &Thing| match thing.id {
        "proveedor" => true,
        "empresa" | "establecimiento" => {
            taxed
                || subject.is_some_and(|subject| {
                    subject.id == thing.id
                        || subject.id == "empresa" && thing.id == "establecimiento"
                })
                || meaning.detail.split(' ').any(|word| OF_EITHER.contains(&word))
        }
        "impuesto" => says.id != "nombre" && says.id != "nit",
        _ => false,
    };
    let points = matches!(says.id, "nit" | "nombre" | "telefono" | "correo" | "direccion");
    if points && meaning.thing.or(subject).is_some_and(either) {
        return Privacy::Mixed;
    }
    Privacy::Open
}

/// Who signs, owns or owes may be a person even where the column asks for a company.
const OF_EITHER: &[&str] =
    &["contratista", "contribuyente", "propietario", "proponente", "deudor", "arrendatario"];

/// What a name asks when a yes says as much as the disability or the origin itself.
const DELICATE: &[&str] = &[
    "discapaci",
    "lgbt",
    "lgtb",
    "orientacion sexual",
    "victima",
    "desplaza",
    "indigena",
    "etni",
    "afro",
    "gestante",
    "embaraza",
    "enfermedad",
    "religi",
];

/// Whether a yes or no, or the sex of someone, tells their health, origin or orientation.
fn delicate(says: &Trait, column: &Column, people: bool) -> bool {
    use traza_kit::text::fold;
    match says.id {
        "marca" if people => {
            let name = fold(&column.name).replace('_', " ");
            DELICATE.iter().any(|word| name.contains(word))
        }
        // The register of victims writes LGBTI and intersex among men and women.
        "sexo" => fold(&column.about).contains("orientacion sexual"),
        _ => false,
    }
}

/// What only a person has. Two of them with nothing counted mean that each row is someone.
pub(super) const OF_ONE: &[&str] = &[
    "sexo",
    "edad",
    "grupo_edad",
    "etnia",
    "discapacidad",
    "estado_civil",
    "nacionalidad",
    "orientacion_sexual",
    "regimen_salud",
    "tipo_sangre",
    "parentesco",
    "fecha_nacimiento",
    "poblacion_especial",
    "condicion_salud",
];

/// What describes a person in a table of people, and a post, a school or a house elsewhere.
pub(super) const OF_SOMEONE: &[&str] =
    &["nivel_educativo", "ocupacion", "estrato", "tipo_documento"];

/// Things that are never one person, whatever columns describe the people around them.
const NOT_ONE: &[&str] = &[
    "informacion",
    "serie_documental",
    "norma",
    "documento",
    "programa",
    "indicador",
    "suelo",
    "presupuesto",
    "ingreso",
    "estado_financiero",
    "via",
    "espacio",
    "aire",
    "agua",
    "mineral",
    "energia",
    "equipo",
    "software",
    "lugar",
    "cuenca",
    "area_protegida",
    "municipio",
    "ruta",
    "empresa",
    "establecimiento",
    "proveedor",
    "operador",
    "entidad",
    "prestador_salud",
    "biblioteca",
    "especie",
    "medicamento",
    "impuesto",
    "precio",
    "corporacion",
    "aseo",
    "institucion_educativa",
    "programa_academico",
    "servicio",
    "tramite",
    "telecomunicacion",
];

/// Whether each row is one person, by what its columns say.
pub(super) fn about_people(
    cols: &[Column],
    meanings: &[Meaning],
    record: Option<&'static Record>,
) -> bool {
    // The registers of the transparency law list documents, never people.
    if record.is_some_and(|record| record.topic.id == "transparencia") {
        return false;
    }
    let subject = record.map(|record| record.thing);
    let is_person = subject.is_some_and(|thing| thing.class == Class::Person);
    let never = subject.is_some_and(|thing| NOT_ONE.contains(&thing.id));
    let pairs = || meanings.iter().zip(cols);
    let someone = |thing: &Thing| {
        !public_role(thing) && !matches!(thing.class, Class::Company | Class::Office)
    };
    let traits = |wanted: &[&str]| {
        let mut found: Vec<&str> = meanings
            .iter()
            .filter(|meaning| meaning.thing.is_none_or(someone))
            .filter_map(|meaning| meaning.says.map(|says| says.id))
            .filter(|id| wanted.contains(id))
            .collect();
        found.sort_unstable();
        found.dedup();
        found.len()
    };
    let (own, loose) = (traits(OF_ONE), traits(OF_SOMEONE));
    // "Identificación" is a company's number unless something else speaks of a person.
    let named = pairs().any(|(meaning, col)| {
        let Some(says) = meaning.says else { return false };
        let text = col.kind != Kind::Checkbox;
        match says.id {
            "documento" => {
                let card = traza_kit::text::words(&col.name)
                    .iter()
                    .any(|word| matches!(word.as_str(), "cedula" | "cc" | "pasaporte"));
                meaning.thing.map_or(!never && (is_person || card || own > 0), |thing| {
                    !never && someone(thing) && (thing.class == Class::Person || own > 0)
                })
            }
            "nombre" | "fecha_nacimiento" => {
                text && !never
                    && meaning.thing.map_or(is_person, |thing| {
                        thing.class == Class::Person && !public_role(thing)
                    })
            }
            _ => false,
        }
    });
    // A column that counts: "Cantidad", "Número de casos", "Total estudiantes". Someone's own
    // row can say how many children they have, but a row about loans or visits is then a total.
    let counted = pairs().any(|(meaning, col)| {
        let total =
            col.kind != Kind::Checkbox && meaning.says.is_some_and(|says| says.id == "cantidad");
        let one = meaning.detail.split_whitespace().count() <= 1;
        let family = |thing: &Thing| matches!(thing.id, "hogar" | "menor");
        total
            && (!is_person && meaning.thing.is_none_or(|thing| !family(thing))
                || one
                    && meaning.thing.is_none_or(|thing| {
                        matches!(thing.class, Class::Person | Class::Group) && !family(thing)
                    }))
    }) || pairs().filter(|(meaning, _)| period(&meaning.detail).is_some()).count()
        >= 3;
    // A sex and an exact age are one person's, unless the table is about animals or merchants.
    let other = subject.is_some_and(|thing| {
        thing.class == Class::Company || matches!(thing.id, "animal" | "especie")
    });
    let aged = !other && traits(&["sexo"]) + traits(&["edad", "fecha_nacimiento"]).min(1) == 2;
    let least = if never && !aged { 3 } else { 2 };
    let enough = if is_person { own + loose >= 1 } else { own >= least };
    named || !counted && enough
}

/// People named for their position, not for who they are.
fn public_role(thing: &Thing) -> bool {
    matches!(thing.id, "representante" | "responsable" | "propietario" | "solicitante")
}

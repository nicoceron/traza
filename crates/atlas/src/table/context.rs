//! Words that mean one thing in a school, another in a court and another on a road.

use traza_kit::text::{fold, words};

use super::privacy::POINTS_TO;
use crate::{
    column::{Meaning, Sure},
    model::{Model, Privacy, Record, Trait},
    source::{Column, Kind, Table},
};

/// What a table is about and which columns it has, for those that depend on the others.
struct Room<'a> {
    model: &'a Model,
    record: &'a Record,
    /// It is about teaching or about what a school feeds.
    taught: bool,
    /// Each row is a pupil, a teacher or an examination.
    school: bool,
    phones: bool,
    town: bool,
    station: bool,
    /// A register that gives the class of each one holds clinics and people.
    doctors: bool,
    users: bool,
    /// The ministry of defence says beside the table what its only number counts.
    victims: bool,
}

/// Corrects what each column says by the table it is in.
pub(super) fn by_context(model: &Model, record: &Record, table: &Table, meanings: &mut [Meaning]) {
    let room = Room::of(model, record, table, meanings);
    for (meaning, col) in meanings.iter_mut().zip(&table.cols) {
        let Some(says) = meaning.says else { continue };
        let thing = meaning.thing.map_or("", |thing| thing.id);
        let done = room.numbers(thing, says, meaning, col)
            || room.studies(thing, says, meaning, col)
            || room.places(thing, says, meaning);
        if !done {
            room.trades(thing, says, meaning, col);
        }
    }
}

impl<'a> Room<'a> {
    fn of(model: &'a Model, record: &'a Record, table: &Table, meanings: &[Meaning]) -> Self {
        let has = |thing: &str, traits: &[&str]| {
            meanings.iter().any(|meaning| {
                meaning.thing.is_some_and(|other| other.id == thing)
                    && meaning.says.is_some_and(|says| traits.contains(&says.id))
            })
        };
        Self {
            model,
            record,
            taught: record.topic.id == "educacion" || record.thing.id == "alimento",
            school: matches!(record.thing.id, "estudiante" | "docente" | "prueba_saber"),
            phones: meanings
                .iter()
                .any(|meaning| meaning.says.is_some_and(|says| says.id == "telefono")),
            town: has("municipio", &["codigo"]),
            station: has("estacion", &["codigo", "nombre"]),
            doctors: has("operador", &["tipo"]),
            users: meanings.iter().any(|meaning| {
                meaning.thing.is_some_and(|thing| thing.id == "servicio")
                    && meaning.detail == "usuario"
            }),
            victims: fold(&table.about).contains("mide en victimas"),
        }
    }

    fn turn(&self, meaning: &mut Meaning, says: &str) {
        if let Some(says) = self.model.says(says) {
            meaning.turn(says);
        }
    }

    /// Codes that name something else here, and numbers that count or add up.
    fn numbers(&self, thing: &str, says: &Trait, meaning: &mut Meaning, col: &Column) -> bool {
        let numbered =
            matches!(self.record.thing.id, "norma" | "documento" | "tramite" | "expediente");
        match (thing, says.id) {
            ("", "codigo") if meaning.detail == "dane" => self.dane(meaning, col),
            // The number of a row is not the code of the disease, the school or the town in it.
            ("", "codigo") if meaning.detail.is_empty() && !numbered && counts_rows(col) => {
                meaning.detail = "consecutivo".to_owned();
            }
            ("" | "delito" | "accidente", "cantidad")
                if self.victims && meaning.detail.is_empty() =>
            {
                meaning.thing = self.model.thing("victima");
            }
            // Budgets add up the orders and banks the balance of each class of risk.
            (_, "codigo" | "categoria") if col.kind == Kind::Number => {
                let name = fold(&col.name);
                let orders = matches!(&*name, "ordenes" | "obligaciones");
                let adds = self.record.id == "presupuesto" && orders
                    || self.record.id == "financiero" && name.contains("riesgo");
                if !adds {
                    return false;
                }
                self.turn(meaning, if name.contains("numero de") { "cantidad" } else { "valor" });
            }
            _ => return false,
        }
        true
    }

    /// The DANE gives codes to towns, schools and much else.
    fn dane(&self, meaning: &mut Meaning, col: &Column) {
        let about = fold(&col.about);
        let has = |list: &[&str]| list.iter().any(|word| about.contains(word));
        let school = has(&["establecimiento", "institucion", "colegio", "sede"]);
        let of = if has(&["municipi", "divipola", "politic"]) {
            "municipio"
        } else if has(&["departamento del", "departamento de "]) && !has(&["administrativo"]) {
            "departamento"
        } else if school
            || self.taught && (self.town || self.record.thing.id == "institucion_educativa")
        {
            "institucion_educativa"
        } else {
            "municipio"
        };
        meaning.thing = self.model.thing(of);
        meaning.detail.clear();
        if about.is_empty() && self.taught {
            meaning.sure = meaning.sure.min(Sure::Likely);
        }
    }

    /// Degrees, enrolment and the features of a school.
    fn studies(&self, thing: &str, says: &Trait, meaning: &mut Meaning, col: &Column) -> bool {
        let model = self.model;
        let degrees = matches!(
            self.record.id,
            "estudiante" | "programa_academico" | "prueba_saber" | "docente"
        );
        match (thing, says.id) {
            // The programme of a student or a teacher is the degree they study or teach.
            ("programa", says)
                if degrees && !matches!(&*meaning.detail, "deporte" | "tematica") =>
            {
                meaning.thing = model.thing("programa_academico");
                // Only the ministry's code finds the same degree elsewhere.
                let known = fold(&col.about).contains("snies");
                if says == "codigo" && meaning.detail.is_empty() && !known {
                    meaning.detail = "numero".to_owned();
                }
            }
            // The sector and the calendar are of the school, and a pupil only studies there.
            ("", "tipo" | "categoria" | "codigo") if self.school => {
                let name = words(&col.name);
                let has = |list: &[&str]| name.iter().any(|word| list.contains(&word.as_str()));
                if has(&["sector", "caracter", "calendario", "naturaleza", "especialidad"]) {
                    meaning.thing = model.thing("institucion_educativa");
                } else if has(&["modalidad"]) {
                    meaning.thing = model.thing("programa_academico");
                }
            }
            ("servicio", "categoria") if self.taught && meaning.detail == "especialidad medica" => {
                meaning.thing = model.thing("institucion_educativa");
                meaning.detail = "especialidad".to_owned();
            }
            // In a school "Matrícula" counts pupils and registers no company.
            ("matricula", "cantidad" | "codigo")
                if self.taught && col.kind == Kind::Number && fold(&col.name).contains("matr") =>
            {
                self.turn(meaning, "cantidad");
                meaning.thing = model.thing("estudiante");
                meaning.detail = format!("matricula {}", meaning.detail).trim().to_owned();
            }
            ("prueba_saber", "puntaje") if !self.taught => meaning.thing = None,
            ("programa_academico", "tipo") if meaning.detail == "jornada" && !self.taught => {
                meaning.thing = None;
            }
            _ => return false,
        }
        true
    }

    /// Whose a coordinate or an address is, and names that look like one.
    fn places(&self, thing: &str, says: &Trait, meaning: &mut Meaning) -> bool {
        match (thing, says.id) {
            // Beside the name of a station, the coordinates and the height are its own.
            ("", "latitud" | "longitud" | "altitud" | "coordenada" | "norte" | "este")
                if self.station =>
            {
                meaning.thing = self.model.thing("estacion");
            }
            ("municipio" | "departamento" | "pais" | "barrio", "descripcion") => {
                self.turn(meaning, "nombre");
            }
            // "Municipio de domicilio" is a town and not an address.
            ("municipio" | "departamento" | "pais" | "barrio", "direccion") => {
                let coded = meaning.detail.split(' ').any(|word| word == "codigo");
                self.turn(meaning, if coded { "codigo" } else { "nombre" });
                meaning.detail = format!("domicilio {}", meaning.detail).trim().to_owned();
            }
            // Beside the number of a user, the address is where they live.
            ("" | "servicio", "direccion") if self.users => {
                meaning.thing = self.model.thing("beneficiario");
            }
            _ => return false,
        }
        true
    }

    /// Telephones, clinics, courts and models of things.
    fn trades(&self, thing: &str, says: &Trait, meaning: &mut Meaning, col: &Column) {
        let topic = self.record.topic.id;
        let trial = matches!(topic, "seguridad" | "territorio" | "ambiente")
            || matches!(self.record.id, "expediente" | "sancion" | "auditoria" | "comparendo");
        let made = matches!(
            self.record.thing.id,
            "vehiculo" | "equipo" | "producto" | "medicamento" | "software" | "contrato"
        );
        match (thing, says.id) {
            // Beside a telephone, "Extensión" is part of the number and not a surface.
            (_, "area") if self.phones && fold(col.name.trim()).starts_with("extension") => {
                self.turn(meaning, "telefono");
                meaning.detail = "extension".to_owned();
            }
            // Who provides health is a clinic, or a doctor who works alone, and not a utility.
            ("operador", _) if topic == "salud" && fold(&col.name).contains("prestador") => {
                meaning.thing = self.model.thing("prestador_salud");
                if self.doctors && POINTS_TO.contains(&says.id) {
                    meaning.privacy = meaning.privacy.or(Some(Privacy::Mixed));
                }
            }
            // In courts, audits and fines a process is not a purchase.
            ("proceso_compra", _) if trial => meaning.thing = self.model.thing("expediente"),
            // "Modelo" is a brand's only when things are made.
            (_, "marca_comercial")
                if meaning.detail.is_empty() && fold(&col.name).contains("modelo") && !made =>
            {
                self.turn(meaning, "categoria");
                meaning.detail = "modelo".to_owned();
                meaning.sure = meaning.sure.min(Sure::Likely);
            }
            _ => {}
        }
    }
}

/// Whether a column only numbers the rows: "No." or "ID" with nothing else said of it, or any
/// number explained as a running one.
fn counts_rows(col: &Column) -> bool {
    let about = words(&col.about);
    let running = about.iter().any(|word| {
        ["consecutiv", "secuencia", "autonumeric", "fila", "registro"]
            .iter()
            .any(|start| word.starts_with(start))
    });
    match words(&col.name).join(" ").as_str() {
        "consecutivo" | "consec" => true,
        "n" | "no" | "nro" | "num" | "id" | "item" | "orden" => about.is_empty() || running,
        "numero" | "identificador" | "identificador unico" => running,
        _ => false,
    }
}

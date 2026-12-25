//! Says what a table is: what one row represents, which place and time it speaks about, what
//! must not be brought here and what it joins with.

use std::collections::HashMap;

pub use crate::model::Privacy;
use crate::{
    class::classify,
    column::{self, Meaning, Sure, Why},
    model::{Class, Model, Record, Role, Thing, Trait},
    source::{Column, Kind, Table},
};

/// A table as Traza understands it.
#[derive(Debug)]
pub struct Reading {
    /// `None` when no class of the model fits.
    pub record: Option<&'static Record>,
    pub sure: Sure,
    /// Whether each row is one person, which decides what can be brought here.
    pub people: bool,
    pub columns: Vec<Mapped>,
    pub place: Place,
    pub time: Time,
}

/// One column with its place in the common model.
#[derive(Debug)]
pub struct Mapped {
    /// `municipio.codigo@residencia`. Equal targets of two tables mean the same.
    pub target: String,
    pub thing: Option<&'static Thing>,
    pub says: Option<&'static Trait>,
    pub detail: String,
    pub convert: &'static str,
    pub unit: Option<&'static str>,
    pub sure: Sure,
    pub why: Why,
    pub privacy: Privacy,
    /// The period this column is about, in tables with one column per year or month.
    pub period: Option<String>,
}

impl Mapped {
    /// The key that finds the same thing in another table.
    pub fn hub(&self) -> Option<&'static str> {
        let says = self.says?.id;
        match self.convert {
            "ciiu" => return Some("ciiu"),
            "unspsc" => return Some("unspsc"),
            "bpin" => return Some("bpin"),
            "cie10" => return Some("cie10"),
            "cups" => return Some("cups"),
            _ => {}
        }
        if self.privacy == Privacy::Personal {
            return None;
        }
        match (says, self.thing) {
            ("nit", _) => Some("nit"),
            ("placa", _) => Some("placa"),
            ("coordenada" | "latitud", _) => Some("punto"),
            // The number an office gives a company is not its NIT, nor an invoice its contract.
            ("codigo", Some(thing)) => {
                let own = |word: &str| {
                    matches!(
                        word,
                        "unico"
                            | "uid"
                            | "secop"
                            | "compra"
                            | "contrato"
                            | "proceso"
                            | "adjudicacion"
                    )
                };
                let plain = thing.class == Class::Place || self.detail.split_whitespace().all(own);
                thing.hub.filter(|hub| *hub != "nit" && plain)
            }
            ("nombre", Some(thing)) => match thing.id {
                "municipio" | "departamento" | "especie" => thing.hub,
                _ => None,
            },
            _ => None,
        }
    }

    pub fn role(&self) -> Option<Role> {
        self.says.map(|says| says.role)
    }
}

/// The place a table speaks about.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Place {
    /// Each row says it, in this column.
    Column {
        level: Level,
        at: usize,
    },
    /// The whole table is about one place: its DIVIPOLA code.
    Fixed(String),
    Country,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Level {
    Point,
    Municipality,
    Department,
}

/// The time a table speaks about.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Time {
    /// Each row says it, in this column.
    Column(usize),
    /// One column per period.
    Columns,
    /// The title says it.
    Year(i32),
    /// The state of things when it was last updated.
    Now,
}

/// Understands a table and every column of it.
pub fn read(model: &'static Model, table: &Table) -> Reading {
    let m = letter_m(&table.cols);
    let mut meanings: Vec<Meaning> = table
        .cols
        .iter()
        .map(|col| match spell_sex(col, m) {
            // A count written as text is still a count.
            Some(name) => column::read(model, &name, &Column { kind: Kind::Number, ..col.clone() }),
            None => column::read(model, &col.name, col),
        })
        .collect();
    let (record, sure) = classify(model, table, &meanings);
    if let Some(record) = record {
        for (meaning, col) in meanings.iter_mut().zip(&table.cols) {
            if let Some(within) = column::read_within(model, col, record.id) {
                *meaning = within;
            }
        }
    }
    if let Some(record) = record {
        by_context(model, record, &table.cols, &mut meanings);
    }
    let checked = model.checked(&table.id);
    if let Some(checked) = checked {
        for (meaning, col) in meanings.iter_mut().zip(&table.cols) {
            if let Some(rule) = checked.column(&col.field) {
                *meaning = rule
                    .map_or_else(Meaning::literal, |rule| column::read_by(model, col, rule));
            }
        }
    }
    let subject = record.map(|record| record.thing);
    let people = checked
        .and_then(|checked| checked.people)
        .unwrap_or_else(|| about_people(&table.cols, &meanings, record));
    if people && checked.is_none() {
        theirs(model, subject, &table.cols, &mut meanings);
    }
    confirm_wide(&mut meanings, &table.cols);
    for meaning in meanings.iter_mut().filter(|meaning| meaning.says.is_some()) {
        if checked.is_some() {
            meaning.sure = Sure::Checked;
        }
    }
    let columns: Vec<Mapped> = meanings
        .into_iter()
        .zip(&table.cols)
        .map(|(meaning, col)| place_in_model(meaning, col, subject, people))
        .collect();
    let place = place(table, &columns);
    let time = time(model, table, &columns);
    Reading { record, sure, people, columns, place, time }
}

/// Words that mean one thing in a school, another in a court and another on a road.
fn by_context(model: &Model, record: &Record, cols: &[Column], meanings: &mut [Meaning]) {
    let topic = record.topic.id;
    let taught = topic == "educacion" || record.thing.id == "alimento";
    let phones =
        meanings.iter().any(|meaning| meaning.says.is_some_and(|says| says.id == "telefono"));
    let town = meanings.iter().any(|meaning| {
        meaning.thing.is_some_and(|thing| thing.id == "municipio")
            && meaning.says.is_some_and(|says| says.id == "codigo")
    });
    for (meaning, col) in meanings.iter_mut().zip(cols) {
        let Some(says) = meaning.says else { continue };
        let thing = meaning.thing.map_or("", |thing| thing.id);
        match (thing, says.id) {
            // The DANE gives codes to towns, schools and much else.
            ("", "codigo") if meaning.detail == "dane" => {
                let about = traza_kit::text::fold(&col.about);
                let has = |list: &[&str]| list.iter().any(|word| about.contains(word));
                let school = has(&["establecimiento", "institucion", "colegio", "sede"]);
                let of = if has(&["municipi", "divipola", "politic"]) {
                    "municipio"
                } else if has(&["departamento del", "departamento de "])
                    && !has(&["administrativo"])
                {
                    "departamento"
                } else if school || taught && (town || record.thing.id == "institucion_educativa") {
                    "institucion_educativa"
                } else {
                    "municipio"
                };
                meaning.thing = model.thing(of);
                meaning.detail.clear();
                if about.is_empty() && taught {
                    meaning.sure = meaning.sure.min(Sure::Likely);
                }
            }
            // Beside a telephone, "Extensión" is part of the number and not a surface.
            (_, "area")
                if phones && traza_kit::text::fold(col.name.trim()).starts_with("extension") =>
            {
                if let Some(phone) = model.says("telefono") {
                    meaning.says = Some(phone);
                    meaning.convert = phone.convert;
                    meaning.detail = "extension".to_owned();
                }
            }
            // Budgets add up the orders and banks the balance of each class of risk.
            (_, "codigo" | "categoria")
                if col.kind == Kind::Number
                    && (record.id == "presupuesto"
                        && matches!(
                            &*traza_kit::text::fold(&col.name),
                            "ordenes" | "obligaciones"
                        )
                        || record.id == "financiero"
                            && traza_kit::text::fold(&col.name).contains("riesgo")) =>
            {
                let clients = traza_kit::text::fold(&col.name).contains("numero de");
                if let Some(amount) = model.says(if clients { "cantidad" } else { "valor" }) {
                    meaning.says = Some(amount);
                    meaning.convert = amount.convert;
                }
            }
            ("prueba_saber", "puntaje") if !taught => meaning.thing = None,
            ("programa_academico", "tipo") if meaning.detail == "jornada" && !taught => {
                meaning.thing = None;
            }
            // In courts, audits and fines a process is not a purchase.
            ("proceso_compra", _)
                if matches!(topic, "seguridad" | "territorio" | "ambiente")
                    || matches!(
                        record.id,
                        "expediente" | "sancion" | "auditoria" | "comparendo"
                    ) =>
            {
                meaning.thing = model.thing("expediente");
            }
            // "Modelo" is a brand's only when things are made.
            (_, "marca_comercial")
                if meaning.detail.is_empty()
                    && traza_kit::text::fold(&col.name).contains("modelo")
                    && !matches!(
                        record.thing.id,
                        "vehiculo"
                            | "equipo"
                            | "producto"
                            | "medicamento"
                            | "software"
                            | "contrato"
                    ) =>
            {
                if let Some(class) = model.says("categoria") {
                    meaning.says = Some(class);
                    meaning.convert = class.convert;
                    meaning.detail = "modelo".to_owned();
                    meaning.sure = meaning.sure.min(Sure::Likely);
                }
            }
            _ => {}
        }
    }
}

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

/// In a table of people "Documento" is the number of somebody's card, and any code of theirs
/// tells one person from another.
fn theirs(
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
        if card && !other && matches!(says.id, "codigo" | "nombre" | "documento") {
            if let Some(number) = model.says("documento") {
                meaning.says = Some(number);
                meaning.convert = number.convert;
                meaning.thing = model.thing("persona").filter(|_| !own).or(meaning.thing);
                meaning.sure = Sure::Rule;
            }
        } else if own && says.id == "codigo" && col.kind != Kind::Checkbox {
            meaning.privacy = Some(Privacy::Personal);
        }
    }
}

/// Several numbers that count the same thing by district, age or sex explain each other.
fn confirm_wide(meanings: &mut [Meaning], cols: &[Column]) {
    let key = |meaning: &Meaning, col: &Column| {
        let says = meaning.says.filter(|says| says.role == Role::Measure)?;
        (col.kind == Kind::Number && meaning.why != Why::Description)
            .then(|| (meaning.thing.map(|thing| thing.id), says.id))
    };
    let mut times: HashMap<_, usize> = HashMap::new();
    for (meaning, col) in meanings.iter().zip(cols) {
        if let Some(key) = key(meaning, col) {
            *times.entry(key).or_default() += 1;
        }
    }
    for (meaning, col) in meanings.iter_mut().zip(cols) {
        if meaning.sure == Sure::Likely && key(meaning, col).is_some_and(|key| times[&key] >= 4) {
            meaning.sure = Sure::Rule;
        }
    }
}

/// What a final "M" counts: men beside an "F", women beside an "H".
fn letter_m(cols: &[Column]) -> Option<&'static str> {
    let ends = |letter: &str| {
        let with = |kind| {
            cols.iter()
                .filter(|col| col.kind == kind)
                .filter(|col| last_letter(col).is_some_and(|(_, last)| last == letter))
                .count()
        };
        // Counts written as text are only trusted when there are several.
        with(Kind::Number) > 0 || with(Kind::Text) >= 3
    };
    match (ends("m"), ends("f"), ends("h")) {
        (true, true, _) => Some("hombres"),
        (true, false, true) => Some("mujeres"),
        _ => None,
    }
}

/// The rest of the name and its last letter, when it stands alone and the column counts.
fn last_letter(col: &Column) -> Option<(&str, String)> {
    let name = col.name.trim();
    let name = name.strip_suffix(')').unwrap_or(name);
    let (at, last) = name.char_indices().next_back()?;
    let rest = &name[..at];
    let alone = rest.is_empty() || rest.ends_with([' ', '_', '-', '.', '(']);
    let counts = matches!(col.kind, Kind::Number | Kind::Text);
    (counts && alone).then(|| (rest, last.to_lowercase().to_string()))
}

fn spell_sex(col: &Column, m: Option<&'static str>) -> Option<String> {
    let m = m?;
    let (rest, last) = last_letter(col)?;
    let word = match last.as_str() {
        "f" => "mujeres",
        "h" => "hombres",
        "m" => m,
        _ => return None,
    };
    Some(format!("{rest} {word}"))
}

fn place_in_model(
    meaning: Meaning,
    column: &Column,
    subject: Option<&'static Thing>,
    people: bool,
) -> Mapped {
    let privacy = privacy(&meaning, column, subject, people);
    let thing = meaning.thing.or(meaning.says.and(subject));
    let mut sure = meaning.sure;
    // A name or a class of nobody knows what says less than a date or a coordinate.
    let depends = meaning.says.is_some_and(|says| {
        matches!(says.role, Role::Name | Role::Class | Role::Flag | Role::Text | Role::Measure)
    });
    if depends && meaning.thing.is_none() && subject.is_none() && sure == Sure::Rule {
        sure = Sure::Likely;
    }
    let mut target = match (thing, meaning.says) {
        (Some(thing), Some(says)) => format!("{}.{}", thing.id, says.id),
        (None, Some(says)) => format!("registro.{}", says.id),
        _ => format!("literal.{}", column.field),
    };
    if !meaning.detail.is_empty() {
        target.push('@');
        target.push_str(&meaning.detail);
    }
    let measured = meaning.says.is_some_and(|says| says.role == Role::Measure);
    let period = measured.then(|| period(&meaning.detail)).flatten();
    Mapped {
        target,
        thing,
        says: meaning.says,
        detail: meaning.detail,
        convert: meaning.convert,
        unit: meaning.unit,
        sure,
        why: meaning.why,
        privacy,
        period,
    }
}

/// What identifies a person when the column speaks about one.
const POINTS_TO: &[&str] = &[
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

fn privacy(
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
        && meaning.thing.is_none_or(|thing| thing.id == "lugar");
    // A count or a yes or no about people points to nobody.
    let value = column.kind != Kind::Checkbox && says.role != Role::Measure;
    if says.id == "documento" || value && about_person && POINTS_TO.contains(&says.id) || home {
        return Privacy::Personal;
    }
    let ill = people
        && meaning.thing.is_some_and(|thing| {
            matches!(thing.id, "enfermedad" | "medicamento" | "procedimiento" | "vacunacion")
        });
    if meaning.convert == "delicado" || ill && value {
        return Privacy::Sensitive;
    }
    // Contractors and merchants are companies in some rows and people in others.
    let either = |thing: &Thing| match thing.id {
        "proveedor" => true,
        "empresa" | "establecimiento" => subject.is_some_and(|subject| subject.id == thing.id),
        _ => false,
    };
    let points = matches!(says.id, "nit" | "nombre" | "telefono" | "correo" | "direccion");
    if points && meaning.thing.or(subject).is_some_and(either) {
        return Privacy::Mixed;
    }
    Privacy::Open
}

/// What only a person has. Two of them with nothing counted mean that each row is someone.
const OF_ONE: &[&str] = &[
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
const OF_SOMEONE: &[&str] = &["nivel_educativo", "ocupacion", "estrato", "tipo_documento"];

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
fn about_people(cols: &[Column], meanings: &[Meaning], record: Option<&'static Record>) -> bool {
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
    let enough = if is_person { own + loose >= 1 } else { own >= if never { 3 } else { 2 } };
    named || !counted && enough
}

/// People named for their position, not for who they are.
fn public_role(thing: &Thing) -> bool {
    matches!(thing.id, "representante" | "responsable" | "propietario" | "solicitante")
}

fn place(table: &Table, columns: &[Mapped]) -> Place {
    let find = |things: &[&str], says: &[&str]| {
        columns.iter().position(|column| {
            column.thing.is_some_and(|thing| things.contains(&thing.id))
                && column.says.is_some_and(|other| says.contains(&other.id))
        })
    };
    let point = columns.iter().position(|column| {
        column.says.is_some_and(|says| matches!(says.id, "coordenada" | "latitud" | "geometria"))
            && column.privacy == Privacy::Open
    });
    let municipality =
        find(&["municipio"], &["codigo"]).or_else(|| find(&["municipio"], &["nombre"]));
    let department = find(&["departamento"], &["codigo", "nombre"]);
    let level = municipality
        .map(|at| (Level::Municipality, at))
        .or(point.map(|at| (Level::Point, at)))
        .or(department.map(|at| (Level::Department, at)));
    if let Some((level, at)) = level {
        return Place::Column { level, at };
    }
    let code = table.meta.divipola.as_deref().filter(|code| matches!(code.len(), 2 | 5));
    // A ministry that publishes "by department" gives the address of its office in Bogotá.
    let ministry = table.meta.order.as_deref() == Some("Nacional");
    let code = code.filter(|code| !(ministry && code.starts_with("11")));
    match (table.meta.coverage.as_deref(), code) {
        (Some("Municipal"), Some(code)) => Place::Fixed(code.to_owned()),
        (Some("Departamental"), Some(code)) => Place::Fixed(code[..2].to_owned()),
        _ => Place::Country,
    }
}

fn time(model: &Model, table: &Table, columns: &[Mapped]) -> Time {
    let find = |wanted: &[&str]| {
        columns.iter().position(|column| {
            column.says.is_some_and(|says| wanted.contains(&says.id))
                && column.privacy == Privacy::Open
        })
    };
    let at = find(&["fecha"])
        .or_else(|| find(&["periodo"]))
        .or_else(|| find(&["anio"]))
        .or_else(|| find(&["fecha_inicio", "fecha_fin", "semestre", "trimestre", "mes", "semana"]));
    if columns.iter().filter(|column| column.period.is_some()).count() >= 3 {
        return Time::Columns;
    }
    if let Some(at) = at {
        return Time::Column(at);
    }
    let title = model.vocabulary.read(&table.name);
    title.iter().rev().find_map(|word| year(&word.text)).map_or(Time::Now, Time::Year)
}

fn year(word: &str) -> Option<i32> {
    word.parse().ok().filter(|year| (1950..=2035).contains(year) && word.len() == 4)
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

/// `2019`, `2019-03` or `03` when the words that qualify a measure name a period.
fn period(detail: &str) -> Option<String> {
    let mut found = (None, None);
    for word in detail.split(' ') {
        if let Some(year) = year(word) {
            found.0.get_or_insert(year);
        } else if let Some(month) = MONTHS.iter().position(|month| *month == word) {
            found.1.get_or_insert(month + 1);
        }
    }
    match found {
        (Some(year), Some(month)) => Some(format!("{year}-{month:02}")),
        (Some(year), None) => Some(year.to_string()),
        (None, Some(month)) => Some(format!("{month:02}")),
        (None, None) => None,
    }
}

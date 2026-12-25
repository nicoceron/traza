//! Says what a table is: what one row represents, which place and time it speaks about, what
//! must not be brought here and what it joins with.

use std::collections::HashMap;

pub use crate::model::Privacy;
use crate::{
    about::{self, Said},
    class::classify,
    column::{self, Meaning, Sure, Why},
    model::{Class, Model, Record, Role, Term, Thing, Trait},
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
                    matches!(word, "unico" | "uid" | "secop" | "compra" | "contrato" | "proceso")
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
        by_context(model, record, table, &mut meanings);
    }
    let subject = record.map(|record| record.thing);
    of_whoever(model, subject, table, &mut meanings);
    surnames(model, subject, &table.cols, &mut meanings);
    let who = whose(model, subject, &table.name);
    of_someone(subject, who, &mut meanings);
    let checked = model.checked(&table.id);
    let people = checked.and_then(|checked| checked.people).unwrap_or_else(|| {
        lists_them(model, &table.name, &meanings) || about_people(&table.cols, &meanings, record)
    });
    if people {
        cards(model, subject, &table.cols, &mut meanings);
        of_each(model, subject, who, &mut meanings);
    }
    if let Some(checked) = checked {
        for (meaning, col) in meanings.iter_mut().zip(&table.cols) {
            if let Some(rule) = checked.column(&col.field) {
                *meaning =
                    rule.map_or_else(Meaning::literal, |rule| column::read_by(model, col, rule));
            }
        }
        of_someone(subject, who, &mut meanings);
    }
    confirm_wide(&mut meanings, &table.cols);
    for meaning in meanings.iter_mut().filter(|meaning| meaning.says.is_some()) {
        if checked.is_some() {
            meaning.sure = Sure::Checked;
        }
    }
    let mut columns: Vec<Mapped> = meanings
        .into_iter()
        .zip(&table.cols)
        .map(|(meaning, col)| place_in_model(meaning, col, subject, people))
        .collect();
    // What tells two apart can be what a third one already says.
    (0..2).for_each(|_| tell_apart(model, &table.cols, &mut columns));
    let place = place(table, record, &columns);
    let time = time(model, table, record, &columns);
    Reading { record, sure, people, columns, place, time }
}

/// Words that mean one thing in a school, another in a court and another on a road.
fn by_context(model: &Model, record: &Record, table: &Table, meanings: &mut [Meaning]) {
    let cols = &table.cols;
    let topic = record.topic.id;
    let taught = topic == "educacion" || record.thing.id == "alimento";
    let phones =
        meanings.iter().any(|meaning| meaning.says.is_some_and(|says| says.id == "telefono"));
    let known = |thing: &str, traits: &[&str]| {
        meanings.iter().any(|meaning| {
            meaning.thing.is_some_and(|other| other.id == thing)
                && meaning.says.is_some_and(|says| traits.contains(&says.id))
        })
    };
    let town = known("municipio", &["codigo"]);
    let station = known("estacion", &["codigo", "nombre"]);
    let school = matches!(record.thing.id, "estudiante" | "docente" | "prueba_saber");
    // A register that gives the class of each one holds clinics and people.
    let doctors = known("operador", &["tipo"]);
    let users = meanings.iter().any(|meaning| {
        meaning.thing.is_some_and(|thing| thing.id == "servicio") && meaning.detail == "usuario"
    });
    let numbered = matches!(record.thing.id, "norma" | "documento" | "tramite" | "expediente");
    // The ministry of defence says beside the table what its only number counts.
    let victims = traza_kit::text::fold(&table.about).contains("mide en victimas");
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
            // The programme of a student or a teacher is the degree they study or teach.
            ("programa", trait_id)
                if matches!(
                    record.id,
                    "estudiante" | "programa_academico" | "prueba_saber" | "docente"
                ) && !matches!(&*meaning.detail, "deporte" | "tematica") =>
            {
                meaning.thing = model.thing("programa_academico");
                // Only the ministry's code finds the same degree elsewhere.
                let known = traza_kit::text::fold(&col.about).contains("snies");
                if trait_id == "codigo" && meaning.detail.is_empty() && !known {
                    meaning.detail = "numero".to_owned();
                }
            }
            // The number of a row is not the code of the disease, the school or the town in it.
            ("", "codigo") if meaning.detail.is_empty() && !numbered && counts_rows(col) => {
                meaning.detail = "consecutivo".to_owned();
            }
            ("" | "delito" | "accidente", "cantidad") if victims && meaning.detail.is_empty() => {
                meaning.thing = model.thing("victima");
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
            // The sector and the calendar are of the school, and a pupil only studies there.
            ("", "tipo" | "categoria" | "codigo") if school => {
                let name = traza_kit::text::words(&col.name);
                let says = |list: &[&str]| name.iter().any(|word| list.contains(&word.as_str()));
                if says(&["sector", "caracter", "calendario", "naturaleza", "especialidad"]) {
                    meaning.thing = model.thing("institucion_educativa");
                } else if says(&["modalidad"]) {
                    meaning.thing = model.thing("programa_academico");
                }
            }
            ("servicio", "categoria") if taught && meaning.detail == "especialidad medica" => {
                meaning.thing = model.thing("institucion_educativa");
                meaning.detail = "especialidad".to_owned();
            }
            // In a school "Matrícula" counts pupils and registers no company.
            ("matricula", "cantidad" | "codigo")
                if taught
                    && col.kind == Kind::Number
                    && traza_kit::text::fold(&col.name).contains("matr") =>
            {
                if let Some(count) = model.says("cantidad") {
                    meaning.says = Some(count);
                    meaning.convert = count.convert;
                    meaning.thing = model.thing("estudiante");
                    meaning.detail = format!("matricula {}", meaning.detail).trim().to_owned();
                }
            }
            // Beside the name of a station, the coordinates and the height are its own.
            ("", "latitud" | "longitud" | "altitud" | "coordenada" | "norte" | "este")
                if station =>
            {
                meaning.thing = model.thing("estacion");
            }
            // Who provides health is a clinic, or a doctor who works alone, and not a utility.
            ("operador", _)
                if topic == "salud" && traza_kit::text::fold(&col.name).contains("prestador") =>
            {
                meaning.thing = model.thing("prestador_salud");
                if doctors && POINTS_TO.contains(&says.id) {
                    meaning.privacy = meaning.privacy.or(Some(Privacy::Mixed));
                }
            }
            ("municipio" | "departamento" | "pais" | "barrio", "descripcion") => {
                if let Some(name) = model.says("nombre") {
                    meaning.says = Some(name);
                    meaning.convert = name.convert;
                }
            }
            // "Municipio de domicilio" is a town and not an address.
            ("municipio" | "departamento" | "pais" | "barrio", "direccion") => {
                let coded = meaning.detail.split(' ').any(|word| word == "codigo");
                if let Some(name) = model.says(if coded { "codigo" } else { "nombre" }) {
                    meaning.says = Some(name);
                    meaning.convert = name.convert;
                    meaning.detail = format!("domicilio {}", meaning.detail).trim().to_owned();
                }
            }
            // Beside the number of a user, the address is where they live.
            ("" | "servicio", "direccion") if users => {
                meaning.thing = model.thing("beneficiario");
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

/// Whether a column only numbers the rows: "No." or "ID" with nothing else said of it, or any
/// number explained as a running one.
fn counts_rows(col: &Column) -> bool {
    let about = traza_kit::text::words(&col.about);
    let running = about.iter().any(|word| {
        ["consecutiv", "secuencia", "autonumeric", "fila", "registro"]
            .iter()
            .any(|start| word.starts_with(start))
    });
    match traza_kit::text::words(&col.name).join(" ").as_str() {
        "consecutivo" | "consec" => true,
        "n" | "no" | "nro" | "num" | "id" | "item" | "orden" => about.is_empty() || running,
        "numero" | "identificador" | "identificador unico" => running,
        _ => false,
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

/// In a table of people "Documento" is the number of somebody's card.
fn cards(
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
fn lists_them(model: &Model, title: &str, meanings: &[Meaning]) -> bool {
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
fn surnames(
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
fn of_whoever(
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
fn whose(model: &Model, subject: Option<&'static Thing>, name: &str) -> Option<&'static Thing> {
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
fn of_someone(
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
fn of_each(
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

/// Columns of one table that would read the same keep the words of their names that differ:
/// `Machos de 12 meses` and `Hembras de 12 meses` are not one count.
fn tell_apart(model: &Model, cols: &[Column], columns: &mut [Mapped]) {
    let mut groups: HashMap<String, Vec<usize>> = HashMap::new();
    for (at, column) in columns.iter().enumerate() {
        // A code that finds its thing in other tables is left as it is.
        let joins = column.role() == Some(Role::Key) && column.hub().is_some();
        if column.says.is_some() && !joins {
            groups.entry(column.target.clone()).or_default().push(at);
        }
    }
    for (target, group) in groups.into_iter().filter(|(_, group)| group.len() > 1) {
        let mut known: Vec<&str> = target.split(['.', '@', '_', ' ']).collect();
        known.push(if known.contains(&"anio") { "ano" } else { "" });
        let own = |names: Vec<Vec<String>>| -> Vec<String> {
            let differs = |word: &&String| {
                !known.contains(&word.as_str()) && !names.iter().all(|name| name.contains(word))
            };
            let first = |name: &Vec<String>| {
                name.iter().filter(differs).take(8).cloned().collect::<Vec<_>>().join(" ")
            };
            names.iter().map(first).collect()
        };
        let clash = |found: &[String]| (1..found.len()).any(|at| found[..at].contains(&found[at]));
        let read = |at: &usize| {
            let words = model.vocabulary.read(&cols[*at].name);
            words.into_iter().map(|word| word.text).collect()
        };
        // "No" and "Si" say nothing in a sentence and everything here.
        let answers = group.iter().any(|at| {
            let name = traza_kit::text::words(&cols[*at].name);
            let counts = columns[*at].role() == Some(Role::Measure);
            name.iter().any(|word| word == "si" || word == "no" && counts)
        });
        let mut found = own(group.iter().map(read).collect());
        if answers || clash(&found) {
            let written = |at: &usize| {
                let mut words = traza_kit::text::words(&cols[*at].name);
                words.retain(|word| !matches!(word.as_str(), "de" | "del" | "la" | "el" | "en"));
                words
            };
            found = own(group.iter().map(written).collect());
        }
        for place in 0..group.len() {
            if found[..place].contains(&found[place]) {
                found[place] = format!("{} {}", found[place], place + 1).trim().to_owned();
            }
            if !found[place].is_empty() {
                let column = &mut columns[group[place]];
                let mark = if column.detail.is_empty() { '@' } else { ' ' };
                column.target = format!("{target}{mark}{}", found[place]);
                column.detail = format!("{} {}", column.detail, found[place]).trim().to_owned();
            }
        }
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

/// How far a town that a table names may be from what each row is about. None when it says nothing
/// of where that is.
fn distance(column: &Mapped, subject: &str) -> Option<u8> {
    let has = |word: &str| column.detail.split(' ').any(|other| other == word);
    if column.detail.is_empty() || has(subject) {
        return Some(0);
    }
    // Where someone was born or got a document is not where they are.
    if has("nacimiento") || has("expedicion") {
        return None;
    }
    // A company gets its letters in one town and works in another. A student leaves the town of
    // their school.
    Some(if has("notificacion") || has("colegio") { 2 } else { 1 })
}

fn place(table: &Table, record: Option<&Record>, columns: &[Mapped]) -> Place {
    let subject = record.map_or("", |record| record.thing.id);
    // The nearest one, by code before by name.
    let nearest = |thing: &str| {
        let named = columns.iter().enumerate();
        let named = named.filter(|(_, column)| column.thing.is_some_and(|other| other.id == thing));
        named
            .filter_map(|(at, column)| {
                let by_name = match column.says?.id {
                    "codigo" => false,
                    "nombre" => true,
                    _ => return None,
                };
                let far = distance(column, subject)?;
                Some((far == 2, by_name, far, at))
            })
            .min()
            .map(|(.., at)| at)
    };
    let point = columns.iter().position(|column| {
        column.says.is_some_and(|says| matches!(says.id, "coordenada" | "latitud" | "geometria"))
            && column.privacy == Privacy::Open
            && distance(column, subject).is_some()
    });
    let municipality = nearest("municipio");
    let department = nearest("departamento");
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

/// Dates that say little of when things happened: until when the data goes, when it was loaded, what comes next.
const AROUND: &[&str] = &["corte", "actualizacion", "cargue", "reporte", "proxima", "linea"];

fn time(model: &Model, table: &Table, record: Option<&Record>, columns: &[Mapped]) -> Time {
    // The figures of an account are those of its cut-off day.
    let account = record.is_some_and(|record| {
        matches!(record.id, "presupuesto" | "estado_financiero" | "financiero")
    });
    let find = |wanted: &[&str], around: bool| {
        columns.iter().position(|column| {
            column.says.is_some_and(|says| wanted.contains(&says.id))
                && column.privacy == Privacy::Open
                && (around || !column.detail.split(' ').any(|word| AROUND.contains(&word)))
        })
    };
    let dated = |around| ["fecha", "periodo", "anio"].iter().find_map(|says| find(&[says], around));
    let at = dated(account)
        .or_else(|| dated(true))
        .or_else(|| find(&["fecha_inicio"], true))
        .or_else(|| find(&["fecha_fin", "semestre", "trimestre", "mes", "semana"], true));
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

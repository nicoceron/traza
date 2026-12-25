//! Says what a table is: what one row represents, which place and time it speaks about, what
//! must not be brought here and what it joins with.

use crate::{
    column::{self, Meaning, Sure, Why},
    model::{Class, Model, Record, Role, Thing, Trait},
    source::{Column, Kind, Table},
    words::Word,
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
            ("codigo", Some(thing)) => thing.hub,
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

/// Whether a column may leave its publisher.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Privacy {
    Open,
    /// About someone's health, origin, beliefs or orientation. Only in totals, never per person.
    Sensitive,
    /// Points to one person. Traza never brings it.
    Personal,
}

/// The place a table speaks about.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Place {
    /// Each row says it, in this column.
    Column { level: Level, at: usize },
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
    let meanings: Vec<Meaning> = table.cols.iter().map(|col| column::read(model, col)).collect();
    let (record, sure) = classify(model, table, &meanings);
    let subject = record.map(|record| record.thing);
    let people = about_people(&table.cols, &meanings, subject);
    let columns: Vec<Mapped> = meanings
        .into_iter()
        .zip(&table.cols)
        .map(|(meaning, col)| place_in_model(meaning, col, subject, people))
        .collect();
    let place = place(table, &columns);
    let time = time(model, table, &columns);
    Reading { record, sure, people, columns, place, time }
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
    if meaning.thing.is_none() && subject.is_none() && sure == Sure::Rule && meaning.why != Why::Type {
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
    "documento", "nit", "nombre", "telefono", "correo", "direccion", "fecha_nacimiento", "imagen",
    "contacto", "placa",
];

fn privacy(
    meaning: &Meaning,
    column: &Column,
    subject: Option<&'static Thing>,
    people: bool,
) -> Privacy {
    let Some(says) = meaning.says else { return Privacy::Open };
    let person = |thing: Option<&'static Thing>| thing.is_some_and(|thing| thing.class == Class::Person);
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
    if meaning.personal
        || says.id == "documento"
        || value && about_person && POINTS_TO.contains(&says.id)
        || home
    {
        return Privacy::Personal;
    }
    if meaning.sensitive || meaning.convert == "delicado" {
        return Privacy::Sensitive;
    }
    Privacy::Open
}

fn about_people(cols: &[Column], meanings: &[Meaning], subject: Option<&'static Thing>) -> bool {
    let subject_person = subject.is_some_and(|thing| thing.class == Class::Person);
    let says = |id: &str| meanings.iter().any(|m| m.says.is_some_and(|says| says.id == id));
    let named = meanings.iter().zip(cols).any(|(meaning, col)| {
        let person = meaning
            .thing
            .map_or(subject_person, |thing| thing.class == Class::Person && !public_role(thing));
        let text = col.kind != Kind::Checkbox;
        meaning.says.is_some_and(|says| {
            says.id == "documento" || person && text && matches!(says.id, "nombre" | "fecha_nacimiento")
        })
    });
    let counted = says("cantidad");
    named || says("edad") && says("sexo") && !counted
}

/// People named for their position, not for who they are.
fn public_role(thing: &Thing) -> bool {
    matches!(thing.id, "representante" | "responsable" | "propietario" | "solicitante")
}

/// The class that best explains the title, the tags and the columns.
fn classify(
    model: &'static Model,
    table: &Table,
    meanings: &[Meaning],
) -> (Option<&'static Record>, Sure) {
    let title = model.vocabulary.read(&table.name);
    let tags = model.vocabulary.read(&table.tags.join(" , "));
    let about = model.vocabulary.read(&table.about);
    let mut best: Option<(f64, f64, &'static Record)> = None;
    for record in &model.records {
        let share = share(record, meanings);
        let score = title_score(&title, record)
            + mentions(&tags, record).min(2.0)
            + mentions(&about, record).min(2.0) * 0.5
            + 9.0 * share;
        if best.is_none_or(|(other, _, _)| score > other) {
            best = Some((score, share, record));
        }
    }
    match best {
        Some((score, share, record)) if score >= 3.0 => {
            let sure = if score >= 7.0 || share >= 0.4 { Sure::Rule } else { Sure::Likely };
            (Some(record), sure)
        }
        _ => (None, Sure::Literal),
    }
}

fn title_score(title: &[Word], record: &Record) -> f64 {
    let mut found: Vec<f64> = record
        .titles
        .iter()
        .filter(|cue| contains(title, cue))
        .map(|cue| 2.0 + 2.0 * cue.len() as f64)
        .collect();
    found.sort_by(|a, b| b.total_cmp(a));
    found.first().copied().unwrap_or(0.0) + 0.5 * found.len().saturating_sub(1).min(3) as f64
}

fn mentions(words: &[Word], record: &Record) -> f64 {
    record.titles.iter().filter(|cue| contains(words, cue)).count() as f64
}

fn contains(words: &[Word], cue: &[String]) -> bool {
    !cue.is_empty()
        && words
            .windows(cue.len())
            .any(|window| window.iter().zip(cue).all(|(word, wanted)| word.text == *wanted))
}

/// How much of the table speaks about what the class expects.
fn share(record: &Record, meanings: &[Meaning]) -> f64 {
    let useful = meanings.iter().filter(|m| m.says.is_some_and(|says| says.role != Role::Tech)).count();
    if useful == 0 {
        return 0.0;
    }
    let expected = |meaning: &&Meaning| {
        record.columns.iter().any(|wanted| {
            let (wanted, detail) = wanted.split_once('@').map_or((*wanted, None), |(w, d)| (w, Some(d)));
            let (thing, says) = wanted.split_once('.').map_or((wanted, None), |(t, s)| (t, Some(s)));
            meaning.thing.is_some_and(|other| other.id == thing)
                && says.is_none_or(|says| meaning.says.is_some_and(|other| other.id == says))
                && detail.is_none_or(|detail| meaning.detail.starts_with(detail))
                || thing == "tecnico" && meaning.says.is_some_and(|other| other.id == "tecnico")
        })
    };
    meanings.iter().filter(expected).count() as f64 / useful as f64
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
    let municipality = find(&["municipio"], &["codigo"]).or_else(|| find(&["municipio"], &["nombre"]));
    let department = find(&["departamento"], &["codigo", "nombre"]);
    let level = municipality
        .map(|at| (Level::Municipality, at))
        .or(point.map(|at| (Level::Point, at)))
        .or(department.map(|at| (Level::Department, at)));
    if let Some((level, at)) = level {
        return Place::Column { level, at };
    }
    let code = table.meta.divipola.as_deref().filter(|code| code.len() == 5);
    match (table.meta.coverage.as_deref(), code) {
        (Some("Municipal"), Some(code)) => Place::Fixed(code.to_owned()),
        (Some("Departamental"), Some(code)) => Place::Fixed(code[..2].to_owned()),
        _ => Place::Country,
    }
}

fn time(model: &Model, table: &Table, columns: &[Mapped]) -> Time {
    let find = |wanted: &[&str]| {
        columns.iter().position(|column| {
            column.says.is_some_and(|says| wanted.contains(&says.id)) && column.privacy == Privacy::Open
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
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
    "octubre", "noviembre", "diciembre",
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

//! Says what a table is: what one row represents, which place and time it speaks about, what
//! must not be brought here and what it joins with.

mod context;
mod extent;
mod marks;
mod people;
mod privacy;

pub use crate::model::Privacy;
use crate::{
    class::classify,
    column::{self, Meaning, Sure, Why},
    model::{Class, Model, Record, Role, Thing, Trait},
    source::{Column, Kind, Table},
};
use context::by_context;
use extent::{period, place, time};
use marks::{confirm_wide, letter_m, spell_sex, tell_apart};
use people::{cards, lists_them, of_each, of_someone, of_whoever, surnames, whose};
use privacy::{about_people, privacy};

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

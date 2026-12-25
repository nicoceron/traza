//! The tables that a question may read, with what the Atlas knows of their columns.

use std::{collections::HashMap, sync::Arc};

use traza_atlas::{
    atlas::atlas,
    model::{Privacy, Thing},
    phrase::{form, phrase},
    plan::Bring,
    table::Mapped,
};
use traza_cases::folder::{Proof, ProofKind};
use traza_kit::{Error, Result, Str, text::slug};
use traza_net::{
    Lake,
    lake::{
        Kind, LocalTable, PORTAL,
        sql::{Companies, Offer},
    },
};

/// Longest name made out of a title.
const LONGEST: usize = 60;

pub struct Table {
    /// How a question calls it.
    pub name: String,
    pub title: String,
    /// What each row is, such as "un contrato".
    pub row: Option<&'static str>,
    pub columns: Vec<Column>,
    /// Columns that nobody may ask, each with its reason.
    pub closed: Vec<(String, &'static str)>,
    /// Whether the rows of people are left out, so any total is only of companies.
    pub companies: bool,
    pub local: Arc<LocalTable>,
    /// Keeps the people of an example out. A complete copy never brought them.
    guard: Option<Companies>,
}

pub struct Column {
    pub name: String,
    /// What it says, or nothing when nobody knows.
    pub means: Option<String>,
    pub kind: Kind,
    /// How its values are read: `dinero`, `fecha`, `nit`.
    pub convert: &'static str,
}

impl Column {
    /// What its values are, in the words of a person.
    pub fn form(&self) -> &'static str {
        form(self.convert)
    }

    /// Whether its values are amounts, and not codes that are written with numbers.
    pub fn counts(&self) -> bool {
        matches!(self.convert, "dinero" | "decimal" | "entero" | "area" | "porcentaje")
    }
}

/// Every table that this installation keeps and the Atlas knows, by its title.
pub fn all(lake: &Lake) -> Result<Vec<Table>> {
    let mut all = Vec::new();
    for local in lake.downloaded()? {
        all.extend(read(local)?);
    }
    all.sort_by(|one, other| one.title.cmp(&other.title));
    let mut used: HashMap<String, usize> = HashMap::new();
    for table in &all {
        *used.entry(table.name.clone()).or_default() += 1;
    }
    for table in all.iter_mut().filter(|table| used[&table.name] > 1) {
        table.name = format!("{}_{}", table.name, table.dataset().replace('-', "_"));
    }
    Ok(all)
}

/// What the plan of the Atlas would bring of a table is all that a question may see of it, also
/// when it is an example.
fn read(local: Arc<LocalTable>) -> Result<Option<Table>> {
    let atlas = atlas()?;
    let id = &local.manifest.dataset;
    let (Some(entry), Some((published, reading, plan))) = (atlas.entry(id), atlas.table(id)) else {
        return Ok(None);
    };
    let proof = match plan.bring {
        Bring::Rows => None,
        Bring::Companies { proof } => Some(proof),
        Bring::Totals { .. } | Bring::Link(_) => return Ok(None),
    };
    let field = |at: usize| published.cols[at].field.as_str();
    let kept = |name: &str| local.manifest.columns.iter().any(|(kept, _)| kept == name);
    // An example may not have the number that tells a company from a person.
    let proof = proof.map(field).filter(|name| kept(name));
    let subject = reading.record.map(|record| record.thing);
    let known: HashMap<&str, usize> = (0..published.cols.len()).map(|at| (field(at), at)).collect();
    let (mut columns, mut closed, mut guarded) = (Vec::new(), Vec::new(), Vec::new());
    for (name, kind) in &local.manifest.columns {
        let Some(at) = known.get(name.as_str()) else { continue };
        let mapped = &reading.columns[*at];
        let mixed = mapped.privacy == Privacy::Mixed;
        if !plan.columns.contains(at) || (mixed && proof.is_none()) {
            closed.push((name.clone(), why(mapped)));
            continue;
        }
        if mixed {
            guarded.push(name.clone());
        }
        columns.push(column(name, *kind, mapped, subject));
    }
    let guard = proof.map(|proof| Companies { proof: proof.into(), guarded });
    Ok(Some(Table {
        name: named(&entry.title),
        title: entry.title.clone(),
        row: reading.record.map(|record| record.row),
        columns,
        closed,
        companies: guard.is_some(),
        guard: guard.filter(|_| local.made.is_none()),
        local,
    }))
}

/// Why a column is not offered.
fn why(column: &Mapped) -> &'static str {
    match column.privacy {
        Privacy::Personal => "señala a una persona",
        Privacy::Sensitive => "es un dato sensible de las personas",
        Privacy::Mixed => "puede señalar a una persona",
        Privacy::Open => "solo le sirve al sistema de su publicador",
    }
}

fn column(name: &str, kind: Kind, mapped: &Mapped, subject: Option<&Thing>) -> Column {
    let means = phrase(mapped, subject).map(|said| match said.detail {
        Some(detail) => format!("{}, {detail}", said.text),
        None => said.text,
    });
    Column { name: name.into(), means, kind, convert: mapped.convert }
}

/// `secop_ii_contratos_electronicos`. No name begins with a number.
fn named(title: &str) -> String {
    let mut name = slug(title);
    if name.len() > LONGEST {
        let end = name[..LONGEST].rfind('_').unwrap_or(LONGEST);
        name.truncate(end);
    }
    if name.starts_with(|c: char| c.is_ascii_digit()) { format!("t_{name}") } else { name }
}

impl Table {
    pub fn dataset(&self) -> &str {
        &self.local.manifest.dataset
    }

    pub fn offer(&self) -> Offer {
        Offer {
            name: self.name.clone(),
            table: Arc::clone(&self.local),
            columns: self.columns.iter().map(|column| column.name.clone()).collect(),
            closed: self.closed.clone(),
            companies: self.guard.clone(),
        }
    }

    /// Rows that a question may read, when that is known without counting them.
    pub fn rows(&self) -> Option<u64> {
        self.guard.is_none().then_some(self.local.manifest.rows)
    }

    /// The exact copy that a question read.
    pub fn proof(&self, execution: &str) -> Result<Proof> {
        let made = &self.local.manifest;
        let text = |text: String| Str::new(text).map_err(Error::internal);
        Ok(Proof {
            evidence_id: text(format!("evidence_{execution}_{}", made.dataset))?,
            evidence_type: ProofKind::Revision,
            object_id: made.dataset.clone(),
            source_revision_id: Some(text(made.generation.clone())?),
            label: self.title.clone(),
            access_class: "public".into(),
            as_of: made.source_updated_at.or(made.finished_at),
            uri: Some(format!("https://{PORTAL}/d/{}", made.dataset)),
        })
    }

    /// A question that shows what the table is good for: its amounts by year when it has a date,
    /// its largest groups when it has none, or its first rows.
    pub fn example(&self) -> String {
        let of = |wanted: fn(&Column) -> bool| {
            self.columns.iter().find(|column| wanted(column)).map(|column| &column.name)
        };
        let table = &self.name;
        let date = of(|column| column.kind == Kind::Date);
        let total = of(|column| column.kind == Kind::Number && column.convert == "dinero");
        let class = of(|column| column.kind == Kind::Text && column.convert == "categoria");
        if let Some(date) = date {
            let total = total.map(|name| format!(",\n       sum({name}) AS total"));
            let total = total.unwrap_or_default();
            return format!(
                "SELECT strftime('%Y', {date}) AS anio,\n       count(*) AS filas{total}\n\
                 FROM {table}\nGROUP BY anio\nORDER BY anio DESC"
            );
        }
        if let Some(class) = class {
            return format!(
                "SELECT {class}, count(*) AS filas\nFROM {table}\nGROUP BY {class}\n\
                 ORDER BY filas DESC\nLIMIT 20"
            );
        }
        let first: Vec<&str> = self.columns.iter().take(5).map(|c| c.name.as_str()).collect();
        format!("SELECT {}\nFROM {table}\nLIMIT 20", first.join(", "))
    }
}

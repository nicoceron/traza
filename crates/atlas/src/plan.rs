//! How each table would be brought here. The plan says which columns and rows can leave their
//! publisher, how many requests that takes and how often. Nobody runs it: downloads are locked
//! until the owner of the installation opens them.

use crate::{
    model::{Privacy, Role},
    source::{Kind, Table},
    table::{Level, Mapped, Place, Reading},
    terms::Terms,
};

/// Rows of one request. The portal accepts fifty thousand.
pub const PAGE: i64 = 50_000;
/// A total about people is dropped when it counts fewer than these.
pub const LEAST: u32 = 5;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Bring {
    /// Every row, with the columns that are open.
    Rows,
    /// Only the rows of companies and those that name nobody yet, such as an open process. The
    /// column proves which ones are.
    Companies { proof: usize },
    /// Only how many people there are in each group.
    Totals { by: Vec<usize> },
    /// Nothing. The page keeps the link.
    Link(Why),
}

/// What keeps a table where it is.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Why {
    Unstated,
    NoDerivatives,
    NonCommercial,
    /// It is about people and has nothing to group them by.
    OnlyPeople,
    /// It was published without rows or with nothing worth bringing.
    Empty,
}

impl Why {
    pub fn text(self) -> &'static str {
        match self {
            Self::Unstated => "Su publicador no declara una licencia. Hay que pedirle permiso.",
            Self::NoDerivatives => "Su licencia deja mostrarla y no deja transformarla.",
            Self::NonCommercial => "Su licencia prohíbe usarla en un producto pago.",
            Self::OnlyPeople => "Cada fila es una persona y no hay cómo contarlas por grupos.",
            Self::Empty => "No tiene filas o columnas que sirvan.",
        }
    }
}

#[derive(Debug)]
pub struct Plan {
    pub bring: Bring,
    /// Columns that would come.
    pub columns: Vec<usize>,
    /// Requests of `PAGE` rows.
    pub pages: i64,
    /// What it would weigh, from the kinds of its columns.
    pub bytes: u64,
    /// Every how many days it would be asked again. `None` when nobody updates it.
    pub every: Option<u32>,
}

impl Plan {
    pub fn of(table: &Table, reading: &Reading, terms: Terms) -> Self {
        let mut plan = Self {
            bring: Bring::Link(Why::Empty),
            columns: Vec::new(),
            pages: 0,
            bytes: 0,
            every: every(table.meta.frequency.as_deref()),
        };
        let closed = match terms {
            Terms::NoDerivatives => Some(Why::NoDerivatives),
            Terms::NonCommercial => Some(Why::NonCommercial),
            terms if !terms.sells() => Some(Why::Unstated),
            _ => None,
        };
        if let Some(why) = closed {
            plan.bring = Bring::Link(why);
            return plan;
        }
        if table.rows == 0 {
            return plan;
        }
        if reading.people {
            let by = groups(&reading.columns, &reading.place);
            if by.is_empty() {
                plan.bring = Bring::Link(Why::OnlyPeople);
                return plan;
            }
            plan.columns.clone_from(&by);
            plan.bring = Bring::Totals { by };
            // The answer has the combinations that exist, which are never more than the rows.
            plan.pages = 1;
            plan.bytes = weigh(table, &plan.columns, table.rows.min(PAGE));
            return plan;
        }
        let proof = proof(&reading.columns);
        let comes = |column: &Mapped| match column.privacy {
            Privacy::Open => column.role() != Some(Role::Tech),
            Privacy::Mixed => proof.is_some(),
            Privacy::Sensitive | Privacy::Personal => false,
        };
        plan.columns = (0..table.cols.len()).filter(|at| comes(&reading.columns[*at])).collect();
        if plan.columns.is_empty() {
            return plan;
        }
        plan.bring = proof.map_or(Bring::Rows, |proof| Bring::Companies { proof });
        plan.pages = (table.rows + PAGE - 1) / PAGE;
        plan.bytes = weigh(table, &plan.columns, table.rows);
        plan
    }

    /// The first request, in the language of the portal.
    pub fn query(&self, table: &Table, reading: &Reading) -> Vec<(&'static str, String)> {
        let field = |at: &usize| table.cols[*at].field.as_str();
        let names = self.columns.iter().map(field).collect::<Vec<_>>().join(",");
        let limit = ("$limit", PAGE.to_string());
        match &self.bring {
            Bring::Link(_) => Vec::new(),
            Bring::Totals { .. } => vec![
                ("$select", format!("{names},count(*) as personas")),
                ("$group", names),
                ("$having", format!("count(*)>={LEAST}")),
                limit,
            ],
            Bring::Rows => {
                vec![("$select", format!(":id,{names}")), ("$order", ":id".to_owned()), limit]
            }
            Bring::Companies { proof } => {
                let number = &table.cols[*proof];
                let (company, nobody) = company(&number.field, number.kind);
                // Whatever may name a person is left empty before it leaves the portal.
                let shown = self.columns.iter().map(|at| match reading.columns[*at].privacy {
                    Privacy::Mixed => format!("case({company},{0}) as empresa_{0}", field(at)),
                    _ => field(at).to_owned(),
                });
                let shown = shown.collect::<Vec<_>>().join(",");
                vec![
                    ("$select", format!(":id,{shown}")),
                    ("$where", format!("{company} or {nobody}")),
                    ("$order", ":id".to_owned()),
                    limit,
                ]
            }
        }
    }

    pub fn comes(&self) -> bool {
        !matches!(self.bring, Bring::Link(_))
    }
}

/// How the portal tells a company from a person and from nobody. The tax office numbers companies
/// from eight hundred to nine hundred and ninety-nine million.
fn company(field: &str, kind: Kind) -> (String, String) {
    if kind == Kind::Number {
        (format!("{field} between 800000000 and 999999999"), format!("{field} is null"))
    } else {
        (
            format!("(starts_with({field},'8') or starts_with({field},'9'))"),
            // "No Definido", "No Adjudicado".
            format!("{field} is null or starts_with({field},'No')"),
        )
    }
}

/// The number that tells whether the supplier of a row is a company.
fn proof(columns: &[Mapped]) -> Option<usize> {
    let mixed = || columns.iter().enumerate().filter(|(_, col)| col.privacy == Privacy::Mixed);
    mixed()
        .find(|(_, col)| col.says.is_some_and(|says| says.id == "nit") && col.detail.is_empty())
        .or_else(|| mixed().find(|(_, col)| col.says.is_some_and(|says| says.id == "nit")))
        .map(|(at, _)| at)
}

/// What people can be counted by without pointing at any of them: when, where, sex, age group
/// and up to two classes.
fn groups(columns: &[Mapped], place: &Place) -> Vec<usize> {
    let open = |column: &Mapped| column.privacy == Privacy::Open;
    let find = |things: &[&str], says: &[&str]| {
        columns.iter().position(|column| {
            let thing = column.thing.map_or("", |thing| thing.id);
            open(column)
                && column.says.is_some_and(|column| says.contains(&column.id))
                && (things.is_empty() || things.contains(&thing))
        })
    };
    // The town where the table places each row, before any other it names.
    let town = match place {
        Place::Column { level: Level::Municipality, at } if open(&columns[*at]) => Some(*at),
        _ => find(&["municipio"], &["codigo"]).or_else(|| find(&["municipio"], &["nombre"])),
    };
    let mut chosen: Vec<usize> = [
        find(&[], &["anio"]),
        find(&[], &["mes", "semestre", "trimestre", "periodo"]),
        town,
        find(&["departamento"], &["codigo"]).or_else(|| find(&["departamento"], &["nombre"])),
        find(&[], &["sexo"]),
        find(&[], &["grupo_edad"]),
    ]
    .into_iter()
    .flatten()
    .collect();
    let classes = columns.iter().enumerate().filter(|(_, column)| {
        open(column)
            && column.says.is_some_and(|says| {
                matches!(says.id, "tipo" | "categoria" | "estado" | "estrato" | "nivel_educativo")
            })
    });
    chosen.extend(classes.map(|(at, _)| at).take(2));
    chosen.sort_unstable();
    chosen.dedup();
    chosen
}

/// Letters that a value takes, with its name and its marks.
fn weigh(table: &Table, columns: &[usize], rows: i64) -> u64 {
    let row: u64 = columns
        .iter()
        .map(|at| {
            let col = &table.cols[*at];
            let value = match col.kind {
                Kind::Text => 24,
                Kind::Number => 9,
                Kind::Date => 23,
                Kind::Link => 90,
                Kind::Checkbox => 5,
                Kind::Point => 60,
                Kind::Shape => 2_000,
            };
            value + col.field.len() as u64 + 6
        })
        .sum();
    row * u64::try_from(rows).unwrap_or(0)
}

/// Days between two updates, as the publisher declares them.
fn every(frequency: Option<&str>) -> Option<u32> {
    Some(match frequency? {
        "Diaria" => 1,
        "Semanal" => 7,
        "Quincenal" => 15,
        "Mensual" => 30,
        "Trimestral" => 90,
        "Cuatrimestral" => 120,
        "Semestral" => 180,
        "Anual" => 365,
        "Trienio" | "Más de tres años" => 1_095,
        _ => return None,
    })
}

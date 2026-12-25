//! The answer to a sector question: its groups from more to less, beside the same group one year
//! earlier when both can be compared.

use std::{
    cmp::Reverse,
    collections::{BTreeMap, HashSet},
};

use rust_decimal::{Decimal, prelude::ToPrimitive as _};
use traza_kit::fmt::{cop_short, count, dec, float};
use traza_kit::text::together;
use traza_web::{
    Html, html,
    ui::{self, Cell, Column, cell},
};

use super::saved::departments::{counted, grouped, named};
use crate::{
    brief::department::mentions,
    places::Place,
    recipes::{Answer, Comparison, Recipe, Row, Standing, Subject},
};

/// Groups drawn as bars, and those a table shows before the rest is folded.
const BARS: usize = 8;
const LINES: usize = 25;
/// Groups that are named when they stop appearing.
const NAMED: usize = 4;

type Group = Vec<Option<String>>;

/// The answer for one department.
pub struct Side {
    pub place: &'static Place,
    pub answer: Answer,
}

impl Side {
    fn group(&self, row: &Row) -> Group {
        row.group(&self.answer.record.recipe.dimensions)
    }

    fn of_year(&self, year: i32, filter: &str) -> Vec<&Row> {
        let rows = self.answer.record.rows.iter().filter(|row| row.year == year);
        rows.filter(|row| mentions(&self.group(row), filter)).collect()
    }

    /// Groups of the year that was asked for.
    pub fn rows(&self, filter: &str) -> Vec<&Row> {
        self.of_year(self.answer.record.year, filter)
    }

    /// The same group one year earlier.
    fn compared(&self, row: &Row) -> Option<&Comparison> {
        let dimensions = &self.answer.record.recipe.dimensions;
        self.answer.record.comparisons.iter().find(|comparison| {
            dimensions.iter().all(|name| comparison.group.get(name) == row.values.get(name))
        })
    }
}

/// The name of a group in one line.
fn name(recipe: &Recipe, group: &Group) -> String {
    let (main, more) = named(recipe, group);
    std::iter::once(main)
        .chain(more.into_iter().map(|part| part.to_lowercase()))
        .collect::<Vec<_>>()
        .join(", ")
}

/// The largest groups on one scale, in the same order for every department.
pub fn bars(recipe: &Recipe, sides: &[Side], filter: &str) -> Html {
    let metric = recipe.metric();
    let mut groups: BTreeMap<Group, Vec<Option<Decimal>>> = BTreeMap::new();
    for (index, side) in sides.iter().enumerate() {
        for row in side.rows(filter) {
            let values = groups.entry(side.group(row)).or_insert_with(|| vec![None; sides.len()]);
            values[index] = row.number(metric);
        }
    }
    let mut groups: Vec<_> = groups.into_iter().collect();
    groups.sort_by_key(|(_, values)| Reverse(values.iter().max().copied().flatten()));
    let largest = groups.iter().flat_map(|(_, values)| values).flatten().max();
    let largest = largest.copied().unwrap_or_default().max(Decimal::ONE);
    let shown = groups.len().min(BARS);
    let share = |value: Decimal| (value / largest).to_f64().unwrap_or_default() * 100.0;
    let bars = |index: usize| {
        let line = |(group, values): &(Group, Vec<Option<Decimal>>)| {
            let value = values[index];
            let text = value.map_or_else(|| "Sin dato".into(), |value| dec(value, 0));
            (name(recipe, group), None, value.map_or(0.0, share), text)
        };
        ui::figure_list(&groups[..shown].iter().map(line).collect::<Vec<_>>())
    };
    html! {
        section {
            @if let [_] = sides {
                h3 { (counted(recipe.subject)) @if groups.len() > shown { ", los " (shown) " grupos más grandes" } }
                (bars(0))
            } @else {
                p.muted {
                    (counted(recipe.subject)) ", con la misma escala para los dos."
                    @if groups.len() > shown { " Son los " (shown) " grupos más grandes." }
                }
                div.cols style="--col:20rem" {
                    @for (index, side) in sides.iter().enumerate() {
                        div { p.strong { (side.place.short()) } (bars(index)) }
                    }
                }
            }
        }
    }
}

/// Every group of a department with its year before.
pub fn table(recipe: &Recipe, side: &Side, filter: &str) -> Html {
    let metric = recipe.metric();
    let mut rows = side.rows(filter);
    rows.sort_by_key(|row| Reverse(row.number(metric)));
    let line = |row: &&Row| {
        let mut line = vec![
            cell(super::saved::departments::group(recipe, &side.group(row))),
            ui::num(row.number(metric).map(|value| dec(value, 1))),
        ];
        if recipe.subject != Subject::Tourism {
            line.extend(before(side.compared(row)));
        }
        line.extend(others(recipe.subject, row));
        line
    };
    let (first, rest) = rows.split_at(rows.len().min(LINES));
    let table = |name: &str, rows: &[&Row]| {
        let name = format!("{name} de {}", side.place.short());
        ui::table(columns(recipe, side)).label(name).rows(rows.iter().map(line))
    };
    html! {
        section {
            (table("Grupos", first))
            @if !rest.is_empty() {
                (ui::more(
                    &format!("Ver {}", count(rest.len() as i64, "grupo más", "grupos más")),
                    table("Los demás grupos", rest),
                ))
            }
            (gone(recipe, side, filter))
        }
    }
}

fn columns(recipe: &Recipe, side: &Side) -> Vec<Column> {
    let year = side.answer.record.year;
    let mut columns = vec![Column::new(grouped(recipe))];
    match recipe.subject {
        Subject::Crops => columns.extend([
            Column::num(format!("Toneladas en {year}")),
            Column::num(format!("En {}", year - 1)),
            Column::num("Cambio"),
            Column::num("Hectáreas cosechadas"),
            Column::num("Toneladas por hectárea"),
        ]),
        Subject::Tourism => columns.push(Column::num(format!("Registros de {year}"))),
        Subject::Contracts => columns.extend([
            Column::num(format!("Contratos en {year}")),
            Column::num(format!("En {}", year - 1)),
            Column::num("Cambio"),
            Column::num("Valor firmado"),
        ]),
    }
    columns
}

/// The year before and how much it changed, or why that cannot be said.
fn before(comparison: Option<&Comparison>) -> [Cell; 2] {
    let previous = comparison.and_then(|comparison| comparison.previous);
    let change = comparison.and_then(|comparison| comparison.change_percent);
    let broken = comparison
        .is_some_and(|comparison| comparison.comparison_status == Standing::MethodologyBreak);
    let change = cell(html! {
        @match change {
            _ if broken => span.muted { "No se compara, cambió la forma de medir" },
            Some(change) => { (float(change, 1)) " %" },
            None if previous == Some(0.0) => span.muted { "Antes era cero" },
            None => span.muted { "Falta un dato" },
        }
    });
    [ui::num(previous.map(|value| float(value, 1))), change]
}

/// The rest of the figures of a group.
fn others(subject: Subject, row: &Row) -> Vec<Cell> {
    match subject {
        Subject::Crops => vec![
            ui::num(row.number("harvested_hectares").map(|value| dec(value, 1))),
            ui::num(row.number("yield_t_ha").map(|value| dec(value, 2))),
        ],
        Subject::Tourism => Vec::new(),
        Subject::Contracts => vec![ui::num(row.number("value_cop").map(cop_short))],
    }
}

/// Groups of the year before that no longer appear. Registrations never repeat, so there it
/// would mean nothing.
fn gone(recipe: &Recipe, side: &Side, filter: &str) -> Html {
    if recipe.subject == Subject::Tourism {
        return html! {};
    }
    let year = side.answer.record.year;
    let now: HashSet<Group> = side.rows(filter).into_iter().map(|row| side.group(row)).collect();
    let before = side.of_year(year - 1, filter);
    let gone: Vec<String> = before
        .into_iter()
        .map(|row| side.group(row))
        .filter(|group| !now.contains(group))
        .map(|group| name(recipe, &group))
        .collect();
    html! {
        @match gone.len() {
            0 => {},
            1 => p.muted { (gone[0]) " aparece en " (year - 1) " y no en " (year) "." },
            some if some <= NAMED => p.muted { (together(&gone, "y")) " aparecen en " (year - 1) " y no en " (year) "." },
            many => p.muted { (many) " grupos aparecen en " (year - 1) " y no en " (year) "." },
        }
    }
}

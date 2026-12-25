//! A comparison of places as it was kept: what the DANE published for each one, the difference
//! where it can be taken and the reason where it cannot.

use std::{cmp::Reverse, collections::HashMap};

use rust_decimal::{Decimal, prelude::ToPrimitive as _};
use serde::Deserialize;
use traza_kit::{fmt, text::together};
use traza_web::{
    Html, html,
    ui::{
        self, Cell, Column, cell,
        chart::{Chart, Series},
    },
};

use super::super::subtraction;
use crate::{
    brief::places::{Availability, Captured, Comparability, Compared, Figure, PlacesBrief},
    dane::CAPITAL_PRICES,
    measures::{self, dated, difference, scaled, unit_words, written},
};

/// Lines of the complete table a page shows. The case keeps all of them.
const MAX_LINES: usize = 240;

/// One table of the brief.
struct Part<'a> {
    id: &'a str,
    /// Words of the brief for a table or figure this version of Traza does not know.
    label: &'a str,
    labels: HashMap<&'a str, &'a str>,
    units: HashMap<String, String>,
    rows: Vec<&'a Compared>,
    names: &'a [String],
    /// Whether it describes the whole country instead of the places.
    national: bool,
}

pub fn draw(brief: &PlacesBrief) -> Html {
    let names = names(brief);
    let parts: Vec<Part> = brief
        .request
        .groups
        .iter()
        .map(|group| Part::new(brief, &group.projection_id, &names))
        .collect();
    let (national, local): (Vec<&Part>, Vec<&Part>) = parts.iter().partition(|part| part.national);
    html! {
        div.stack {
            @if let [first, second] = names.as_slice() {
                p.muted { (subtraction(first, second)) }
            }
            @for part in local.iter().chain(&national) { (part.draw()) }
        }
    }
}

/// Names of the places as the other pages write them, with their code when both are called the
/// same.
pub fn names(brief: &PlacesBrief) -> Vec<String> {
    let places = brief.snapshots.iter().map(|snapshot| &snapshot.catalog.geography);
    let named: Vec<(&str, &str)> = places
        .map(|unit| (crate::places::name(&unit.code).unwrap_or(&unit.name), unit.code.as_str()))
        .collect();
    let alike = named.windows(2).any(|pair| pair[0].0 == pair[1].0);
    let write = |(name, code): (&str, &str)| {
        if alike { format!("{name}, código {code}") } else { name.to_owned() }
    };
    named.into_iter().map(write).collect()
}

/// The units of a table as they were when it was kept.
fn units(captured: Option<&Captured>) -> HashMap<String, String> {
    #[derive(Deserialize)]
    struct Meaning {
        fields: Vec<Field>,
    }
    #[derive(Deserialize)]
    struct Field {
        source: String,
        unit: Option<String>,
    }
    let meaning = captured.and_then(|table| serde_json::from_str(&table.meaning_json).ok());
    let fields = meaning.map(|meaning: Meaning| meaning.fields).unwrap_or_default();
    fields.into_iter().map(|field| (field.source, field.unit.unwrap_or_default())).collect()
}

fn number(value: Option<&String>) -> Option<Decimal> {
    value?.parse().ok()
}

impl<'a> Part<'a> {
    fn new(brief: &'a PlacesBrief, id: &'a str, names: &'a [String]) -> Self {
        let named = |tables: &'a [Captured]| tables.iter().find(|table| table.projection_id == id);
        let shared = named(&brief.national_context);
        let first = &brief.snapshots[0];
        let offered = first.catalog.groups.iter().find(|group| group.projection_id == id);
        let measures = offered.map(|group| group.measures.as_slice()).unwrap_or_default();
        Self {
            id,
            label: offered.map_or(id, |group| &group.label),
            labels: measures.iter().map(|m| (m.field.as_str(), m.label.as_str())).collect(),
            units: units(shared.or_else(|| named(&first.groups))),
            rows: brief.rows.iter().filter(|row| row.projection_id == id).collect(),
            names,
            national: shared.is_some(),
        }
    }

    fn title(&self) -> &str {
        Some(measures::topic(self.id)).filter(|name| !name.is_empty()).unwrap_or(self.label)
    }

    /// Its title with the places it describes.
    fn name(&self) -> String {
        if self.national {
            return self.title().into();
        }
        format!("{} de {}", self.title(), together(self.names, "y"))
    }

    fn field(&self, field: &'a str) -> &'a str {
        let known = Some(measures::field_name(self.id, field)).filter(|name| !name.is_empty());
        known.or_else(|| self.labels.get(field).copied()).unwrap_or(field)
    }

    fn unit(&self, field: &str) -> &str {
        self.units.get(field).map_or("", String::as_str)
    }

    /// The figure that sums up the table, among those that were kept.
    fn main(&self) -> &'a str {
        let kept = self.rows.first().map(|row| row.values.as_slice()).unwrap_or_default();
        let main = measures::main_field(self.id);
        let found = kept.iter().find(|figure| figure.field == main).or(kept.first());
        found.map_or("", |figure| &figure.field)
    }

    fn figure(&self, row: &'a Compared, field: &str) -> Option<&'a Figure> {
        row.values.iter().find(|figure| figure.field == field)
    }

    fn split(&self) -> bool {
        self.rows.iter().any(|row| row.dimension.is_some())
    }

    fn pair(&self) -> bool {
        !self.national && self.names.len() == 2
    }

    /// Whether the figures of both places were subtracted or a reason not to was given.
    fn subtracted(&self) -> bool {
        let context = |figure: &Figure| figure.status == Comparability::Context;
        self.pair() && !self.rows.iter().flat_map(|row| &row.values).any(context)
    }

    fn draw(&self) -> Html {
        let known = |row: &&&Compared| {
            row.values.iter().any(|figure| figure.left.is_some() || figure.right.is_some())
        };
        let Some(period) = self.rows.iter().filter(known).map(|row| row.period.as_str()).max()
        else {
            return html! {
                section.stack.tight {
                    h3 { (self.title()) }
                    p.muted { "El DANE no publica estas cifras para " (together(self.names, "y")) "." }
                }
            };
        };
        let total: usize = self.rows.iter().map(|row| row.values.len()).sum();
        let summed: usize =
            self.rows.iter().filter(|row| row.period == period).map(|row| row.values.len()).sum();
        html! {
            section.stack.tight {
                h3 { (self.title()) ", " (dated(self.id, period)) }
                @if self.national { p.muted { "Es de todo el país. No dice cómo es cada lugar." } }
                @else if self.id == CAPITAL_PRICES {
                    p.muted { "Es de la ciudad capital, no de todo el departamento, y por eso no se resta." }
                }
                (self.summary(period))
                @for name in self.absent() {
                    p.muted { "El DANE no publica para " (name) " ninguna de estas cifras." }
                }
                (self.chart())
                @if total > summed || self.split() {
                    (ui::more("Ver todas las cifras guardadas", self.everything(total)))
                }
            }
        }
    }

    /// Places without a single figure in the table.
    fn absent(&self) -> Vec<&'a str> {
        let silent = |state: Option<Availability>| state == Some(Availability::NotPublished);
        let left = self.rows.iter().all(|row| silent(Some(row.left_state)));
        let right = self.rows.iter().all(|row| silent(row.right_state));
        let sides = [left, right];
        let names = self.names.iter().zip(sides).filter(|(_, absent)| *absent && !self.national);
        names.map(|(name, _)| name.as_str()).collect()
    }

    fn columns(&self) -> Vec<Column> {
        let mut columns = if self.national {
            vec![Column::num("Colombia")]
        } else {
            self.names.iter().map(Column::num).collect()
        };
        if self.subtracted() {
            columns.push(Column::num("Diferencia"));
        }
        columns
    }

    fn cells(&self, figure: &Figure) -> Vec<Cell> {
        let unit = self.unit(&figure.field);
        let text = |value: &Option<String>| {
            ui::num(number(value.as_ref()).map(|value| written(unit, value)))
        };
        let mut cells = vec![text(&figure.left)];
        if self.pair() {
            cells.push(text(&figure.right));
        }
        if self.subtracted() {
            let reason = match figure.status {
                Comparability::Comparable => None,
                Comparability::Missing => Some("Falta un dato"),
                other => Some(other.label()),
            };
            let value = number(figure.difference.as_ref()).map(|value| difference(unit, value));
            cells.push(cell(html! {
                @match (reason, value) {
                    (None, Some(value)) => (value),
                    (reason, _) => span.muted { (reason.unwrap_or("Falta un dato")) },
                }
            }));
        }
        cells
    }

    /// The latest period: every figure, or the main one of each activity or product.
    fn summary(&self, period: &str) -> Html {
        let main = self.main();
        let rows = self.rows.iter().filter(|row| row.period == period);
        if !self.split() {
            let columns = std::iter::once(Column::new("Dato")).chain(self.columns());
            let lines = rows.flat_map(|row| &row.values).map(|figure| {
                std::iter::once(cell(self.field(&figure.field))).chain(self.cells(figure)).collect()
            });
            return html! { (ui::table(columns).label(self.name()).rows(lines)) };
        }
        let mut lines: Vec<(String, &Figure)> =
            rows.filter_map(|row| Some((self.part(row), self.figure(row, main)?))).collect();
        lines.sort_by_key(|(_, figure)| Reverse(number(figure.left.as_ref())));
        let columns =
            std::iter::once(Column::new(measures::part_name(self.id))).chain(self.columns());
        html! {
            p.muted { (self.field(main)) "." }
            (ui::table(columns).label(self.name()).rows(lines.iter().map(|(name, figure)| {
                std::iter::once(cell(name.as_str())).chain(self.cells(figure)).collect()
            })))
        }
    }

    fn part(&self, row: &Compared) -> String {
        row.dimension.as_deref().map_or_else(String::new, |name| measures::part(self.id, name))
    }

    /// The main figure through time on one scale.
    fn chart(&self) -> Html {
        if self.split() || self.rows.len() < 3 {
            return html! {};
        }
        let main = self.main();
        let side = |of: fn(&Figure) -> Option<&String>| -> Vec<Option<f64>> {
            let value = |row: &&'a Compared| number(of(self.figure(row, main)?))?.to_f64();
            self.rows.iter().map(value).collect()
        };
        let mut lines = vec![side(|figure| figure.left.as_ref())];
        if self.pair() {
            lines.push(side(|figure| figure.right.as_ref()));
        }
        let names = if self.national { vec!["Colombia".into()] } else { self.names.to_vec() };
        let lines: Vec<Series> = names
            .into_iter()
            .zip(lines)
            .filter(|(_, values)| values.iter().any(Option::is_some))
            .map(|(name, values)| Series { name, values })
            .collect();
        let labels: Vec<String> =
            self.rows.iter().map(|row| measures::period(&row.period)).collect();
        let months = self.rows[0].period.contains('-');
        let unit = self.unit(main);
        let (scale, write) = scaled(unit);
        Chart {
            title: self.field(main),
            note: scale.unwrap_or_else(|| unit_words(unit)),
            axis: if months { "Mes" } else { "Año" },
            format: &write,
        }
        .lines(&labels, &lines)
    }

    /// Every figure that was kept, newest first.
    fn everything(&self, total: usize) -> Html {
        let mut columns = vec![Column::fit("Cuándo")];
        if self.split() {
            columns.push(Column::new(measures::part_name(self.id)));
        }
        columns.push(Column::new("Dato"));
        columns.extend(self.columns());
        let lines = self.rows.iter().rev().flat_map(|row| {
            row.values.iter().map(move |figure| {
                let mut line = vec![cell(dated(self.id, &row.period))];
                if self.split() {
                    line.push(cell(self.part(row)));
                }
                line.push(cell(self.field(&figure.field)));
                line.extend(self.cells(figure));
                line
            })
        });
        html! {
            @if total > MAX_LINES {
                p.muted {
                    "Aquí ves las " (MAX_LINES) " más recientes de " (fmt::int(total as i64))
                    ". El caso guarda todas."
                }
            }
            (ui::table(columns)
                .label(format!("{}, todas las cifras", self.name()))
                .rows(lines.take(MAX_LINES)))
        }
    }
}

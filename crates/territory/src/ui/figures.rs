//! Published survey figures as tables. Every figure keeps its margin beside it, and every table
//! says whom it describes, when, and over which group each percentage is computed.

use traza_kit::fmt::float;
use traza_web::{
    Html, html,
    ui::{self, Cell, Column, cell, chart::Chart},
};

use crate::{
    brief::care::Annex,
    estimates::{Estimate, Range},
    measures::{estimate, estimate_unit, survey_period},
    questions::{Split, Table},
};

/// The people or businesses of a table and what its rows or columns separate.
pub fn title(table: &Table) -> String {
    let whom = match (table.unit, table.annex) {
        // Two tables of the same people, one with how many and another with how long.
        ("percent", Some(_)) => "Cuántas personas lo hacen",
        ("minutes_per_participant_day", _) => "Cuánto tiempo le dedican",
        _ => &table.population,
    };
    match table.split {
        Split::Age => format!("{whom}, por edad"),
        Split::Place => format!("{whom}, por lugar"),
        Split::Nothing | Split::Sex => whom.into(),
    }
}

/// One table of figures with what a person needs to read it well. With `choosing`, whole rows
/// can be picked to keep them in a case.
pub fn table(table: &Table, choosing: bool) -> Html {
    let first = table.columns.first().map_or("", String::as_str);
    let only = table.columns.len() == 1 && first == "Total";
    let mut columns = vec![Column::new(table.head)];
    columns.extend(
        table
            .columns
            .iter()
            .map(|name| Column::num(if only { short_unit(table.unit) } else { name.as_str() })),
    );
    let rows = table.rows.iter().map(|line| {
        let name = if line.name == "Total" && table.head == "Respuesta" {
            short_unit(table.unit)
        } else {
            &line.name
        };
        let ids: Vec<&str> = line.cells.iter().flatten().map(|row| &*row.indicator_id).collect();
        let head = if choosing {
            cell(html! {
                label.option {
                    input type="checkbox" name="cifra" value=(ids.join(","));
                    span { (name) }
                }
            })
        } else {
            cell(name)
        };
        std::iter::once(head).chain(line.cells.iter().map(|row| figure(*row))).collect()
    });
    html! {
        p.muted { (meaning(table)) }
        (chart(table))
        (ui::table(columns).label(title(table)).rows(rows))
        (margins(table))
    }
}

/// The unit as the heading of a column that has nothing else to say.
fn short_unit(unit: &str) -> &'static str {
    match unit {
        "minutes_per_participant_day" => "Tiempo al día",
        "thousand_COP_per_acquiring_household_month" => "Pesos al mes",
        "COP_per_person_day" => "Pesos al día",
        other => estimate_unit(other),
    }
}

fn figure(row: Option<&Estimate>) -> Cell {
    let Some(row) = row else { return ui::num(None::<&str>) };
    cell(html! {
        div {
            (estimate(&row.unit, row.value()))
            @if let Some(range) = row.range() { small { (span(&row.unit, range)) } }
            @if row.fragile() { small { strong { "Poco precisa" } } }
        }
    })
}

/// `de 14,9 a 18,9 %`. Nothing a survey counts can be below zero.
fn span(unit: &str, range: Range) -> String {
    let low = range.low.max(0.0);
    match unit {
        "percent" => format!("de {} a {} %", float(low, 1), float(range.high, 1)),
        _ => format!("de {} a {}", estimate(unit, low), estimate(unit, range.high)),
    }
}

/// Whom, when and over what the figures were computed, in a few sentences.
fn meaning(table: &Table) -> String {
    let people = the(&table.population);
    let when = survey_period(table.period);
    let mut text = match table.unit {
        "percent" => format!("Porcentaje de {people}, en {when}."),
        "minutes_per_participant_day" => format!(
            "Promedio al día de quienes hacen la actividad, en {when}. No es el promedio de {people}."
        ),
        "thousand_COP_per_acquiring_household_month" => format!(
            "Promedio al mes de los hogares que compran en cada categoría, en {when}. Las categorías no se suman."
        ),
        "COP_per_person_day" => format!("Promedio al día por persona que viaja, en {when}."),
        "books_per_person" => format!("Promedio de {people}, en {when}."),
        _ => format!("{}, en {when}. Es una estimación, no un conteo.", table.population),
    };
    if let Some(answer) = &table.answer {
        text = format!("{answer}. {text}");
    }
    if let Some(asked) = table.figures().find_map(|row| row.reference_period.as_deref()) {
        text.push(' ');
        text.push_str(&asked_about(asked));
    }
    if table.unit == "percent" && table.columns.len() > 1 {
        let own = if table.head == "Respuesta" { "su columna" } else { "su fila y su columna" };
        text.push_str(&format!(" Cada porcentaje es del grupo de {own}."));
    }
    if let Some(base) = table.base() {
        text.push_str(&format!(" En total son {}.", people_count(base)));
    }
    if let Some(note) = &table.note {
        text.push_str(&format!(" {note}."));
    }
    if table.annex.is_some_and(|annex| annex != Annex::COMPLETE) {
        text.push_str(
            " Deja por fuera la Orinoquía y la Amazonía, para poder comparar con encuestas anteriores.",
        );
    }
    text
}

/// What the interview asked about.
fn asked_about(period: &str) -> String {
    if period.starts_with("Día de referencia") {
        return "Cuenta un día de cada persona, entre septiembre de 2024 y agosto de 2025.".into();
    }
    format!("Se preguntó por lo hecho {period}.")
}

/// A base published in thousands of people.
fn people_count(thousands: f64) -> String {
    if thousands >= 1000.0 {
        return format!("{} millones de personas", float(thousands / 1000.0, 1));
    }
    format!("{} mil personas", float(thousands, 0))
}

/// What the ranges mean and what was left out.
fn margins(table: &Table) -> Html {
    let ranges: Vec<Range> = table.figures().filter_map(Estimate::range).collect();
    let fragile = table.figures().any(Estimate::fragile);
    let margin = match ranges.iter().all(|range| range.stated) {
        _ if ranges.is_empty() => "El DANE no publica el margen de error de estas cifras.",
        true => "Bajo cada cifra está su intervalo con 95 % de confianza.",
        false => {
            "Bajo cada cifra está el rango que deja su margen de error. El DANE no dice con qué \
             nivel de confianza lo calculó."
        }
    };
    html! {
        p.muted {
            (margin)
            @if fragile {
                " Una cifra poco precisa tiene más de 15 % de error relativo. Mira su rango antes de usarla."
            }
            @if table.halved { " Las respuestas «No» completan el 100 % y no se muestran." }
        }
    }
}

/// The first column of a table with its ranges on one scale, when there is something to compare.
fn chart(table: &Table) -> Html {
    // Minutes are drawn in hours, so the axis falls on half hours.
    let scale = if table.unit == "minutes_per_participant_day" { 60.0 } else { 1.0 };
    let ranged = |line: &crate::questions::Line| {
        let row = (*line.cells.first()?)?;
        let range = row.range()?;
        let name = line.name.clone();
        Some((name, range.low.max(0.0) / scale, row.value() / scale, range.high / scale))
    };
    let rows: Vec<_> = table.rows.iter().filter_map(ranged).collect();
    if !(3..=12).contains(&rows.len()) {
        return html! {};
    }
    let column = table.columns.first().map_or("Total", String::as_str);
    let title = format!("{column}, con su margen de error");
    let unit = table.unit.to_owned();
    Chart {
        title: &title,
        note: "El punto es la cifra publicada y la línea, el rango que deja su margen de error.",
        axis: table.head,
        format: &move |value| estimate(&unit, value * scale),
    }
    .intervals_above(&rows)
}

/// `Personas de 12 años y más` reads `las personas de 12 años y más` inside a sentence.
fn the(population: &str) -> String {
    let mut letters = population.chars();
    let first = letters.next().map(char::to_lowercase).into_iter().flatten();
    let text: String = first.chain(letters).collect();
    let article = match text.split(' ').next() {
        Some("personas") => "las",
        Some("población") => "la",
        _ => "los",
    };
    format!("{article} {text}")
}

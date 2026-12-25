//! A sector compared in one or two departments, as it was kept.

use std::cmp::Reverse;

use rust_decimal::Decimal;
use traza_kit::fmt::dec;
use traza_web::{
    Html, html,
    ui::{self, Column, cell},
};

use super::super::subtraction;
use crate::{
    brief::department::{DepartmentBrief, Pairing},
    recipes::{Recipe, Subject, recipe},
};

/// Groups a page shows at once. The case keeps all of them.
const MAX_LINES: usize = 60;

/// What the main figure of a question counts.
pub fn counted(subject: Subject) -> &'static str {
    match subject {
        Subject::Crops => "Toneladas producidas",
        Subject::Tourism => "Prestadores con registro nacional de turismo",
        Subject::Contracts => "Contratos firmados",
    }
}

/// What the groups of a question are.
pub fn grouped(recipe: &Recipe) -> &'static str {
    match recipe.id {
        "crop-supply" => "Cultivo",
        "tourism-register" => "Tipo de prestador",
        "public-contracts" => "Tipo de contrato",
        "procurement-methods" => "Forma de contratar",
        "procurement-sectors" => "Sector de la entidad",
        _ => "Grupo",
    }
}

/// The name of a group and what sets it apart. A crop also says its physical state and cycle,
/// because two states of the same crop are never added.
pub fn named(recipe: &Recipe, parts: &[Option<String>]) -> (String, Vec<String>) {
    let part = |name: &str| {
        let at = recipe.dimensions().position(|known| known == name)?;
        parts.get(at)?.clone()
    };
    let main = match recipe.subject {
        Subject::Crops => part("crop"),
        _ => parts.first().cloned().flatten(),
    };
    let more = match recipe.subject {
        Subject::Crops => [part("physical_state"), part("cycle")].into_iter().flatten().collect(),
        Subject::Tourism => part("registration_status").into_iter().collect(),
        Subject::Contracts => Vec::new(),
    };
    (main.unwrap_or_else(|| "Sin nombre en la fuente".into()), more)
}

pub fn group(recipe: &Recipe, parts: &[Option<String>]) -> Html {
    let (main, more) = named(recipe, parts);
    html! {
        div {
            (main)
            @if !more.is_empty() { small { (more.join(", ")) } }
        }
    }
}

pub fn draw(brief: &DepartmentBrief) -> Html {
    let selections = &brief.request.selections;
    let names: Vec<&str> = selections.iter().map(|side| &*side.label).collect();
    let asked = selections.first().and_then(|side| recipe(&side.recipe_id));
    let number = |text: &Option<String>| text.as_deref()?.parse::<Decimal>().ok();
    let mut rows: Vec<_> = brief.rows.iter().collect();
    rows.sort_by_key(|row| Reverse(number(&row.left).max(number(&row.right))));
    let mut columns = vec![Column::new(asked.map_or("Grupo", grouped))];
    columns.extend(names.iter().map(|name| Column::num(*name)));
    if names.len() == 2 {
        columns.push(Column::num("Diferencia"));
    }
    let lines = rows.iter().take(MAX_LINES).map(|row| {
        let text = |value: &Option<String>| ui::num(number(value).map(|value| dec(value, 1)));
        let mut line = vec![
            match asked {
                Some(recipe) => cell(group(recipe, &row.dimensions)),
                None => cell(row.label.as_str()),
            },
            text(&row.left),
        ];
        if names.len() == 2 {
            line.push(text(&row.right));
            line.push(match row.status {
                Pairing::Comparable => text(&row.difference),
                _ => cell(html! { span.muted { "Falta un dato" } }),
            });
        }
        line
    });
    html! {
        div.stack.tight {
            h3 { (asked.map_or("Cifras", |recipe| counted(recipe.subject))) ", " (brief.request.period) }
            @if let [first, second] = names.as_slice() {
                p.muted { (subtraction(second, first)) }
            }
            @if !brief.request.group_filter.is_empty() {
                p.muted { "Solo están los grupos que dicen «" (brief.request.group_filter) "»." }
            }
            (ui::table(columns).label(format!("Cifras de {}", names.join(" y "))).rows(lines))
            @if rows.len() > MAX_LINES {
                p.muted {
                    "Aquí ves los " (MAX_LINES) " grupos más grandes de " (rows.len())
                    ". El caso guarda todos."
                }
            }
            p.muted {
                "Un grupo sin dato no es un cero. La fuente no lo reporta en ese departamento ese año."
            }
        }
    }
}

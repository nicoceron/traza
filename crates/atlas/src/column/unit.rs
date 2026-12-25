//! The unit that a name or a description declares.

use super::Meaning;
use crate::model::Role;

/// Units that names and descriptions declare. The first that appears wins.
const UNITS: &[(&str, &[&str])] = &[
    ("hectáreas", &["ha", "has", "hectarea", "hectareas"]),
    ("metros cuadrados", &["m2", "mt2", "mts2", "metros cuadrados"]),
    ("metros cúbicos", &["m3", "mt3", "metros cubicos"]),
    ("kilómetros", &["km", "kms", "kilometros"]),
    ("toneladas", &["ton", "toneladas", "tonelada", "t"]),
    ("kilogramos", &["kg", "kgs", "kilogramos", "kilos"]),
    ("gramos", &["gr", "gramos"]),
    ("centímetros", &["cm", "centimetros"]),
    ("milímetros", &["mm", "milimetros"]),
    ("metros", &["mts", "metros", "ml"]),
    ("miligramos por litro", &["mg/l"]),
    ("microgramos por metro cúbico", &["ug/m3", "μg/m3"]),
    ("toneladas por hectárea", &["t/ha", "ton/ha"]),
    ("litros por segundo", &["l/s", "lps"]),
    ("grados centígrados", &["°c", "c°"]),
    ("kilovatios hora", &["kwh"]),
    ("megavatios", &["mw"]),
    ("galones", &["gal", "galones"]),
    ("decibeles", &["db", "dba", "decibeles"]),
    ("millones de pesos", &["millones"]),
    ("miles de pesos", &["miles"]),
    ("dólares", &["usd", "dolares", "us$"]),
    ("pesos", &["$", "cop", "pesos"]),
    ("meses", &["meses"]),
    ("días", &["dias"]),
    ("años", &["anos"]),
    ("semanas", &["semanas"]),
    ("horas", &["horas"]),
];

pub(super) fn unit(name: &str, about: &str, meaning: &Meaning) -> Option<&'static str> {
    let says = meaning.says?;
    if !matches!(says.role, Role::Measure) {
        return None;
    }
    if says.id == "porcentaje" {
        return Some("%");
    }
    let wanted = |unit: &str| match says.id {
        "valor" => matches!(unit, "pesos" | "millones de pesos" | "miles de pesos" | "dólares"),
        "area" => matches!(unit, "hectáreas" | "metros cuadrados" | "kilómetros"),
        "duracion" => matches!(unit, "meses" | "días" | "años" | "semanas" | "horas"),
        "cantidad" | "puntaje" | "tasa" => false,
        _ => !unit.contains("pesos") && !matches!(unit, "meses" | "días" | "años" | "semanas"),
    };
    let found = [name, about].into_iter().find_map(|text| {
        let text = format!(" {} ", traza_kit::text::fold(text));
        UNITS
            .iter()
            .filter(|(unit, _)| wanted(unit))
            .find(|(_, forms)| forms.iter().any(|form| contains_word(&text, form)))
            .map(|(unit, _)| *unit)
    });
    found.or((says.id == "valor").then_some("pesos"))
}

fn contains_word(text: &str, word: &str) -> bool {
    text.match_indices(word).any(|(at, _)| {
        let edge = |c: Option<char>| c.is_none_or(|c| !c.is_alphanumeric());
        edge(text[..at].chars().next_back()) && edge(text[at + word.len()..].chars().next())
    })
}

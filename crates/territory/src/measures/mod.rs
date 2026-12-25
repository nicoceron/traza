//! What the published figures are called on a page, what they mean and how they are written.
//! Saved evidence keeps the exact words of [`crate::labels`].

mod names;
mod write;

use chrono::{Datelike as _, NaiveDate};
use rust_decimal::{Decimal, prelude::ToPrimitive as _};
use traza_kit::time;

use crate::{
    dane::{self, ACTIVITY, BUSINESSES, GDP, POPULATION, POVERTY, Row, Table, VALUE_ADDED},
    places::{self, Place},
};

pub use names::{activity, field_name, main_field, part, part_name, topic};
pub use write::{
    bare, brief, brief_unit, difference, estimate, estimate_unit, scaled, sentence, unit_words,
    writer, written,
};

/// One published figure of a place.
#[derive(Debug, Clone)]
pub struct Reading {
    pub period: String,
    pub value: Decimal,
    unit: &'static str,
}

impl Reading {
    /// The figure with its unit.
    pub fn text(&self) -> String {
        written(self.unit, self.value)
    }

    pub fn amount(&self) -> f64 {
        self.value.to_f64().unwrap_or_default()
    }
}

/// Which period of a table answers "now".
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum When {
    Latest,
    /// Projections go decades ahead, so the current year is the one that matters.
    ThisYear,
}

/// A figure published for every department that has it, in the same period and unit.
#[derive(Debug)]
pub struct Indicator {
    /// Value of `?indicador=`.
    pub key: &'static str,
    pub table: &'static str,
    pub field: &'static str,
    pub name: &'static str,
    /// What it counts and what it does not.
    pub meaning: &'static str,
    when: When,
}

pub const INDICATORS: [Indicator; 8] = [
    Indicator {
        key: "poblacion",
        table: POPULATION,
        field: "total_population",
        name: "Población",
        meaning: "Habitantes que el DANE proyecta para este año. No es un conteo.",
        when: When::ThisYear,
    },
    Indicator {
        key: "pib",
        table: GDP,
        field: "current_price_cop_billions",
        name: "Tamaño de la economía (PIB)",
        meaning: "Valor de lo que se produjo en el año, a precios de ese año.",
        when: When::Latest,
    },
    Indicator {
        key: "pib-por-habitante",
        table: GDP,
        field: "current_price_per_capita_cop",
        name: "PIB por habitante",
        meaning: "Lo que produjo el departamento en el año, repartido entre sus habitantes. \
                  No es lo que gana una persona.",
        when: When::Latest,
    },
    Indicator {
        key: "crecimiento",
        table: GDP,
        field: "annual_real_growth_percent",
        name: "Crecimiento de la economía",
        meaning: "Cambio de la producción frente al año anterior, sin contar el alza de precios.",
        when: When::Latest,
    },
    Indicator {
        key: "negocios",
        table: BUSINESSES,
        field: "business_units_per_1000_people",
        name: "Unidades económicas por cada 1.000 habitantes",
        meaning: "Unidades que contó el Censo Económico Nacional Urbano de 2024. \
                  No equivalen a empresas registradas.",
        when: When::Latest,
    },
    Indicator {
        key: "unidades",
        table: BUSINESSES,
        field: "business_unit_count",
        name: "Unidades económicas",
        meaning: "Unidades que contó el Censo Económico Nacional Urbano de 2024. \
                  No equivalen a empresas registradas.",
        when: When::Latest,
    },
    Indicator {
        key: "ingreso",
        table: POVERTY,
        field: "per_capita_income_cop",
        name: "Ingreso por persona",
        meaning: "Ingreso promedio por persona de cada hogar, en pesos de ese año.",
        when: When::Latest,
    },
    Indicator {
        key: "pobreza",
        table: POVERTY,
        field: "monetary_poverty_percent",
        name: "Pobreza monetaria",
        meaning: "Parte de la población cuyo ingreso no alcanza la línea de pobreza. \
                  El DANE la publica para 23 departamentos y Bogotá.",
        when: When::Latest,
    },
];

impl Indicator {
    /// What the map shows until someone chooses.
    pub const FIRST: &str = "pib-por-habitante";

    pub fn get(key: &str) -> Option<&'static Self> {
        INDICATORS.iter().find(|indicator| indicator.key == key)
    }

    pub fn source(&self) -> Option<&'static Table> {
        dane::table(self.table)
    }

    /// The only period used for every department, so that two figures are never of two years.
    pub fn period(&self) -> String {
        match self.when {
            When::ThisYear => this_year(),
            When::Latest => {
                let periods = self.source().map(|table| table.periods(None)).unwrap_or_default();
                periods.last().cloned().unwrap_or_default()
            }
        }
    }

    pub fn unit(&self) -> &'static str {
        self.source().map_or("", |table| unit_of(table, self.field))
    }

    pub fn of(&self, place: &Place) -> Option<Reading> {
        reading(self.source()?, place, self.field, &self.period())
    }

    /// Every department from more to less. Those without the figure go last, unranked.
    pub fn ranking(&self) -> Vec<(&'static Place, Option<Reading>)> {
        let mut rows: Vec<_> = places::departments().map(|place| (place, self.of(place))).collect();
        rows.sort_by(|(_, a), (_, b)| {
            let value = |reading: &Option<Reading>| reading.as_ref().map(|reading| reading.value);
            value(b).cmp(&value(a))
        });
        rows
    }

    /// Position from the highest figure, and how many departments have one.
    pub fn position(&self, place: &Place) -> Option<(usize, usize)> {
        let own = self.of(place)?.value;
        let others: Vec<Decimal> = places::departments()
            .filter_map(|other| self.of(other).map(|reading| reading.value))
            .collect();
        Some((1 + others.iter().filter(|other| **other > own).count(), others.len()))
    }
}

/// The current year in Colombia, as the DANE writes a period.
pub fn this_year() -> String {
    time::today().year().to_string()
}

fn unit_of(table: &'static Table, field: &str) -> &'static str {
    table.measure(field).map_or("", |measure| measure.unit.as_str())
}

/// A figure of a place in an exact period. `None` when the DANE does not publish it.
pub fn reading(table: &'static Table, place: &Place, field: &str, period: &str) -> Option<Reading> {
    let rows = table.rows(place, None);
    let row = rows.iter().find(|row| table.period(row) == period)?;
    read(table, row, field)
}

/// The most recent figure of a place that has a value.
pub fn latest(table: &'static Table, place: &Place, field: &str) -> Option<Reading> {
    table.rows(place, None).iter().rev().find_map(|row| read(table, row, field))
}

pub fn read(table: &'static Table, row: &Row, field: &str) -> Option<Reading> {
    let value = row.number(field)?;
    Some(Reading { period: table.period(row).into(), value, unit: unit_of(table, field) })
}

/// One value per period, with a gap where nothing is published.
pub fn series(table: &Table, place: &Place, field: &str, periods: &[String]) -> Vec<Option<f64>> {
    let rows = table.rows(place, None);
    let value = |period: &String| {
        rows.iter().find(|row| table.period(row) == period)?.number(field)?.to_f64()
    };
    periods.iter().map(value).collect()
}

/// `2025` stays as it is and `2026-07` reads `jul 2026`.
pub fn period(text: &str) -> String {
    let month = NaiveDate::parse_from_str(&format!("{text}-01"), "%Y-%m-%d");
    month.map_or_else(|_| text.to_owned(), time::month)
}

/// The period of a survey: `2016-2017` reads `2016 a 2017` and `2026-Q1` its quarter.
pub fn survey_period(text: &str) -> String {
    match text.split_once('-') {
        Some((year, "Q1")) => format!("primer trimestre de {year}"),
        Some((from, to)) => format!("{from} a {to}"),
        None => text.into(),
    }
}

/// How firm the figures of a period are, when the DANE says they may still change.
pub fn standing(table: &str, period: &str) -> Option<&'static str> {
    match (table, period) {
        (POPULATION, _) => Some("proyección"),
        (GDP | ACTIVITY, "2025") => Some("preliminar"),
        (GDP | ACTIVITY | VALUE_ADDED, "2024") => Some("provisional"),
        _ => None,
    }
}

/// A period with its standing: `2025, preliminar`.
pub fn dated(table: &str, text: &str) -> String {
    match standing(table, text) {
        Some(standing) => format!("{}, {standing}", period(text)),
        None => period(text),
    }
}

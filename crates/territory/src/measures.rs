//! What the published figures are called on a page, what they mean and how they are written.
//! Saved evidence keeps the exact words of [`crate::labels`].

use chrono::{Datelike as _, NaiveDate};
use rust_decimal::{Decimal, prelude::ToPrimitive as _};
use traza_kit::{
    fmt::{cop, cop_short, dec, float},
    time,
};

use crate::{
    dane::{
        self, ACTIVITY, BUSINESSES, CAPITAL_PRICES, CITY_PRICES, GDP, POPULATION, POVERTY, PRICES,
        PRICES_BY_DIVISION, PRICES_NOW, Row, Table, VALUE_ADDED, WHOLESALE, WORK,
    },
    places::{self, Place},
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

/// A figure with its unit, as a person would write it.
pub fn written(unit: &str, value: Decimal) -> String {
    match unit {
        "COP_1e9_current_prices" | "COP_1e9_chained_volume" => {
            format!("$ {} miles de millones", bare(unit, value))
        }
        "percentage_points" => points(value, 2),
        _ => bare(unit, value),
    }
}

/// A difference between two figures of the same unit. Rates differ in points.
pub fn difference(unit: &str, value: Decimal) -> String {
    let sign = if value.is_sign_negative() && !value.is_zero() { "-" } else { "" };
    let size = value.abs();
    let text = if unit.starts_with("percent") {
        points(size, if monthly(unit) { 2 } else { 1 })
    } else {
        written(unit, size)
    };
    format!("{sign}{text}")
}

fn points(value: Decimal, places: u32) -> String {
    let text = dec(value, places);
    let word = if text == "1" { "punto" } else { "puntos" };
    format!("{text} {word}")
}

/// Changes in prices are published with two decimals and a month moves them little.
fn monthly(unit: &str) -> bool {
    matches!(unit, "percent_month_over_month" | "percent_twelve_month" | "percent_year_to_date")
}

/// A figure whose unit is already in the heading of its column or chart.
pub fn bare(unit: &str, value: Decimal) -> String {
    let few = value.abs() < Decimal::ONE_HUNDRED;
    // Something that exists is never written as zero.
    let tiny = !value.is_zero() && dec(value, 1) == "0";
    match unit {
        "percent_share" if tiny => "menos de 0,1 %".into(),
        "COP_1e9_current_prices" | "COP_1e9_chained_volume" => dec(value, u32::from(few)),
        "COP_per_person_current_prices" => cop(value),
        "coefficient_0_1" => dec(value, 3),
        "percentage_points" => dec(value, 2),
        unit if monthly(unit) => format!("{} %", dec(value, 2)),
        unit if unit.starts_with("percent") => {
            format!("{} %", dec(value, if tiny { 2 } else { 1 }))
        }
        "projected_people" | "economic_units" | "matched_markets" => dec(value, 0),
        _ => dec(value, 1),
    }
}

/// [`bare`] for the numbers of a chart.
pub fn writer(unit: &str) -> impl Fn(f64) -> String {
    move |value| Decimal::from_f64_retain(value).map_or_else(String::new, |value| bare(unit, value))
}

/// How a chart writes its values, and in what they are when they are shortened to fit.
pub fn scaled(unit: &str) -> (Option<&'static str>, impl Fn(f64) -> String) {
    let big = matches!(unit, "COP_per_person_current_prices" | "projected_people");
    let words = big.then(|| brief_unit(unit));
    (words, move |value| if big { brief(unit, value) } else { writer(unit)(value) })
}

/// A figure short enough for the legend of a map. [`brief_unit`] says in what it is.
pub fn brief(unit: &str, value: f64) -> String {
    match unit {
        "COP_per_person_current_prices" => float(value / 1_000_000.0, 1),
        "projected_people" | "economic_units" => float(value / 1_000.0, 0),
        _ => writer(unit)(value),
    }
}

pub fn brief_unit(unit: &str) -> &'static str {
    match unit {
        "COP_per_person_current_prices" => "Millones de pesos por persona",
        "projected_people" => "Miles de habitantes",
        "economic_units" => "Miles de unidades",
        _ => unit_words(unit),
    }
}

/// Words for the unit of a column or a chart.
pub fn unit_words(unit: &str) -> &'static str {
    match unit {
        "COP_1e9_current_prices" => "Miles de millones de pesos de cada año",
        "COP_1e9_chained_volume" => "Miles de millones de pesos, sin el alza de precios",
        "COP_per_person_current_prices" => "Pesos de cada año por persona",
        "coefficient_0_1" => "De 0 (igualdad) a 1 (desigualdad total)",
        "economic_units" => "Unidades económicas",
        "economic_units_per_1000_projected_people" => "Por cada 1.000 habitantes",
        "projected_people" => "Habitantes proyectados",
        "percent_real_growth" => "Porcentaje frente al año anterior",
        "percent_population" => "Porcentaje de la población",
        "percent_share" => "Porcentaje",
        "percent_month_over_month" => "Porcentaje frente al mes anterior",
        "percent_twelve_month" => "Porcentaje frente al mismo mes del año anterior",
        "percent_year_to_date" => "Porcentaje en lo corrido del año",
        "percent_weight" => "Porcentaje de la canasta",
        "percentage_points" => "Puntos porcentuales",
        "percent_median_matched_market_change" => "Porcentaje frente al mes anterior",
        "matched_markets" => "Plazas de mercado",
        _ => "Porcentaje",
    }
}

/// Name of a figure within its table.
pub fn field_name(table: &str, field: &str) -> &'static str {
    match (table, field) {
        (GDP, "current_price_cop_billions") => "PIB a precios de cada año",
        (GDP, "chained_volume_cop_billions") => "PIB sin el alza de precios",
        (_, "current_price_cop_billions") => "Valor agregado a precios de cada año",
        (_, "chained_volume_cop_billions") => "Valor agregado sin el alza de precios",
        (_, "annual_real_growth_percent") => "Crecimiento",
        (_, "current_price_per_capita_cop") => "PIB por habitante",
        (_, "department_gdp_share_percent") => "Parte del PIB del departamento",
        (_, "total_population") => "Población",
        (_, "urban_population") => "Población en cabeceras municipales",
        (_, "rural_population") => "Población en centros poblados y zona rural",
        (_, "business_unit_count") => "Unidades económicas",
        (_, "business_units_per_1000_people") => "Unidades económicas por cada 1.000 habitantes",
        (_, "monetary_poverty_percent") => "Pobreza monetaria",
        (_, "extreme_poverty_percent") => "Pobreza monetaria extrema",
        (_, "gini") => "Desigualdad del ingreso (Gini)",
        (_, "per_capita_income_cop") => "Ingreso por persona",
        (_, "primary_activity_cop_billions") => "Valor agregado de actividades primarias",
        (_, "secondary_activity_cop_billions") => "Valor agregado de actividades secundarias",
        (_, "tertiary_activity_cop_billions") => "Valor agregado de actividades terciarias",
        (_, "department_value_added_share_percent") => "Parte del valor agregado del departamento",
        (_, "participation_rate_percent") => "Personas que trabajan o buscan trabajo",
        (_, "employment_rate_percent") => "Personas ocupadas",
        (_, "unemployment_rate_percent") => "Desempleo",
        (_, "monthly_variation_percent") => "Cambio de precios en el mes",
        (_, "year_to_date_variation_percent") => "Cambio de precios en lo corrido del año",
        (_, "annual_variation_percent") => "Cambio de precios en doce meses",
        (_, "weight_percent") => "Peso en la canasta",
        (_, "annual_contribution_points") => "Aporte a la inflación de doce meses",
        (_, "median_market_change_percent") => "Cambio mediano entre plazas",
        (_, "comparable_markets") => "Plazas con dato en los dos meses",
        _ => "",
    }
}

/// The figure that sums up a table when there is room for only one.
pub fn main_field(table: &str) -> &'static str {
    match table {
        GDP => "current_price_per_capita_cop",
        ACTIVITY => "department_gdp_share_percent",
        POPULATION => "total_population",
        BUSINESSES => "business_units_per_1000_people",
        POVERTY => "monetary_poverty_percent",
        CAPITAL_PRICES | CITY_PRICES | PRICES => "monthly_variation_percent",
        VALUE_ADDED => "current_price_cop_billions",
        WORK => "unemployment_rate_percent",
        PRICES_NOW | PRICES_BY_DIVISION => "annual_variation_percent",
        WHOLESALE => "median_market_change_percent",
        _ => "",
    }
}

/// What a table is about, for someone choosing what to compare.
pub fn topic(table: &str) -> &'static str {
    match table {
        GDP => "Economía (PIB)",
        ACTIVITY => "Economía por actividad",
        POPULATION => "Población",
        BUSINESSES => "Unidades económicas",
        POVERTY => "Pobreza e ingreso",
        CAPITAL_PRICES => "Precios en la ciudad capital",
        VALUE_ADDED => "Economía del municipio (valor agregado)",
        CITY_PRICES => "Precios en la ciudad",
        WORK => "Trabajo en Colombia",
        PRICES => "Precios en Colombia, mes a mes",
        PRICES_NOW => "Precios en Colombia, último dato",
        PRICES_BY_DIVISION => "Precios en Colombia por tipo de gasto",
        WHOLESALE => "Precios mayoristas de alimentos",
        _ => "",
    }
}

/// Short name of an economic activity of the DANE's twelve groups.
pub fn activity(code: &str) -> &'static str {
    match code {
        "A" => "Agro, ganadería, silvicultura y pesca",
        "B" => "Minas y canteras",
        "C" => "Industria",
        "D+E" => "Energía, agua y saneamiento",
        "F" => "Construcción",
        "G+H+I" => "Comercio, transporte, hoteles y restaurantes",
        "J" => "Información y comunicaciones",
        "K" => "Bancos y seguros",
        "L" => "Actividades inmobiliarias",
        "M+N" => "Servicios profesionales y de apoyo",
        "O+P+Q" => "Gobierno, educación y salud",
        "R+S+T" => "Arte, entretenimiento y otros servicios",
        _ => "",
    }
}

/// What the rows of a table are within a period.
pub fn part_name(table: &str) -> &'static str {
    match table {
        ACTIVITY => "Actividad",
        PRICES_BY_DIVISION => "Tipo de gasto",
        WHOLESALE => "Producto",
        _ => "Grupo",
    }
}

/// Name of one row of a table within its period, such as an activity or a product.
pub fn part(table: &str, value: &str) -> String {
    match table {
        ACTIVITY => activity(value).into(),
        PRICES_BY_DIVISION => sentence(value),
        _ => value.into(),
    }
}

/// `Alimentos Y Bebidas No Alcohólicas` as a person would write it.
pub fn sentence(text: &str) -> String {
    let lower = text.trim().to_lowercase();
    let mut letters = lower.chars();
    letters.next().map(|first| first.to_uppercase().chain(letters).collect()).unwrap_or_default()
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

/// A survey estimate with its unit.
pub fn estimate(unit: &str, value: f64) -> String {
    let thousands = || Decimal::from_f64_retain(value).map(|value| value * Decimal::ONE_THOUSAND);
    match unit {
        "percent" => format!("{} %", float(value, 1)),
        "minutes_per_participant_day" => {
            let minutes = value.round() as i64;
            match (minutes / 60, minutes % 60) {
                (0, minutes) => format!("{minutes} min"),
                (hours, 0) => format!("{hours} h"),
                (hours, minutes) => format!("{hours} h {minutes} min"),
            }
        }
        "thousand_COP_per_acquiring_household_month" => thousands().map_or_else(String::new, cop),
        "COP_per_person_day" => format!("$ {}", float(value, 0)),
        "thousand_COP_nominal_annual" => thousands().map_or_else(String::new, cop_short),
        "books_per_person" => float(value, 1),
        _ => float(value, 0),
    }
}

/// Words for the unit of a survey estimate.
pub fn estimate_unit(unit: &str) -> &'static str {
    match unit {
        "percent" => "Porcentaje",
        "minutes_per_participant_day" => "Tiempo al día de quienes hacen la actividad",
        "thousand_COP_per_acquiring_household_month" => {
            "Pesos al mes por hogar que compra en esa categoría"
        }
        "COP_per_person_day" => "Pesos al día por persona",
        "thousand_COP_nominal_annual" => "Pesos del año",
        "books_per_person" => "Libros por persona",
        "estimated_microbusinesses" => "Micronegocios",
        "estimated_persons_occupied" => "Personas ocupadas",
        _ => "",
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

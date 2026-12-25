//! Names of the tables, figures and rows of the DANE release.

use super::sentence;
use crate::dane::{
    ACTIVITY, BUSINESSES, CAPITAL_PRICES, CITY_PRICES, GDP, POPULATION, POVERTY, PRICES,
    PRICES_BY_DIVISION, PRICES_NOW, VALUE_ADDED, WHOLESALE, WORK,
};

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

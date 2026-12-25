//! Names, units and limits that travel inside saved evidence. Their exact text is part of its
//! digest, so it never changes; pages use the plainer words of [`crate::measures`].

/// Unit of a measure in saved evidence.
pub fn unit_label(code: &str) -> &'static str {
    match code {
        "COP_1e9_chained_volume" => "miles de millones COP, volumen encadenado",
        "COP_1e9_current_prices" => "miles de millones COP corrientes",
        "COP_per_person_current_prices" => "COP corrientes por persona",
        "coefficient_0_1" => "coeficiente entre 0 y 1",
        "economic_units" => "unidades económicas",
        "economic_units_per_1000_projected_people" => "unidades por 1.000 residentes proyectados",
        "matched_markets" => "mercados con ambas observaciones",
        "percent_median_matched_market_change" => "% de cambio: mediana de mercados coincidentes",
        "percent_month_over_month" => "% mensual",
        "percent_population" => "% de población",
        "percent_rate" => "%",
        "percent_real_growth" => "% de crecimiento real",
        "percent_share" => "% de participación",
        "percent_twelve_month" => "% anual",
        "percent_weight" => "% de ponderación",
        "percent_year_to_date" => "% año corrido",
        "percentage_points" => "puntos porcentuales",
        "projected_people" => "personas proyectadas",
        _ => "",
    }
}

/// Name of a measure in saved evidence.
pub fn field_label(code: &str) -> &'static str {
    match code {
        "current_price_cop_billions" => "Valor a precios corrientes",
        "chained_volume_cop_billions" => "Valor en volumen encadenado",
        "annual_real_growth_percent" => "Crecimiento real publicado",
        "current_price_per_capita_cop" => "PIB por habitante a precios corrientes",
        "department_gdp_share_percent" => "Participación en el PIB del propio departamento",
        "total_population" => "Población proyectada total",
        "urban_population" => "Población proyectada en cabeceras municipales",
        "rural_population" => "Población proyectada en centros poblados y rural disperso",
        "business_unit_count" => "Unidades económicas CENU",
        "business_units_per_1000_people" => "Densidad sobre población proyectada",
        "monetary_poverty_percent" => "Pobreza monetaria",
        "extreme_poverty_percent" => "Pobreza monetaria extrema",
        "gini" => "Coeficiente de Gini",
        "per_capita_income_cop" => "Ingreso por persona de la unidad de gasto",
        "monthly_variation_percent" => "Variación mensual",
        "primary_activity_cop_billions" => "Valor agregado de actividades primarias",
        "secondary_activity_cop_billions" => "Valor agregado de actividades secundarias",
        "tertiary_activity_cop_billions" => "Valor agregado de actividades terciarias",
        "department_value_added_share_percent" => {
            "Participación en el valor agregado de su departamento"
        }
        "participation_rate_percent" => "Tasa global de participación",
        "employment_rate_percent" => "Tasa de ocupación",
        "unemployment_rate_percent" => "Tasa de desocupación",
        "year_to_date_variation_percent" => "Variación del año corrido",
        "annual_variation_percent" => "Variación anual",
        "weight_percent" => "Ponderación",
        "annual_contribution_points" => "Contribución a la variación anual",
        "median_market_change_percent" => "Mediana no ponderada de cambios por mercado",
        "comparable_markets" => "Mercados con ambos meses observados",
        _ => "",
    }
}

/// Limits saved with every brief. Their exact text is part of its digest.
pub const LIMITATIONS: [&str; 6] = [
    "Se conserva la proyección agregada exacta, no los archivos originales del DANE. Sus URL, revisiones y hashes son procedencia registrada; no se verificó la fuente actual.",
    "Cada medida conserva su territorio, periodo, unidad y universo. Los datos ausentes no son cero ni se sustituyen con otro año, ciudad o promedio nacional.",
    "El contexto nacional y el IPC de capitales se muestran aparte; no son estimaciones locales. SIPSA describe mercados coincidentes, no un índice nacional ni precios territoriales.",
    "La comparación descriptiva usa A menos B solo con dimensiones compatibles. No estima demanda, causalidad, significancia estadística ni conveniencia de inversión.",
    "No se suman tasas, participaciones ni componentes de volumen encadenado. Los importes corrientes no miden crecimiento real y la GEIH conserva posibles rupturas metodológicas.",
    "Completa significa completa para la selección declarada, no para todos los datos del DANE. El corte de periodos no demuestra qué información se conocía en esa fecha.",
];

/// Unit of the difference between two values. Rates and shares differ in percentage points.
pub fn difference_label(unit: &str) -> &'static str {
    match unit {
        "coefficient_0_1" => "diferencia del coeficiente",
        unit if unit.starts_with("percent_") => "puntos porcentuales",
        unit => unit_label(unit),
    }
}

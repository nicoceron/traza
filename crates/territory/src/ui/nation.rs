//! What the DANE publishes only for the whole country: work, prices and wholesale food. It has
//! its own page so nobody reads it as the figure of a municipality.

use rust_decimal::prelude::ToPrimitive as _;
use traza_kit::fmt::dec;
use traza_source::capability;
use traza_web::{
    Caller, Html, Out, Page, Routes, html,
    ui::{
        self, Column, cell,
        chart::{Chart, Series},
    },
};

use super::{closed, facts, origins, page, surveys_open};
use crate::{
    dane::{self, PRICES, PRICES_BY_DIVISION, PRICES_NOW, Row, Table, WHOLESALE, WORK},
    estimates::{self, Published},
    measures::{self, estimate, estimate_unit, field_name, period, sentence, writer},
};

/// Months drawn in a chart of the whole country.
const MONTHS: usize = 36;

pub(super) fn routes() -> Routes {
    Routes::new().page("/markets/colombia", nation)
}

async fn nation(caller: Caller) -> Out<Page> {
    caller.require("geography:read")?;
    let page = page("Colombia")
        .lead("Lo que el DANE publica para todo el país. Ninguna de estas cifras describe a un municipio.")
        .actions(ui::btn("/markets/consumo", "Ver las encuestas"));
    if let Some(why) = closed(&caller, capability::PROFILES) {
        return Ok(page.body(why));
    }
    let surveys = surveys_open(&caller);
    Ok(page
        .origins(origins(&[WORK, PRICES_NOW, PRICES, PRICES_BY_DIVISION, WHOLESALE]))
        .body(html! {
            section { h2 { "Lo esencial" } (facts::table("Lo esencial", facts::national(surveys))) }
            section {
                h2 { "Trabajo y precios" }
                div.cols style="--col:24rem" { (work()) (prices()) }
            }
            section { h2 { "Qué sube y qué baja en la canasta" } (divisions()) }
            @if surveys { section { h2 { "En qué gastan los hogares" } (spending()) } }
            section { h2 { "Alimentos en las plazas mayoristas" } (wholesale()) }
        }))
}

/// The last rows of a national table and the names of their periods.
fn recent(table: &'static Table) -> (Vec<Row>, Vec<String>) {
    let rows = table.national();
    let rows = rows[rows.len().saturating_sub(MONTHS)..].to_vec();
    let labels = rows.iter().map(|row| period(table.period(row))).collect();
    (rows, labels)
}

fn line(name: &str, rows: &[Row], field: &str) -> Series {
    let value = |row: &Row| row.number(field).and_then(|value| value.to_f64());
    Series { name: name.into(), values: rows.iter().map(value).collect() }
}

fn work() -> Html {
    let Some(table) = dane::table(WORK) else { return html! {} };
    let (rows, labels) = recent(table);
    Chart {
        title: "Mercado laboral",
        note: "Ocupadas y activas son porcentajes de la población en edad de trabajar. El desempleo es un porcentaje de quienes trabajan o buscan trabajo.",
        axis: "Mes",
        format: &writer("percent_rate"),
    }
    .lines(
        &labels,
        &[
            line("Activas", &rows, "participation_rate_percent"),
            line("Ocupadas", &rows, "employment_rate_percent"),
            line("Desempleo", &rows, "unemployment_rate_percent"),
        ],
    )
}

fn prices() -> Html {
    let Some(table) = dane::table(PRICES) else { return html! {} };
    let (rows, labels) = recent(table);
    let field = "monthly_variation_percent";
    Chart {
        title: "Cambio de precios cada mes",
        note: "Índice de precios al consumidor frente al mes anterior. Los meses no se suman.",
        axis: "Mes",
        format: &writer("percent_month_over_month"),
    }
    .columns(&labels, &line("Precios", &rows, field).values)
}

fn divisions() -> Html {
    let Some(table) = dane::table(PRICES_BY_DIVISION) else { return html! {} };
    let mut rows = table.national();
    let when = rows.first().map(|row| period(table.period(row))).unwrap_or_default();
    let yearly = "annual_variation_percent";
    rows.sort_by_key(|row| std::cmp::Reverse(row.number(yearly)));
    let fields = [
        yearly,
        "year_to_date_variation_percent",
        "monthly_variation_percent",
        "weight_percent",
        "annual_contribution_points",
    ];
    let columns = std::iter::once(Column::new("Tipo de gasto"))
        .chain(fields.iter().map(|field| Column::num(short(field))));
    html! {
        p.muted { "Precios al consumidor en " (when) ", de lo que más subió a lo que menos en doce meses." }
        (ui::table(columns).label("Precios por tipo de gasto").rows(rows.iter().map(|row| {
            let value = |field: &&str| {
                ui::num(measures::read(table, row, field).map(|reading| reading.text()))
            };
            std::iter::once(cell(sentence(row.word("division")))).chain(fields.iter().map(value)).collect()
        })))
    }
}

fn short(field: &str) -> &'static str {
    match field {
        "annual_variation_percent" => "En doce meses",
        "year_to_date_variation_percent" => "En el año",
        "monthly_variation_percent" => "En el mes",
        "weight_percent" => "Peso en la canasta",
        _ => "Aporte a la inflación",
    }
}

fn spending() -> Html {
    let mut rows: Vec<&Published> = estimates::all()
        .iter()
        .filter(|row| row.family == "ENPH" && !row.label.contains("Total nacional"))
        .collect();
    rows.sort_by(|a, b| b.value().total_cmp(&a.value()));
    let most = rows.first().map_or(1.0, |row| row.value().max(f64::EPSILON));
    let bars: Vec<_> = rows
        .iter()
        .map(|row| {
            let text = estimate(&row.unit, row.value());
            (category(&row.label), None, row.value() / most * 100.0, text)
        })
        .collect();
    let unit = rows.first().map_or("", |row| estimate_unit(&row.unit));
    html! {
        p.muted {
            (unit) ", de 2016 a 2017. Cada cifra promedia solo a los hogares que gastan en eso, así que "
            "las categorías no se suman."
        }
        (ui::figure_list(&bars))
        p { a href="/markets/consumo?familia=ENPH" { "Ver el margen de error de cada una" } }
    }
}

/// `Gasto promedio mensual por hogar adquirente: 06 Salud` names a category of spending.
fn category(label: &str) -> String {
    let name = label.split_once(':').map_or(label, |(_, name)| name).trim();
    name.trim_start_matches(|letter: char| letter.is_ascii_digit()).trim().to_owned()
}

fn wholesale() -> Html {
    let Some(table) = dane::table(WHOLESALE) else { return html! {} };
    let rows = table.national();
    let Some(first) = rows.first() else { return html! {} };
    let (before, now) = (period(first.word("previous_period")), period(table.period(first)));
    let method = table.method();
    let compared = method.get("comparable_product_count").and_then(serde_json::Value::as_i64);
    let field = "median_market_change_percent";
    let change = |row: &Row| {
        ui::num(row.number(field).map(|value| {
            let sign = if value.is_sign_positive() { "+" } else { "" };
            format!("{sign}{} %", dec(value, 1))
        }))
    };
    html! {
        p.muted {
            "Los seis productos que más subieron y los seis que más bajaron entre " (before) " y " (now)
            @if let Some(compared) = compared { ", entre " (compared) " comparables" }
            ". Es la mediana de los cambios en las mismas plazas. No es un precio de hoy ni un índice oficial."
        }
        (ui::table([
            Column::new("Producto"),
            Column::new("Grupo"),
            Column::num("Cambio en el mes"),
            Column::num(field_name(WHOLESALE, "comparable_markets")),
        ])
        .label("Alimentos en las plazas mayoristas")
        .rows(rows.iter().map(|row| {
            vec![
                cell(row.word("product")),
                cell(group(row.word("group"))),
                change(row),
                ui::num(row.number("comparable_markets").map(|value| dec(value, 0))),
            ]
        })))
    }
}

/// `TUBERCULOS, RAICES Y PLATANOS` with the accents its source leaves out.
fn group(name: &str) -> String {
    match name {
        "TUBERCULOS, RAICES Y PLATANOS" => "Tubérculos, raíces y plátanos".into(),
        name => sentence(name),
    }
}

//! The figures that sum up a place. Each table describes one place only, because the DANE does
//! not publish everything for every level and a figure of the country is not one of a town.

use traza_web::{
    Html, html,
    ui::{self, Column, cell},
};

use crate::{
    dane::{self, CITY_PRICES, POPULATION, PRICES_NOW, Table, VALUE_ADDED, WORK},
    estimates::{self, Published},
    measures::{self, INDICATORS, Reading, dated, estimate, latest},
    places::{Level, Place},
    questions,
};

const INTERNET: &str = "dane-ecv-2025-internet-bv16";
const SPENDING: &str = "dane-enph-2016-2017-monthly-expenditure-f17";

/// One line of a summary.
pub struct Fact {
    name: String,
    value: Option<String>,
    when: String,
    /// Position among the departments with the figure, and how many they are.
    position: Option<(usize, usize)>,
}

impl Fact {
    fn new(name: &str, table: &str, reading: Option<Reading>) -> Self {
        let when = reading.as_ref().map(|reading| dated(table, &reading.period));
        Self {
            name: name.into(),
            value: reading.map(|reading| reading.text()),
            when: when.unwrap_or_default(),
            position: None,
        }
    }

    /// A figure of today. The DANE stopped publishing some series years ago, and their last
    /// value says nothing about now.
    fn current(name: &str, table: &'static Table, reading: Option<Reading>) -> Self {
        let last = table.periods(None).pop();
        match reading {
            Some(reading) if last.is_some_and(|last| last != reading.period) => Self {
                when: format!("Publicado hasta {}", measures::period(&reading.period)),
                ..Self::new(name, table.id, None)
            },
            reading => Self::new(name, table.id, reading),
        }
    }

    fn survey(name: String, row: &Published) -> Self {
        Self {
            name,
            value: Some(estimate(&row.unit, row.value())),
            when: measures::survey_period(&row.period),
            position: None,
        }
    }
}

/// Everything published for a department.
pub fn department(place: &Place) -> Vec<Fact> {
    let fact = |indicator: &measures::Indicator| Fact {
        position: indicator.position(place),
        ..Fact::new(indicator.name, indicator.table, indicator.of(place))
    };
    INDICATORS.iter().map(fact).collect()
}

/// What is published for a municipality by itself. Bogotá has the figures of a department too.
pub fn municipality(place: &Place) -> Vec<Fact> {
    let mut facts = match place.is_bogota() {
        true => department(place.department()),
        false => vec![Fact::new("Población", POPULATION, None)],
    };
    let mut add = |id: &str, field: &str, name: &str| {
        if let Some(table) = dane::table(id) {
            facts.push(Fact::current(name, table, latest(table, place, field)));
        }
    };
    add(VALUE_ADDED, "current_price_cop_billions", "Tamaño de la economía (valor agregado)");
    if !place.is_bogota() {
        let share = "department_value_added_share_percent";
        add(VALUE_ADDED, share, measures::field_name(VALUE_ADDED, share));
    }
    add(CITY_PRICES, "monthly_variation_percent", "Cambio de precios en el mes");
    facts
}

/// Figures of the 2021 survey of Bogotá and its surroundings for a municipality.
pub fn surveyed(place: &Place) -> Vec<Fact> {
    let of_place = |row: &&Published| {
        let domain = row.geography.label.split(" — ").next().unwrap_or_default();
        row.family == "Multipurpose"
            && match place.department().code {
                "11" => domain.starts_with("Bogotá"),
                "25" => place.level == Level::Municipality && domain == place.name,
                _ => false,
            }
    };
    let named = |row: &Published| match questions::place(&row.geography.label).split_once(", ") {
        Some((_, area)) => format!("{}, {area}", row.label),
        None => row.label.to_string(),
    };
    let rows = estimates::all().iter().filter(of_place);
    rows.map(|row| Fact::survey(named(row), row)).collect()
}

/// What is only published for the whole country, with the figures of surveys while they are open.
pub fn national(surveys: bool) -> Vec<Fact> {
    let mut facts = Vec::new();
    let figures = [(WORK, "unemployment_rate_percent"), (PRICES_NOW, "annual_variation_percent")];
    for (id, field) in figures {
        if let Some(table) = dane::table(id) {
            let rows = table.national();
            let reading = rows.last().and_then(|row| measures::read(table, row, field));
            facts.push(Fact::new(measures::field_name(id, field), id, reading));
        }
    }
    for (id, name) in [(INTERNET, "Hogares con internet"), (SPENDING, "Gasto mensual de un hogar")]
    {
        if let Some(row) = estimates::get(id).filter(|_| surveys) {
            facts.push(Fact::survey(name.into(), row));
        }
    }
    facts
}

/// The table of one place, with the position only where departments can be put in order.
pub fn table(name: &str, facts: Vec<Fact>) -> Html {
    let ranked = facts.iter().any(|fact| fact.position.is_some());
    let mut columns = vec![Column::new("Dato"), Column::num("Valor")];
    if ranked {
        columns.push(Column::num("Puesto"));
    }
    columns.push(Column::fit("Cuándo"));
    let rows = facts.into_iter().map(|fact| {
        let mut row = vec![cell(fact.name), ui::num(fact.value)];
        if ranked {
            row.push(cell(html! {
                @if let Some((at, of)) = fact.position { (at) " de " (of) }
            }));
        }
        row.push(cell(fact.when));
        row
    });
    html! { (ui::table(columns).label(name).rows(rows)) }
}

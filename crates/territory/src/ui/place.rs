//! One department or municipality: who lives there, what its economy is made of and what
//! changed, with the place and period each figure describes.

use http::HeaderMap;
use rust_decimal::Decimal;
use traza_kit::fmt;
use traza_source::capability;
use traza_web::{
    Caller, Html, Out, Page, Path, Response, Routes, Topic,
    axum::response::IntoResponse as _,
    follow, html, redirect,
    ui::{
        self, Column, cell,
        chart::{Chart, Series},
    },
};

use super::{chosen, closed, facts, map, origins, page, pick, surveys_open};
use crate::{
    address,
    dane::{
        self, ACTIVITY, BUSINESSES, CAPITAL_PRICES, CITY_PRICES, GDP, POPULATION, POVERTY, PRICES,
        PRICES_NOW, Table, VALUE_ADDED, WORK,
    },
    measures::{self, Indicator, Reading, latest, reading, series, unit_words, writer, written},
    places::{Level, Place},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/markets/{code}", place)
}

async fn place(caller: Caller, headers: HeaderMap, Path(code): Path<String>) -> Out<Response> {
    caller.require("geography:read")?;
    let place = chosen(&code)?;
    if code != place.code {
        return Ok(redirect(place.href()));
    }
    let paused = closed(&caller, capability::PROFILES);
    let open = paused.is_none();
    let surveys = surveys_open(&caller);
    let page = match (paused, place.level) {
        (Some(why), _) => without_figures(&caller, place, &why),
        (None, Level::Department) => department(place, surveys),
        _ => municipality(place, surveys),
    };
    let keeps = open && (caller.can("case:create") || caller.can("case:write"));
    let page = page.actions(html! {
        (money(&caller, place))
        (ui::btn(&address("/markets/comparar", &[("lugar", place.code)]), "Comparar con otro lugar"))
        @if keeps {
            (ui::btn(&address("/markets/guardar", &[("lugar", place.code)]), "Guardar en un caso"))
        }
    });
    let opened = if place.is_bogota() { place.department() } else { place };
    Ok(pick::remember(page.into_response(), &headers, opened))
}

/// What its government does with its money, and the way to hear about it.
fn money(caller: &Caller, place: &Place) -> Html {
    html! {
        (ui::btn(&spending(place), "En qué gasta su dinero"))
        (follow(caller, &Topic { kind: "place", key: place.code, title: &place.name }))
    }
}

/// Where a place is and what can still be asked about it.
fn without_figures(caller: &Caller, place: &'static Place, why: &Html) -> Page {
    let department = place.department();
    let page = page(place.name.as_str());
    let page = match place.level {
        Level::Department => page,
        _ => page.crumb(department.href(), department.name.as_str()),
    };
    let page = page.actions(money(caller, place));
    page.origin(ui::Origin::new(map::CREDIT)).body(html! {
        div.split {
            div.stack { (why) }
            aside.stack { (map::locator(place)) (next(place)) }
        }
    })
}

fn department(place: &'static Place, surveys: bool) -> Page {
    let municipalities = ranked_municipalities(place);
    let people = Indicator::get("poblacion").and_then(|indicator| indicator.of(place));
    let mut facts = facts::department(place);
    if surveys {
        facts.extend(facts::surveyed(place));
    }
    page(place.name.as_str())
        .lead(html! {
            @if place.is_bogota() { "Capital del país, municipio y departamento a la vez." }
            @else {
                "Departamento de "
                (fmt::count(municipalities.len() as i64, "municipio", "municipios")) "."
            }
            @if let Some(people) = people {
                " El DANE proyecta " (people.text()) " habitantes para " (people.period) "."
            }
        })
        .origins(origins(&[
            GDP, ACTIVITY, POPULATION, BUSINESSES, POVERTY, CAPITAL_PRICES, WORK, PRICES_NOW,
        ]))
        .origin(ui::Origin::new(map::CREDIT))
        .body(html! {
            div.split {
                div.stack style="gap:2.5rem" {
                    section {
                        h2 { "Lo esencial" }
                        (facts::table("Lo esencial", facts))
                        (rank_note())
                    }
                    section { h2 { "De qué vive" } (activities(place)) }
                    section {
                        h2 { "Qué ha cambiado" }
                        div.cols style="--col:22rem" { (growth(place)) (population(place)) (poverty(place)) (prices(place)) }
                    }
                    (country(place, surveys))
                    @if municipalities.len() > 1 {
                        section id="municipios" {
                            h2 { "Sus municipios" }
                            (ui::more(
                                &format!("Ver los {} municipios por tamaño de su economía", municipalities.len()),
                                municipality_table(&municipalities),
                            ))
                        }
                    }
                }
                aside.stack {
                    (map::locator(place))
                    @if municipalities.len() > 1 { (largest(&municipalities)) }
                    (next(place))
                }
            }
        })
}

fn municipality(place: &'static Place, surveys: bool) -> Page {
    let department = place.department();
    let share = dane::table(VALUE_ADDED)
        .and_then(|table| latest(table, place, "department_value_added_share_percent"));
    let mut facts = facts::municipality(place);
    if surveys {
        facts.extend(facts::surveyed(place));
    }
    let siblings = ranked_municipalities(department);
    page(place.name.as_str())
        .crumb(department.href(), department.name.as_str())
        .lead(html! {
            @if place.is_bogota() {
                "Capital del país, municipio y departamento a la vez. "
                a href=(department.href()) { "Ver qué actividades la mueven y cómo cambia su población" }
            } @else {
                "Municipio de " (department.name) "."
                @if let Some(share) = share {
                    " Produjo el " (share.text()) " del valor agregado del departamento en " (share.period) "."
                }
            }
        })
        .origins(origins(&[
            VALUE_ADDED, CITY_PRICES, GDP, POPULATION, BUSINESSES, POVERTY, WORK, PRICES_NOW,
        ]))
        .origin(ui::Origin::new(map::CREDIT))
        .body(html! {
            div.split {
                div.stack style="gap:2.5rem" {
                    section {
                        h2 { "Lo esencial" }
                        (facts::table("Lo esencial", facts))
                        @if place.is_bogota() { (rank_note()) }
                        @else {
                            p.muted {
                                "Los datos del DANE que trae Traza dan la población, la pobreza y las unidades "
                                "económicas por departamento. No las reparte entre municipios."
                            }
                        }
                    }
                    section {
                        h2 { "De qué vive y qué ha cambiado" }
                        (sectors(place))
                        div.cols style="--col:22rem" { (value_added(place)) (prices(place)) }
                    }
                    @if !place.is_bogota() {
                        section {
                            h2 { "Su departamento" }
                            p.muted {
                                "Estas cifras son de todo " a href=(department.href()) { (department.name) }
                                ", no solo de " (place.name) ", que es uno de sus municipios."
                            }
                            (facts::table("Su departamento", facts::department(department)))
                            (rank_note())
                        }
                    }
                    (country(place, surveys))
                }
                aside.stack {
                    (map::locator(place))
                    @if siblings.len() > 1 { (largest(&siblings)) }
                    (next(place))
                }
            }
        })
}

fn rank_note() -> Html {
    html! {
        p.muted {
            "Puesto es la posición entre los departamentos que tienen el dato, de mayor a menor."
        }
    }
}

/// Work, prices, connection and spending, which are only published for the whole country.
fn country(place: &Place, surveys: bool) -> Html {
    html! {
        section {
            h2 { "Todo el país" }
            p.muted {
                "Traza solo tiene estas cifras para Colombia completa. No dicen cómo es "
                (place.short()) " en particular."
            }
            (facts::table("Todo el país", facts::national(surveys)))
            p { a href="/markets/colombia" { "Ver trabajo, precios y gasto en Colombia" } }
        }
    }
}

/// Each activity's part of the economy, from more to less.
fn activities(place: &Place) -> Html {
    let Some(table) = dane::table(ACTIVITY) else { return html! {} };
    let Some(period) = table.periods(None).pop() else { return html! {} };
    let rows = table.rows(place, None);
    let mut parts: Vec<_> = rows
        .iter()
        .filter(|row| table.period(row) == period)
        .filter_map(|row| Some((row, measures::read(table, row, "department_gdp_share_percent")?)))
        .collect();
    parts.sort_by_key(|(_, share)| std::cmp::Reverse(share.value));
    let most = parts.first().map_or(1.0, |(_, share)| share.amount());
    let name = |row: &dane::Row| measures::activity(row.word("activity_code")).to_owned();
    let bars: Vec<_> = parts
        .iter()
        .map(|(row, share)| (name(row), None, share.amount() / most * 100.0, share.text()))
        .collect();
    let text = |row: &dane::Row, field: &str| {
        ui::num(measures::read(table, row, field).map(|reading| reading.text()))
    };
    let details = ui::table([
        Column::new("Actividad"),
        Column::num("Valor agregado"),
        Column::num("Parte del PIB"),
        Column::num("Crecimiento"),
    ])
    .label("Montos y crecimiento por actividad")
    .rows(parts.iter().map(|(row, _)| {
        vec![
            cell(name(row)),
            text(row, "current_price_cop_billions"),
            text(row, "department_gdp_share_percent"),
            text(row, "annual_real_growth_percent"),
        ]
    }));
    html! {
        p.muted {
            "Parte del PIB que aporta cada actividad en " (measures::dated(ACTIVITY, &period))
            ". El resto son impuestos menos subsidios."
        }
        (ui::figure_list(&bars))
        (ui::more("Ver montos y crecimiento", details))
    }
}

fn growth(place: &Place) -> Html {
    let Some(table) = dane::table(GDP) else { return html! {} };
    let field = "annual_real_growth_percent";
    let periods = table.periods(None);
    let values = series(table, place, field, &periods);
    let known = values.iter().position(Option::is_some).unwrap_or_default();
    Chart {
        title: "Crecimiento de la economía",
        note: "Cambio de la producción frente al año anterior, sin el alza de precios. 2024 es provisional y 2025 preliminar.",
        axis: "Año",
        format: &writer("percent_real_growth"),
    }
    .columns(&periods[known..], &values[known..])
}

fn population(place: &Place) -> Html {
    let Some(table) = dane::table(POPULATION) else { return html! {} };
    // Both parts are projected until 2045 and the total until 2050.
    let periods: Vec<String> =
        table.periods(None).into_iter().filter(|period| period.as_str() <= "2045").collect();
    let line = |name: &str, field: &str| Series {
        name: name.into(),
        values: series(table, place, field, &periods),
    };
    Chart {
        title: "Población proyectada",
        note: "Habitantes que calcula el DANE. Rural reúne centros poblados y zona dispersa.",
        axis: "Año",
        format: &writer("projected_people"),
    }
    .lines(
        &periods,
        &[
            line("Total", "total_population"),
            line("Cabeceras", "urban_population"),
            line("Rural", "rural_population"),
        ],
    )
}

fn poverty(place: &Place) -> Html {
    let Some(table) = dane::table(POVERTY) else { return html! {} };
    let periods = table.periods(None);
    let line = |name: &str, field: &str| Series {
        name: name.into(),
        values: series(table, place, field, &periods),
    };
    let lines = [
        line("Pobreza", "monetary_poverty_percent"),
        line("Pobreza extrema", "extreme_poverty_percent"),
    ];
    if lines[0].values.iter().all(Option::is_none) {
        let reason = format!(
            "El DANE no publica esta cifra para {}. La mide en 23 departamentos y Bogotá.",
            place.short()
        );
        return undrawn("Pobreza monetaria", &reason);
    }
    Chart {
        title: "Pobreza monetaria",
        note: "Porcentaje de la población cuyo ingreso no alcanza la línea de pobreza.",
        axis: "Año",
        format: &writer("percent_population"),
    }
    .lines(&periods, &lines)
}

/// Monthly prices of the city beside those of the country, which the same table publishes.
fn prices(place: &Place) -> Html {
    const MONTHS: usize = 24;
    let id = if place.level == Level::Department { CAPITAL_PRICES } else { CITY_PRICES };
    let (Some(table), Some(country)) = (dane::table(id), dane::table(PRICES)) else {
        return html! {};
    };
    let rows = table.rows(place, None);
    let Some(last) = rows.last() else { return html! {} };
    let city = match last.word("municipality_code") {
        "" => place.name.as_str(),
        code => crate::places::name(code).unwrap_or(&place.name),
    };
    let title = format!("Precios en {city}");
    let all = table.periods(None);
    let periods = &all[all.len().saturating_sub(MONTHS)..];
    if !periods.iter().any(|period| period == table.period(last)) {
        let end = measures::period(table.period(last));
        let reason = format!(
            "Las cifras del DANE para {city} llegan hasta {end}. No dicen cómo cambian hoy los precios."
        );
        return undrawn(&title, &reason);
    }
    let field = "monthly_variation_percent";
    let lines = [
        Series { name: city.into(), values: series(table, place, field, periods) },
        Series { name: "Colombia".into(), values: series(country, place, field, periods) },
    ];
    let labels: Vec<String> = periods.iter().map(|text| measures::period(text)).collect();
    Chart {
        title: &title,
        note: if id == CAPITAL_PRICES && !place.is_bogota() {
            "Cambio del costo de vida cada mes. Es de la ciudad capital, no de todo el departamento."
        } else {
            "Cambio del costo de vida cada mes. Los meses no se suman."
        },
        axis: "Mes",
        format: &writer("percent_month_over_month"),
    }
    .lines(&labels, &lines)
}

/// Why a chart is missing, in the place where it would be.
fn undrawn(title: &str, reason: &str) -> Html {
    html! {
        figure.chart {
            figcaption { b { (title) } span { (reason) } }
        }
    }
}

/// Primary, secondary and tertiary activities of a municipality, from more to less.
fn sectors(place: &Place) -> Html {
    const KINDS: [(&str, &str); 3] = [
        ("Primarias, agro y minería", "primary_activity_cop_billions"),
        ("Secundarias, industria y construcción", "secondary_activity_cop_billions"),
        ("Terciarias, comercio y servicios", "tertiary_activity_cop_billions"),
    ];
    let Some(table) = dane::table(VALUE_ADDED) else { return html! {} };
    let parts: Option<Vec<_>> =
        KINDS.iter().map(|(name, field)| Some((*name, latest(table, place, field)?))).collect();
    let Some(mut parts) = parts else { return html! {} };
    let total: Decimal = parts.iter().map(|(_, reading)| reading.value).sum();
    if total <= Decimal::ZERO {
        return html! {};
    }
    parts.sort_by_key(|part| std::cmp::Reverse(part.1.value));
    let most = parts[0].1.amount();
    let bars: Vec<_> = parts
        .iter()
        .map(|(name, reading)| {
            let share = written("percent_share", reading.value / total * Decimal::ONE_HUNDRED);
            let text = format!("{}, {share}", reading.text());
            ((*name).to_owned(), None, reading.amount() / most * 100.0, text)
        })
        .collect();
    html! {
        p.muted { "Valor agregado por tipo de actividad en " (measures::dated(VALUE_ADDED, &parts[0].1.period)) "." }
        (ui::figure_list(&bars))
    }
}

fn value_added(place: &Place) -> Html {
    let Some(table) = dane::table(VALUE_ADDED) else { return html! {} };
    let field = "current_price_cop_billions";
    let periods = table.periods(None);
    let values = series(table, place, field, &periods);
    let unit = "COP_1e9_current_prices";
    let note =
        format!("{}, así que incluye el alza de precios. 2024 es provisional.", unit_words(unit));
    Chart { title: "Tamaño de la economía", note: &note, axis: "Año", format: &writer(unit) }
        .columns(&periods, &values)
}

/// Municipalities of a department by the size of their economy.
fn ranked_municipalities(place: &'static Place) -> Vec<Ranked> {
    let Some(table) = dane::table(VALUE_ADDED) else { return Vec::new() };
    let Some(period) = table.periods(None).pop() else { return Vec::new() };
    let mut rows: Vec<Ranked> =
        place.municipalities().map(|place| Ranked::read(table, place, &period)).collect();
    rows.sort_by(|a, b| {
        let value = |row: &Ranked| row.size.as_ref().map(|reading| reading.value);
        value(b).cmp(&value(a))
    });
    rows
}

struct Ranked {
    place: &'static Place,
    size: Option<Reading>,
    share: Option<Reading>,
}

impl Ranked {
    fn read(table: &'static Table, place: &'static Place, period: &str) -> Self {
        Self {
            place,
            size: reading(table, place, "current_price_cop_billions", period),
            share: reading(table, place, "department_value_added_share_percent", period),
        }
    }
}

fn municipality_table(rows: &[Ranked]) -> Html {
    let period = rows.iter().find_map(|row| Some(row.size.as_ref()?.period.clone()));
    let when = period.map(|period| measures::dated(VALUE_ADDED, &period)).unwrap_or_default();
    html! {
        (ui::table([
            Column::new("Municipio"),
            Column::num(format!("Valor agregado, {when}")),
            Column::num("Parte del departamento"),
        ])
        .label("Sus municipios")
        .rows(rows.iter().map(|row| {
            vec![
                cell(html! { a href=(row.place.href()) { (row.place.name) } }),
                ui::num(row.size.as_ref().map(Reading::text)),
                ui::num(row.share.as_ref().map(Reading::text)),
            ]
        })))
    }
}

/// The municipalities that weigh most, for the margin of the page.
fn largest(rows: &[Ranked]) -> Html {
    let most = rows.iter().find_map(|row| Some(row.share.as_ref()?.amount())).unwrap_or(1.0);
    let bars: Vec<_> = rows
        .iter()
        .take(6)
        .filter_map(|row| {
            let share = row.share.as_ref()?;
            let link = Some(row.place.href());
            Some((row.place.name.clone(), link, share.amount() / most * 100.0, share.text()))
        })
        .collect();
    html! {
        section {
            h3 { "Dónde se concentra su economía" }
            div style="--col:7rem" { (ui::figure_list(&bars)) }
        }
    }
}

/// The accounts of its government, which are another part of Traza.
fn spending(place: &Place) -> String {
    format!("{}/dinero", place.href())
}

fn next(place: &Place) -> Html {
    let department = place.department();
    html! {
        section {
            h3 { "Para seguir" }
            ul role="list" .stack.tight {
                li { a href=(address("/markets/sectores", &[("departamento", department.code)])) {
                    "Compras, cultivos y turismo en " (department.short())
                } }
                li { a href="/markets/consumo" { "Qué hacen y en qué gastan los hogares" } }
                li { a href="/markets/colombia" { "Trabajo y precios en Colombia" } }
            }
        }
    }
}

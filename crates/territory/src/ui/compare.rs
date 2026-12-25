//! Two to four places of the same kind side by side, always in the same period and unit. What
//! cannot be compared is named with its reason instead of being left out in silence.

use http::HeaderMap;
use rust_decimal::Decimal;
use serde::Deserialize;
use traza_kit::{Result, Str, text::together, unchecked};
use traza_source::capability;
use traza_web::{
    Caller, Html, Out, Page, Query, Routes, html,
    ui::{
        self, Cell, Column, cell,
        chart::{Chart, Series},
    },
};

use super::{
    chosen, closed, origins, page,
    pick::{Picker, recent},
    subtraction,
};
use crate::{
    dane::{self, ACTIVITY, BUSINESSES, CITY_PRICES, GDP, POPULATION, POVERTY, VALUE_ADDED},
    measures::{self, INDICATORS, Reading, dated, difference, reading, scaled, series},
    places::{self, BOGOTA, Level, Place},
};

/// Most places one page can show without becoming a wall of numbers.
pub const MAX_PLACES: usize = 4;

pub(super) fn routes() -> Routes {
    Routes::new().page("/markets/comparar", compare)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    #[serde(default)]
    lugar: Vec<String>,
    #[serde(default)]
    q: Str<0, 120>,
}
unchecked!(Wanted);

/// Places that can be put side by side, and those of the address that cannot join them.
pub struct Group {
    pub places: Vec<&'static Place>,
    pub left_out: Vec<&'static Place>,
}

impl Group {
    /// The first place decides whether departments or municipalities are compared.
    pub fn new(codes: &[String]) -> Result<Self> {
        let places = codes.iter().map(|code| chosen(code)).collect::<Result<Vec<_>>>()?;
        let level = decided(&places);
        let mut group = Self { places: Vec::new(), left_out: Vec::new() };
        for place in places {
            let place = match level {
                Some(level) if place.is_bogota() => at(level).unwrap_or(place),
                _ => place,
            };
            let known = group.places.iter().chain(&group.left_out).any(|p| p.code == place.code);
            if !known {
                let fits = group.fits(place);
                if fits { &mut group.places } else { &mut group.left_out }.push(place);
            }
        }
        Ok(group)
    }

    fn fits(&self, place: &Place) -> bool {
        self.places.len() < MAX_PLACES
            && decided(&self.places).is_none_or(|level| level == place.level)
            && !self
                .places
                .iter()
                .any(|known| known.code == place.code || known.is_bogota() && place.is_bogota())
    }

    fn level(&self) -> Level {
        self.places.first().map_or(Level::Department, |place| place.level)
    }

    fn names(&self) -> String {
        together(&self.places.iter().map(|place| place.short().to_owned()).collect::<Vec<_>>(), "y")
    }

    /// Whether every place belongs to the same department.
    fn neighbours(&self) -> bool {
        self.places.windows(2).all(|pair| pair[0].department().code == pair[1].department().code)
    }
}

/// Bogotá as a department or as a municipality, so it can be put beside both.
fn at(level: Level) -> Option<&'static Place> {
    let city = places::get(BOGOTA)?;
    if level == Level::Department { Some(city) } else { city.municipalities().next() }
}

/// What kind of places are compared, as soon as one of them can only be of one kind.
fn decided(places: &[&'static Place]) -> Option<Level> {
    places.iter().find(|place| !place.is_bogota()).map(|place| place.level)
}

/// An address with one `lugar` for each place.
pub fn with_places<'a>(path: &str, places: impl IntoIterator<Item = &'a Place>) -> String {
    let pairs: Vec<(&str, &str)> = places.into_iter().map(|place| ("lugar", place.code)).collect();
    crate::address(path, &pairs)
}

async fn compare(caller: Caller, headers: HeaderMap, Query(q): Query<Wanted>) -> Out<Page> {
    caller.require("geography:read")?;
    let group = Group::new(&q.lugar)?;
    let enough = group.places.len() > 1;
    let paused = if enough { closed(&caller, capability::PROFILES) } else { None };
    let title = if enough { group.names() } else { "Comparar lugares".into() };
    let tables: &[&str] = match group.level() {
        Level::Department => &[POPULATION, GDP, ACTIVITY, BUSINESSES, POVERTY],
        _ => &[VALUE_ADDED, CITY_PRICES],
    };
    let shown = enough && paused.is_none();
    let keeps = shown && (caller.can("case:create") || caller.can("case:write"));
    let save = with_places("/markets/guardar", group.places.iter().copied());
    let page = page(title)
        .lead(if enough {
            "Todas las cifras de una fila son del mismo año y la misma unidad."
        } else {
            "Pon lado a lado de dos a cuatro departamentos, o de dos a cuatro municipios."
        })
        .actions(html! { @if keeps { (ui::btn(&save, "Guardar la comparación en un caso")) } })
        .body(html! {
            (choose(&group, &q.q, &headers))
            @if let Some(why) = &paused { (why) }
            @if shown {
                (side_by_side(&group))
                @if group.level() == Level::Department { (activities(&group)) }
                (over_time(&group))
                (apart(&group))
            }
        });
    Ok(if shown { page.origins(origins(tables)) } else { page })
}

/// The chosen places, each with a way out, and the line that adds another.
fn choose(group: &Group, typed: &str, headers: &HeaderMap) -> Html {
    let added = |place: &Place| {
        let places = group.places.iter().copied().chain(std::iter::once(place));
        with_places("/markets/comparar", places)
    };
    let picker = Picker {
        action: "/markets/comparar",
        label: match decided(&group.places) {
            None => "Departamento o municipio",
            Some(Level::Department) => "Agrega otro departamento",
            Some(_) => "Agrega otro municipio",
        },
        typed,
        chosen: &group.places,
        recent: recent(headers),
        fits: &|place| group.fits(place),
        link: &added,
    };
    html! {
        div.stack.tight {
            @if !group.places.is_empty() {
                ul.chips aria-label="Lugares elegidos" {
                    @for place in &group.places {
                        @let others = group.places.iter().copied().filter(|other| other.code != place.code);
                        li {
                            a.chip href=(with_places("/markets/comparar", others))
                                aria-label={ "Quitar " (place.full()) } {
                                (place.full())
                                svg width="10" height="10" viewBox="0 0 14 14" fill="none" stroke="currentColor"
                                    stroke-width="2" aria-hidden="true" { path d="m1 1 12 12M13 1 1 13" {} }
                            }
                        }
                    }
                }
            }
            @for place in &group.left_out { (cannot_join(group, place)) }
            @if group.places.len() < MAX_PLACES { (picker.draw()) }
            @else { p.muted { "Ya hay cuatro lugares. Quita uno para agregar otro." } }
        }
    }
}

fn cannot_join(group: &Group, place: &Place) -> Html {
    let department = place.department();
    let same_kind = group.level() == place.level;
    html! {
        p.muted {
            (place.full())
            @if same_kind { " no se agregó porque ya hay cuatro lugares." }
            @else if group.level() == Level::Department {
                " es un municipio y aquí comparas departamentos."
                @if group.fits(department) {
                    " "
                    a href=(with_places("/markets/comparar", group.places.iter().copied().chain([department]))) {
                        "Agregar su departamento, " (department.name)
                    }
                }
            } @else { " es un departamento y aquí comparas municipios." }
        }
    }
}

/// One figure for every place.
struct Line {
    name: String,
    unit: &'static str,
    values: Vec<Option<Reading>>,
    when: String,
    /// Why the figures of this row are not subtracted.
    apart: Option<&'static str>,
}

impl Line {
    fn read(group: &Group, id: &str, field: &str, name: &str, period: &str) -> Option<Self> {
        let table = dane::table(id)?;
        let value = |place: &&'static Place| reading(table, place, field, period);
        Some(Self {
            name: name.into(),
            unit: table.measure(field).map_or("", |measure| measure.unit.as_str()),
            values: group.places.iter().map(value).collect(),
            when: dated(id, period),
            apart: None,
        })
    }

    fn difference(&self) -> Cell {
        let subtracted = match self.values.as_slice() {
            [Some(first), Some(second)] => first.value.checked_sub(second.value),
            _ => None,
        };
        cell(match (self.apart, subtracted) {
            (Some(reason), _) => html! { span.muted { (reason) } },
            (None, Some(value)) => html! { (difference(self.unit, value)) },
            (None, None) => html! { span.muted { "Falta un dato" } },
        })
    }
}

fn lines(group: &Group) -> Vec<Line> {
    if group.level() == Level::Department {
        let line = |indicator: &measures::Indicator| {
            let period = indicator.period();
            Line::read(group, indicator.table, indicator.field, indicator.name, &period)
        };
        return INDICATORS.iter().filter_map(line).collect();
    }
    let latest = |id: &str| dane::table(id).and_then(|table| table.periods(None).pop());
    let mut lines = Vec::new();
    if let Some(period) = latest(VALUE_ADDED) {
        let fields = [
            ("current_price_cop_billions", "Tamaño de la economía (valor agregado)"),
            ("primary_activity_cop_billions", "Agro y minería"),
            ("secondary_activity_cop_billions", "Industria y construcción"),
            ("tertiary_activity_cop_billions", "Comercio y servicios"),
            ("department_value_added_share_percent", "Parte del valor agregado de su departamento"),
        ];
        for (field, name) in fields {
            let line = Line::read(group, VALUE_ADDED, field, name, &period);
            let share = field == "department_value_added_share_percent";
            let apart =
                (share && !group.neighbours()).then_some("Son partes de departamentos distintos");
            lines.extend(line.map(|line| Line { apart, ..line }));
        }
    }
    if let Some(period) = latest(CITY_PRICES) {
        let name = "Cambio de precios en el mes";
        let line = Line::read(group, CITY_PRICES, "monthly_variation_percent", name, &period);
        lines.extend(line.filter(|line| line.values.iter().any(Option::is_some)));
    }
    lines
}

fn side_by_side(group: &Group) -> Html {
    let pair = match group.places.as_slice() {
        [first, second] => Some((first.short(), second.short())),
        _ => None,
    };
    let mut columns = vec![Column::new("Dato")];
    columns.extend(group.places.iter().map(|place| Column::num(place.short())));
    columns.extend(pair.iter().map(|_| Column::num("Diferencia")));
    columns.push(Column::fit("Cuándo"));
    let rows = lines(group).into_iter().map(|line| {
        let mut row = vec![cell(line.name.as_str())];
        row.extend(line.values.iter().map(|value| ui::num(value.as_ref().map(Reading::text))));
        if pair.is_some() {
            row.push(line.difference());
        }
        row.push(cell(line.when.as_str()));
        row
    });
    html! {
        section {
            h2 { "Lado a lado" }
            (ui::table(columns).label("Lado a lado").rows(rows))
            @if let Some((first, second)) = pair {
                p.muted { (subtraction(first, second)) }
            }
        }
    }
}

/// What each economy is made of, as parts of its own GDP.
fn activities(group: &Group) -> Html {
    let Some(table) = dane::table(ACTIVITY) else { return html! {} };
    let Some(period) = table.periods(None).pop() else { return html! {} };
    let field = "department_gdp_share_percent";
    let sides: Vec<Vec<dane::Row>> = group
        .places
        .iter()
        .map(|place| {
            let rows = table.rows(place, None).into_iter();
            rows.filter(|row| table.period(row) == period).collect()
        })
        .collect();
    let share = |rows: &[dane::Row], code: &str| {
        rows.iter().find(|row| row.word("activity_code") == code)?.number(field)
    };
    let mut parts: Vec<(&'static str, Vec<Option<Decimal>>)> = table
        .dimensions(None)
        .iter()
        .map(|(code, _)| {
            (measures::activity(code), sides.iter().map(|rows| share(rows, code)).collect())
        })
        .collect();
    let spread = |values: &[Option<Decimal>]| {
        let known = || values.iter().flatten().copied();
        known().max().zip(known().min()).map(|(most, least)| most - least).unwrap_or_default()
    };
    parts.sort_by_key(|(_, values)| std::cmp::Reverse(values.iter().flatten().max().copied()));
    let widest = parts.iter().max_by_key(|(_, values)| spread(values));
    let columns = std::iter::once(Column::new("Actividad"))
        .chain(group.places.iter().map(|place| Column::num(place.short())));
    let percent =
        |value: &Option<Decimal>| ui::num(value.map(|v| measures::bare("percent_share", v)));
    html! {
        section {
            h2 { "De qué vive cada uno" }
            p.muted {
                "Parte de su propio PIB que aporta cada actividad en " (dated(ACTIVITY, &period)) "."
                @if let Some((name, _)) = widest { " Donde más se diferencian es en " (name.to_lowercase()) "." }
            }
            (ui::table(columns).label("De qué vive cada uno").rows(parts.iter().map(|(name, values)| {
                std::iter::once(cell(*name)).chain(values.iter().map(percent)).collect()
            })))
        }
    }
}

/// One line for each place on a shared scale.
fn chart(group: &Group, id: &str, field: &str, title: &str, note: &str, until: &str) -> Html {
    let Some(table) = dane::table(id) else { return html! {} };
    let unit = table.measure(field).map_or("", |measure| measure.unit.as_str());
    let periods: Vec<String> =
        table.periods(None).into_iter().filter(|period| period.as_str() <= until).collect();
    let lines: Vec<Series> = group
        .places
        .iter()
        .map(|place| Series {
            name: place.short().into(),
            values: series(table, place, field, &periods),
        })
        .collect();
    if lines.iter().filter(|line| line.values.iter().any(Option::is_some)).count() < 2 {
        return html! {};
    }
    let (scale, write) = scaled(unit);
    let note = scale.map_or_else(|| note.to_owned(), |scale| format!("{scale}. {note}"));
    Chart { title, note: &note, axis: "Año", format: &write }.lines(&periods, &lines)
}

fn over_time(group: &Group) -> Html {
    const END: &str = "9999";
    html! {
        section {
            h2 { "Qué ha cambiado" }
            div.cols style="--col:26rem" {
                @if group.level() == Level::Department {
                    (chart(group, GDP, "current_price_per_capita_cop", "PIB por habitante",
                        "A precios de cada año, así que incluye el alza de precios.", END))
                    (chart(group, POPULATION, "total_population", "Población",
                        "Proyecciones del DANE.", "2045"))
                    (chart(group, POVERTY, "monetary_poverty_percent", "Pobreza monetaria",
                        "Porcentaje de la población cuyo ingreso no alcanza la línea de pobreza.", END))
                    (chart(group, GDP, "annual_real_growth_percent", "Crecimiento de la economía",
                        "Frente al año anterior, sin el alza de precios. 2025 es preliminar.", END))
                } @else {
                    (chart(group, VALUE_ADDED, "current_price_cop_billions", "Tamaño de la economía",
                        "Valor agregado en miles de millones de pesos de cada año.", END))
                }
            }
        }
    }
}

/// What the page does not compare, and why.
fn apart(group: &Group) -> Html {
    let missing: Vec<String> = lines(group)
        .iter()
        .filter_map(|line| {
            let without: Vec<String> = group
                .places
                .iter()
                .zip(&line.values)
                .filter(|(_, value)| value.is_none())
                .map(|(place, _)| place.short().to_owned())
                .collect();
            (!without.is_empty()).then(|| {
                format!(
                    "{}. El DANE no publica esta cifra para {}.",
                    line.name,
                    together(&without, "y")
                )
            })
        })
        .collect();
    html! {
        section {
            h2 { "Lo que no se puede comparar" }
            ul {
                @for text in &missing { li { (text) } }
                @if group.level() == Level::Department {
                    li { "Precios. Se miden en ciudades, y los de una capital no son los de su departamento." }
                } @else {
                    li { "Población, pobreza y unidades económicas. Traza las tiene por departamento, no por municipio." }
                    @if !group.neighbours() {
                        li { "La parte del departamento. Cada una se calcula sobre un departamento distinto." }
                    }
                }
                li {
                    "Desempleo, internet en los hogares y gasto. Son "
                    a href="/markets/colombia" { "cifras de todo el país" }
                    ", iguales para cualquier lugar."
                }
            }
        }
    }
}

//! The page before a comparison of places goes into a case: what will be kept, for which years,
//! and the case that keeps it.

use serde::Deserialize;
use traza_kit::{
    Digest, Error, Identifier, List, Result, Str, Text, choice, text::together, unchecked,
};
use traza_source::capability;
use traza_web::{
    Caller, Html, Out, Page, Query, Routes, html, options,
    ui::{self, Choice, Tone},
};

use super::{
    compare::Group,
    keep::{self, Asked},
    notice, origins, page,
};
use crate::{
    brief::places::{self, GroupSelection, Request, Selection},
    dane::{self, ACTIVITY, BUSINESSES, GDP, POPULATION, POVERTY, Scope, Table, VALUE_ADDED},
    measures,
    places::{Level, Place},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/markets/guardar", review)
}

choice! {
    /// How much of each series goes to the case.
    #[derive(Default)]
    enum Span {
        Latest = "ultimo" => "Solo el último dato",
        #[default]
        Five = "cinco" => "Los últimos cinco años",
        All = "todo" => "Toda la serie",
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    #[serde(default)]
    lugar: Vec<String>,
    #[serde(default)]
    tema: Vec<String>,
    #[serde(default)]
    periodo: Span,
    /// Present once the person has touched the options, so no topic at all means none.
    #[serde(default)]
    elegido: bool,
}
unchecked!(Wanted);

async fn review(caller: Caller, Query(q): Query<Wanted>) -> Out<Page> {
    caller.require("geography:read")?;
    capability::require(&caller.app, capability::PROFILES)?;
    if !keep::allowed(&caller) {
        caller.require(crate::brief::ADD)?;
    }
    let group = Group::new(&q.lugar)?;
    let Some(first) = group.places.first() else {
        return Ok(page("Guardar cifras de un lugar").body(ui::empty(
            "Elige primero un lugar",
            "Abre un departamento o un municipio, o compara varios, y guarda desde ahí.",
            ui::main_btn("/markets", "Buscar un lugar"),
        )));
    };
    let offered: Vec<&'static Table> =
        dane::release().tables.iter().filter(|table| table.serves(first.level)).collect();
    let chosen: Vec<&'static Table> =
        offered
            .iter()
            .copied()
            .filter(|table| {
                if q.elegido { q.tema.iter().any(|id| *id == table.id) } else { usual(table.id) }
            })
            .collect();
    let names: Vec<String> = group.places.iter().map(|place| place.short().to_owned()).collect();
    let title = together(&names, "y");
    let tables: Vec<&str> = chosen.iter().map(|table| table.id).collect();
    Ok(page("Guardar en un caso")
        .lead(html! {
            "El caso guarda las cifras de " strong { (title) }
            " tal como las ves aquí, aunque el DANE publique otras después."
            (keep::way_down())
        })
        .origins(origins(&tables))
        .body(html! {
            div.split {
                div.stack {
                    (options(&group, &offered, &tables, q.periodo))
                    div id="cifras" .stack { (figures(&caller, &group, &chosen, q.periodo)) }
                }
                (keep::forms(&caller, &title)?)
            }
        }))
}

/// What most people look at first in a place.
fn usual(table: &str) -> bool {
    [GDP, ACTIVITY, POPULATION, POVERTY, BUSINESSES, VALUE_ADDED].contains(&table)
}

fn options(group: &Group, offered: &[&'static Table], chosen: &[&str], span: Span) -> Html {
    let choices = |national: bool| -> Vec<Choice> {
        let tables = offered.iter().filter(|table| (table.scope() == Scope::National) == national);
        tables.map(|table| Choice::new(table.id, measures::topic(table.id))).collect()
    };
    html! {
        (ui::swap_form("/markets/guardar", "#cifras", html! {
            div.stack {
                @for place in &group.places { (ui::hidden("lugar", place.code)) }
                (ui::hidden("elegido", true))
                div.cols style="--col:13rem" {
                    (ui::multi("tema", "Qué guardar de cada lugar", &choices(false), chosen))
                    (ui::multi("tema", "Contexto de todo el país", &choices(true), chosen))
                    (ui::radios("periodo", "Cuántos años", &options!(Span), span.as_str()))
                }
                noscript { button.btn type="submit" { "Ver las cifras" } }
            }
        }))
    }
}

/// The figures exactly as the case will show them.
fn figures(caller: &Caller, group: &Group, chosen: &[&'static Table], span: Span) -> Html {
    let shown = asked(group, chosen, span)
        .and_then(|asked| Ok((keep::read(caller, &asked)?, keep::request(&asked)?)));
    let (shown, request) = match shown {
        Ok(shown) => shown,
        Err(problem) => {
            return notice(Tone::Warn, "Todavía no se puede guardar.", problem.message());
        }
    };
    let several = shown.len() > 1;
    html! {
        (request)
        @if several {
            p.muted {
                "Se guardan como " (shown.len()) " comparaciones de " (group.places[0].short())
                " con cada uno de los demás."
            }
        }
        @for (one, other) in shown.iter().zip(&group.places[usize::from(group.places.len() > 1)..]) {
            section {
                h2 {
                    @if several { (group.places[0].short()) " y " (other.short()) }
                    @else { "Las cifras que se guardan" }
                }
                (one.drawing)
            }
        }
    }
}

/// One request for each pair. The whole country goes only once.
fn asked(group: &Group, chosen: &[&'static Table], span: Span) -> Result<Vec<Asked>> {
    if chosen.is_empty() {
        return Err(Error::validation(None, "KEEP_TOPIC_REQUIRED"));
    }
    let first = group.places[0];
    let pairs: Vec<Vec<&'static Place>> = match group.places.as_slice() {
        [only] => vec![vec![*only]],
        [first, others @ ..] => others.iter().map(|other| vec![*first, *other]).collect(),
        [] => Vec::new(),
    };
    let mut asked = Vec::new();
    for pair in pairs {
        let tables = chosen
            .iter()
            .filter(|table| asked.is_empty() || table.scope() != Scope::National)
            .map(|table| selected(table, span))
            .collect::<Result<Vec<_>>>()?;
        if tables.is_empty() {
            break;
        }
        let names: Vec<String> = pair.iter().map(|place| place.short().to_owned()).collect();
        let kind = if first.level == Level::Department { "departamento" } else { "municipio" };
        asked.push(Asked::Places(Request {
            title: Str::clip(format!("{} en cifras del DANE", together(&names, "y"))),
            question: Text::clip(format!("Qué publica el DANE de cada {kind}")),
            selections: List::new(pair.iter().map(|place| side(place)).collect::<Result<_>>()?)
                .map_err(Error::internal)?,
            groups: List::new(tables).map_err(Error::internal)?,
        }));
    }
    Ok(asked)
}

fn side(place: &Place) -> Result<Selection> {
    Ok(Selection {
        label: Str::clip(place.full()),
        geography_id: Identifier::new(place.id()).map_err(Error::internal)?,
        as_of: None,
        catalog_sha256: Digest::new(places::catalog(place, None)?.sha256)
            .map_err(Error::internal)?,
    })
}

/// Every figure of a table, for the years of `span`.
fn selected(table: &'static Table, span: Span) -> Result<GroupSelection> {
    let fields = table.measures.iter().map(|measure| measure.field.clone()).collect();
    let mut dimensions = Vec::new();
    if table.dimension.is_some() {
        dimensions.extend(table.dimensions(None).into_iter().map(|(value, _)| value));
    }
    Ok(GroupSelection {
        projection_id: Identifier::new(table.id).map_err(Error::internal)?,
        fields: bounded(fields)?,
        periods: bounded(periods(table, span))?,
        dimensions: bounded(dimensions)?,
    })
}

/// Texts of the release within the bounds of a request.
fn bounded<const MIN: usize, const LONG: usize, const MAX: usize>(
    texts: Vec<String>,
) -> Result<List<Str<MIN, LONG>, MAX>> {
    let texts: Result<Vec<_>, _> = texts.into_iter().map(Str::new).collect();
    List::new(texts.map_err(Error::internal)?).map_err(Error::internal)
}

/// Periods to keep. Projections stop at the current year unless the whole series is asked for.
fn periods(table: &'static Table, span: Span) -> Vec<String> {
    let mut periods = table.periods(None);
    if span == Span::All {
        return periods;
    }
    if table.id == POPULATION {
        let now = measures::this_year();
        periods.retain(|period| *period <= now);
    }
    let year = |period: &str| period.get(..4).and_then(|year| year.parse::<i32>().ok());
    let Some(last) = periods.last().cloned() else { return periods };
    let since = year(&last).unwrap_or_default() - 4;
    match span {
        Span::Latest => vec![last],
        _ => {
            periods.retain(|period| year(period).unwrap_or_default() >= since);
            periods
        }
    }
}

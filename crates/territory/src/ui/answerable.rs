//! Which part of a market question public data answers, by who buys. What looks useful and is
//! not has its own place, because that is where people go wrong.

use std::cmp::Reverse;

use rust_decimal::{Decimal, prelude::ToPrimitive as _};
use serde::Deserialize;
use traza_kit::{Error, Result, Str, fmt, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Query, Routes, html,
    ui::{self, Item, Mark, Origin, cell},
};

use super::{origins, page, sectors::Topic};
use crate::{
    address,
    answers::{self, Activity, Buyer, Cell, Evidence, Route, Scheme, Status},
    dane::{self, ACTIVITY},
    measures, places, recipes,
};

const PATH: &str = "/markets/respuestas";
/// Activities offered for some words.
const FOUND: usize = 12;
/// Departments named for an activity.
const TOP: usize = 5;
/// Where the names and codes of the activities come from.
const ACTIVITIES: &str =
    "https://www.dane.gov.co/files/sen/nomenclatura/ciiu/CIIU_Rev_4_AC2022.pdf";

pub(super) fn routes() -> Routes {
    Routes::new().page(PATH, answerable)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    comprador: Option<Buyer>,
    #[serde(default)]
    q: Str<0, 120>,
    /// Class of the official classification of activities.
    actividad: Option<Str<4, 4>>,
}
unchecked!(Wanted);

async fn answerable(caller: Caller, Query(q): Query<Wanted>) -> Out<Page> {
    caller.require("entity:read")?;
    let page = page("Qué puedes saber de tu mercado").lead(
        "Qué parte de tu pregunta responden los datos públicos y qué tendrás que averiguar por tu \
         cuenta.",
    );
    let Some(buyer) = q.comprador else {
        let link = |buyer: &Buyer| {
            Item::new(address(PATH, &[("comprador", buyer.as_str())]), buyer.label())
                .body(verdict(*buyer))
        };
        return Ok(page.body(html! {
            section { h2 { "¿A quién le vendes?" } (ui::items(Buyer::ALL.iter().map(link))) }
        }));
    };
    let options: Vec<_> =
        Buyer::ALL.iter().map(|buyer| (Some(buyer.as_str()), buyer.label().to_owned())).collect();
    let cells = answers::channel(buyer).map_or(&[][..], |channel| &channel.cells);
    let useless = |cell: &&Cell| matches!(cell.status, Status::NotApplicable | Status::Prohibited);
    let (useless, mut useful): (Vec<&Cell>, Vec<&Cell>) = cells.iter().partition(useless);
    useful.sort_by_key(|cell| cell.status);
    let sector = match buyer {
        Buyer::Companies => Some(sector(&q)?),
        _ => None,
    };
    let page = match (&sector, &q.actividad) {
        (Some(_), Some(_)) => page
            .origin(Origin::new("DANE, CIIU Rev. 4 adaptada para Colombia").href(ACTIVITIES))
            .origins(origins(&[ACTIVITY])),
        _ => page,
    };
    Ok(page.body(html! {
        div.stack style="gap:2.5rem" {
            // Nobody carries the activity of a company over to another kind of buyer.
            ul.chips {
                @for (value, label) in &options {
                    li {
                        a.chip href=(address(PATH, &[("comprador", value.unwrap_or_default())]))
                            aria-current=[(*value == Some(buyer.as_str())).then_some("true")] { (label) }
                    }
                }
            }
            section {
                h2 { (verdict(buyer)) }
                (ui::table(["Lo que quieres saber", "Lo que hay", "Dónde mirar"])
                    .label("Qué responden los datos públicos")
                    .rows(useful.iter().map(|cell| line(buyer, cell))))
            }
            @if let Some(sector) = sector { (sector) }
            section {
                h2 { "Datos que parecen servir y no sirven" }
                ul { @for cell in useless { li { (plain(buyer, cell.evidence_class)) } } }
            }
            p.muted {
                "Cada fila mide algo distinto. Nunca se suman para decir cuánta demanda hay."
            }
        }
    }))
}

fn verdict(buyer: Buyer) -> &'static str {
    match buyer {
        Buyer::State => "Hay buenos datos. Sus compras quedan registradas en SECOP II.",
        Buyer::Households => {
            "Hay estimaciones de encuestas del DANE para algunos temas. Nadie publica las ventas."
        }
        Buyer::Companies => {
            "Casi no hay datos. Ninguna fuente pública muestra qué compran las empresas privadas."
        }
    }
}

fn line(buyer: Buyer, found: &Cell) -> Vec<ui::Cell> {
    let mark = match found.status {
        Status::Answerable => Mark::Full,
        Status::Context | Status::Scenario => Mark::Half,
        _ => Mark::Open,
    };
    vec![
        cell(html! { strong { (found.evidence_class.label()) } }),
        cell(html! {
            div {
                (ui::mark(mark, found.status.label()))
                small { (plain(buyer, found.evidence_class)) }
            }
        }),
        cell(html! {
            @if found.routes.is_empty() { span.muted { "En tus propios registros" } }
            @else {
                ul role="list" .stack style="gap:.25rem" {
                    @for route in &found.routes {
                        li { a href=(way(*route, &found.survey_families)) { (route.label()) } }
                    }
                }
            }
        }),
    ]
}

/// The page that answers.
fn way(route: Route, families: &[String]) -> String {
    match route {
        Route::Purchases => "/customers".into(),
        Route::Consumers => match families {
            [only] => address("/markets/consumo", &[("familia", only)]),
            _ => "/markets/consumo".into(),
        },
        Route::Places => "/markets".into(),
        Route::Sectors => "/markets/sectores".into(),
        Route::Company => "/screening".into(),
        Route::Scenarios => "/scenarios".into(),
    }
}

/// What the reviewed statement means for a person. The statement itself is in the operation.
fn plain(buyer: Buyer, evidence: Evidence) -> &'static str {
    use Buyer::{Companies, Households, State};
    match (evidence, buyer) {
        (Evidence::Purchases, State) => {
            "SECOP II guarda planes de compra, procesos y contratos con su entidad, su año y su \
             valor. No tiene todo el gasto público."
        }
        (Evidence::Purchases, Households) => {
            "Las compras del Estado. No dicen qué compran los hogares."
        }
        (Evidence::Purchases, Companies) => {
            "Las compras del Estado. SECOP II no registra lo que compran las empresas privadas."
        }
        (Evidence::Incidence, State) => {
            "Las encuestas del DANE. Preguntan a hogares y personas, no a entidades."
        }
        (Evidence::Incidence, Households) => {
            "Cuántas personas leen, viajan, van a eventos, tienen mascotas o usan internet, con \
             su margen de error."
        }
        (Evidence::Incidence, Companies) => {
            "Un solo dato, los micronegocios de 24 ciudades que tienen computador, portátil o \
             tableta. No describe a empresas más grandes."
        }
        (Evidence::Spending, State) => {
            "Las encuestas de gasto. Son de hogares y de viajeros, no de entidades."
        }
        (Evidence::Spending, Households) => {
            "El gasto mensual de los hogares en 2016 y 2017, y el gasto diario de quienes \
             viajaron a comienzos de 2026. No son ventas de hoy."
        }
        (Evidence::Spending, Companies) => {
            "Las encuestas de gasto. Son de hogares y de viajeros, no de empresas."
        }
        (Evidence::Context, State) => {
            "Población y economía del lugar donde está la entidad. No son su presupuesto."
        }
        (Evidence::Context, Households) => {
            "Población, economía, uso del tiempo y vivienda. Dan una idea del tamaño, no de lo que \
             la gente compra."
        }
        (Evidence::Context, Companies) => {
            "El peso de cada sector en el departamento y cuántas unidades económicas hay. También \
             puedes buscar una empresa por su nombre o su NIT."
        }
        (Evidence::Activity, State) => {
            "Las cosechas y el registro de turismo. No dicen qué compran las entidades."
        }
        (Evidence::Activity, Households) => {
            "Las cosechas y el registro de turismo. Describen a quien produce o atiende, no a los \
             hogares."
        }
        (Evidence::Activity, Companies) => {
            "Solo en turismo y agricultura. Cuántos prestadores se registran y cuánto se cosecha, \
             no qué compran."
        }
        (Evidence::Measured, State) => "Traza no conoce tus ventas ni las de tu competencia.",
        (Evidence::Measured, Households) => {
            "Ninguna fuente pública muestra las ventas de las tiendas ni las compras de cada hogar."
        }
        (Evidence::Measured, Companies) => {
            "Ninguna fuente pública muestra las compras ni las ventas de una empresa privada."
        }
        (Evidence::Scenario, _) => {
            "Un cálculo con tus propios supuestos. Sirve para ver qué tan sensible es una idea, no \
             para predecir."
        }
    }
}

/// The part for one activity: choosing it and what is known about it.
fn sector(q: &Wanted) -> Result<Html> {
    let industry = answers::industry();
    let chosen = q.actividad.as_deref().map(|code| {
        let path = industry.path(code);
        if path.is_empty() {
            return Err(Error::missing(
                "ACTIVITY_NOT_FOUND",
                "Ese código no es de una actividad del CIIU.",
            ));
        }
        Ok(path)
    });
    let known = match chosen.transpose()? {
        Some(path) => activity(&path),
        None if q.q.trim().is_empty() => html! {},
        None => found(&q.q),
    };
    Ok(html! {
        section {
            h2 { "A qué se dedican esas empresas" }
            (ui::swap_form(PATH, "#sector", html! {
                (ui::hidden("comprador", Buyer::Companies))
                div.filters {
                    div.wide {
                        (ui::search("q", "Actividad o código CIIU").value(&q.q).max(120)
                            .placeholder("panadería, 5511, transporte de carga"))
                    }
                    noscript { button.btn type="submit" { "Buscar" } }
                }
            }))
            div id="sector" { (known) }
        }
    })
}

fn found(query: &str) -> Html {
    let found = answers::industry().search(query, FOUND);
    if found.is_empty() {
        return html! {
            p {
                "Ninguna actividad tiene esas palabras. Prueba con una sola palabra o con el código "
                "de cuatro números que aparece en el RUT."
            }
        };
    }
    let link = |found: &&Activity| {
        let pairs = [("comprador", Buyer::Companies.as_str()), ("actividad", &found.code)];
        Item::new(address(PATH, &pairs), measures::sentence(&found.label))
            .meta(format!("Código {}", found.code))
    };
    ui::items(found.iter().map(link))
}

fn activity(path: &[&Activity]) -> Html {
    let class = path[0];
    let matches = answers::industry().matches(&class.code);
    let group = matches.iter().find(|found| found.target_scheme == Scheme::Gdp);
    let topic = matches
        .iter()
        .filter(|found| found.selects_pack)
        .find_map(|found| Topic::of(recipes::recipe(&found.target_code)?));
    html! {
        div.stack {
            h3 { (measures::sentence(&class.label)) }
            p.muted { "Código " (class.code) " del CIIU, dentro de " (path.last().map_or("", |top| &top.label)) "." }
            @if let Some(group) = group { (weight(&group.target_code)) }
            @else { p { "El DANE no publica cuánto pesa esta actividad en cada departamento." } }
            @if let Some(topic) = topic {
                p {
                    "Para este sector sí hay una fuente con más detalle. "
                    a href=(address("/markets/sectores", &[("tema", topic.as_str())])) { (topic.label()) }
                }
            }
        }
    }
}

/// Where the group of the activity weighs the most in the economy.
fn weight(code: &str) -> Html {
    let name = measures::activity(code);
    let Some((period, shares)) = shares(code) else { return html! {} };
    let most = shares.first().map_or(Decimal::ONE, |(_, share)| *share).max(Decimal::ONE);
    let bars: Vec<_> = shares
        .iter()
        .take(TOP)
        .map(|(place, share)| {
            let length = (share / most).to_f64().unwrap_or_default() * 100.0;
            (place.name.clone(), Some(place.href()), length, format!("{} %", fmt::dec(*share, 1)))
        })
        .collect();
    html! {
        section {
            p {
                "En las cuentas del DANE entra en «" (name) "», junto con otras actividades. Estos son los "
                "departamentos donde ese grupo aporta la mayor parte del PIB, en "
                (measures::dated(ACTIVITY, &period)) "."
            }
            (ui::figure_list(&bars))
        }
    }
}

type Shares = Vec<(&'static places::Place, Decimal)>;

/// Part of the GDP of every department that an activity gives, from more to less.
fn shares(code: &str) -> Option<(String, Shares)> {
    let table = dane::table(ACTIVITY)?;
    let period = table.periods(None).pop()?;
    let mut shares: Shares = places::departments()
        .filter_map(|place| {
            let rows = table.rows(place, None);
            let own = rows
                .iter()
                .find(|row| table.period(row) == period && row.word("activity_code") == code)?;
            Some((place, own.number("department_gdp_share_percent")?))
        })
        .collect();
    shares.sort_by_key(|(_, share)| Reverse(*share));
    Some((period, shares))
}

//! Every municipality, or every department, by what it committed and paid until the same month.

use std::collections::BTreeMap;

use rust_decimal::{Decimal, prelude::ToPrimitive};
use serde::Deserialize;
use traza_access::plan::{self, Product};
use traza_kit::{Error, Result, Str, choice, fmt, nit, text::fold, unchecked};
use traza_market::{
    files as sheets,
    parts::{MAIN, explained, page_of, sorting, sourced, unread, within},
};
use traza_net::Evidence;
use traza_reports::tabular::Format;
use traza_territory::{
    map::{self, Area, Fill, bounds, shade, shaded},
    places::{self, Level, Place},
};
use traza_web::{
    Caller, Html, Out, Page, Query, Req, Response, Routes,
    axum::response::IntoResponse as _,
    html, redirect,
    ui::{self, Origin, Tab, chart::RAMP},
};

use super::{Row as Line, closed, files, legend, method, moments, money, page as new, percent};
use crate::{
    bodies::Registry,
    body,
    money::Amounts,
    nation::{self, Moment, Row},
    period::Cut,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/markets/dinero", page)
        .page("/markets/dinero/archivo", file)
        .page("/markets/dinero/entidades", with_nit)
}

choice! {
    enum Order {
        Most = "monto" => "Más dinero",
        Paid = "pagado" => "Más pagado",
        Unpaid = "pendiente" => "Menos pagado",
        Name = "nombre" => "Nombre",
    }
}

choice! {
    #[derive(Default)]
    enum Kind {
        #[default]
        Municipalities = "municipios" => "Municipios",
        Departments = "departamentos" => "Departamentos",
    }
}

impl Kind {
    const fn level(self) -> Level {
        match self {
            Self::Municipalities => Level::Municipality,
            Self::Departments => Level::Department,
        }
    }
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Asked {
    nivel: Kind,
    q: Str<0, 120>,
    dep: Option<Str<1, 2>>,
    anio: Option<i32>,
    corte: Option<u32>,
    orden: Option<Order>,
    pagina: Option<usize>,
    formato: Option<Format>,
}
unchecked!(Asked);

struct Found {
    moments: Vec<Moment>,
    /// The one in view.
    cut: Cut,
    bodies: usize,
    rows: Vec<Row>,
    evidence: Vec<Evidence>,
}

async fn read(caller: &Caller, asked: &Asked) -> Result<Option<Found>> {
    let (app, level) = (caller.app.clone(), asked.nivel.level());
    let (year, month) = (asked.anio, asked.corte);
    within(MAIN, async move {
        let (moments, first) = nation::moments(&app, level).await?;
        let wanted = |moment: &&Moment| {
            Some(moment.cut.year) == year && month.is_none_or(|month| month == moment.cut.month)
        };
        let chosen = moments.iter().rev().find(wanted).or_else(|| nation::usual(&moments));
        let Some(moment) = chosen.cloned() else { return Ok(None) };
        let (rows, second) = nation::totals(&app, level, &moment).await?;
        let (cut, bodies) = (moment.cut, rows.len());
        Ok(Some(Found { moments, cut, bodies, rows, evidence: vec![first, second] }))
    })
    .await
}

async fn page(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    caller.require("geography:read")?;
    let page = new("Cuánto dinero público se mueve y cuánto ya se pagó");
    if !plan::opens(&caller, Product::Place) {
        return Ok(page
            .lead("Lo que cada municipio y cada departamento comprometió y pagó, según la Contraloría.")
            .body(html! {
                (finder(&asked))
                (closed("La comparación entre municipios viene con un plan"))
            }));
    }
    let found = match read(&caller, &asked).await {
        Ok(Some(found)) => found,
        Ok(None) => return Ok(page.body(nothing())),
        Err(error) => {
            return Ok(page.body(unread(&error, "las cuentas que publica la Contraloría")));
        }
    };
    let page = page.lead(summary(&asked, &found));
    let country = asked.dep.is_none() && asked.q.is_empty();
    let body = html! {
        (levels())
        (moments(found.cut, found.moments.iter().map(|moment| moment.cut)))
        (form(&asked))
        @if country {
            div.split { (list(&asked, &found)) aside { (drawing(&asked, &found.rows)) } }
        } @else { (list(&asked, &found)) }
        (ui::more("Cómo se cuenta", method()))
    };
    let page = sourced(page, caller.get(), &found.evidence, body);
    Ok(page.origin(Origin::new(map::CREDIT)))
}

async fn file(caller: Caller, Query(asked): Query<Asked>) -> Out<Response> {
    caller.require("geography:read")?;
    caller.read(|tx| plan::product(tx, Product::Place))?;
    let found = read(&caller, &asked).await.map_err(explained)?.ok_or_else(|| {
        Error::missing("SPENDING_NOT_FOUND", "La Contraloría no publica cuentas de ese momento.")
    })?;
    let sheet = files::places(found.cut, chosen(&asked, &found.rows));
    let name = format!("dinero-publico-{}-{}-{:02}", asked.nivel, found.cut.year, found.cut.month);
    Ok(sheets::send(&caller, asked.formato, &name, sheet, &found.evidence)?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Numbered {
    nit: Str<1, 40>,
}
unchecked!(Numbered);

/// Leads from the tax number of a buyer to its accounts.
async fn with_nit(caller: Caller, Query(asked): Query<Numbered>) -> Out<Response> {
    caller.require("geography:read")?;
    let page = || new("Cuentas de una entidad").crumb("/markets/dinero", "Dinero público");
    let app = caller.app.clone();
    let registry = match within(MAIN, async move { Registry::read(&app).await }).await {
        Ok(registry) => registry,
        Err(error) => {
            let what = "la lista de entidades de la Contaduría";
            return Ok(page().body(unread(&error, what)).into_response());
        }
    };
    let number = nit::company(&asked.nit);
    if let Some(body) = number.as_deref().and_then(|number| registry.with_nit(number)) {
        return Ok(redirect(body.href()));
    }
    let shown = number.as_deref().map_or_else(|| asked.nit.to_string(), nit::display);
    let body = ui::empty(
        "Esta entidad no reporta sus cuentas por separado",
        html! { "El NIT " (shown) " no está entre las entidades que reportan a la Contaduría. Su dinero puede ir en las cuentas de su municipio o de su departamento." },
        ui::small_btn("/markets/dinero", "Buscar un municipio"),
    );
    Ok(sourced(page(), caller.get(), [&registry.evidence], body).into_response())
}

fn nothing() -> Html {
    ui::empty(
        "No hay cuentas publicadas",
        "La Contraloría no ha publicado reportes que Traza pueda leer.",
        ui::small_btn("/markets", "Volver a Territorio"),
    )
}

/// All of them together.
fn summary(asked: &Asked, found: &Found) -> String {
    let all: Amounts = found.rows.iter().map(|row| row.amounts).sum();
    let (one, many) = match asked.nivel {
        Kind::Municipalities => ("municipio", "municipios"),
        Kind::Departments => ("departamento", "departamentos"),
    };
    let done = all.done().map(|done| format!(" y ya pagaron el {}", percent(done)));
    format!(
        "{} comprometieron {} {}{}.",
        fmt::count(found.bodies as u64, one, many),
        fmt::cop_short(all.committed),
        found.cut.span(),
        done.unwrap_or_default()
    )
}

fn levels() -> Html {
    let Some(req) = Req::current() else { return html! {} };
    let tab = |kind: Kind| {
        let value = (kind != Kind::default()).then_some(kind.as_str());
        Tab::new(req.with_param("nivel", value), kind.label())
    };
    ui::tabs("De quién", &[tab(Kind::Municipalities), tab(Kind::Departments)])
}

/// Without a plan the page still leads to the accounts of one place.
fn finder(asked: &Asked) -> Html {
    let found = places::find(&asked.q, 8);
    html! {
        (form(asked))
        @if !asked.q.is_empty() {
            @if found.is_empty() { p { "Ningún municipio ni departamento se llama así." } }
            @else {
                ul role="list" .stack.tight {
                    @for place in found { li { a href=(body::href(place)) { (place.full()) } } }
                }
            }
        }
    }
}

fn form(asked: &Asked) -> Html {
    html! {
        form.filters method="get" action="/markets/dinero" role="search" aria-label="Lugares" {
            @if asked.nivel != Kind::default() { (ui::hidden("nivel", asked.nivel)) }
            (ui::search("q", "Municipio o departamento").value(&asked.q).max(120).placeholder("Sonsón, Rionegro"))
            @if asked.nivel == Kind::Municipalities {
                (ui::select("dep", "Departamento", ui::choices(departments()))
                    .optional().placeholder("Todo el país").maybe(asked.dep.as_ref()))
            }
            @if let Some(year) = asked.anio { (ui::hidden("anio", year)) }
            @if let Some(month) = asked.corte { (ui::hidden("corte", month)) }
            @if let Some(order) = asked.orden { (ui::hidden("orden", order)) }
            div { button.btn type="submit" { "Buscar" } }
        }
    }
}

fn departments() -> Vec<(&'static str, &'static str)> {
    let mut all: Vec<_> = places::departments().map(|place| (place.code, place.short())).collect();
    all.sort_by_key(|(_, name)| fold(name));
    all
}

/// The rows that the address asks for, in its order.
fn chosen<'a>(asked: &Asked, rows: &'a [Row]) -> Vec<&'a Row> {
    let words: Vec<String> = fold(&asked.q).split_whitespace().map(str::to_owned).collect();
    let fits = |row: &&Row| {
        let name = fold(&row.place.full());
        words.iter().all(|word| name.contains(word.as_str()))
            && asked.dep.as_deref().is_none_or(|code| row.place.code.starts_with(code))
    };
    let mut found: Vec<&Row> = rows.iter().filter(fits).collect();
    let done = |row: &&Row| row.amounts.done().unwrap_or_default();
    match asked.orden.unwrap_or(Order::Most) {
        Order::Most => {}
        Order::Paid => found.sort_by_key(|row| std::cmp::Reverse(done(row))),
        Order::Unpaid => found.sort_by_key(done),
        Order::Name => found.sort_by_key(|row| fold(&row.place.name)),
    }
    found
}

fn list(asked: &Asked, found: &Found) -> Html {
    let rows = chosen(asked, &found.rows);
    if rows.is_empty() {
        return ui::empty(
            "Ningún lugar con esas palabras reportó",
            html! { "Aquí están los que reportaron sus gastos " (found.cut.span()) "." },
            ui::small_btn("/markets/dinero", "Ver todos"),
        );
    }
    let (shown, page, pages) = page_of(&rows, asked.pagina);
    let lines: Vec<Line> = shown
        .iter()
        .map(|row| {
            let department = row.place.department();
            let note = (row.place.level == Level::Municipality && !row.place.is_bogota())
                .then(|| department.name.clone());
            let name = if row.place.level == Level::Department {
                row.place.short()
            } else {
                &row.place.name
            };
            let href = format!(
                "{}?anio={}&corte={}",
                body::href(row.place),
                found.cut.year,
                found.cut.month
            );
            Line::new(name, row.amounts).href(href).note(note)
        })
        .collect();
    let (one, many) = ("lugar", "lugares");
    html! {
        section id="lista" {
            div.row.between {
                h2 data-say { (fmt::count(rows.len() as u64, one, many)) }
                (sorting(asked.orden.unwrap_or(Order::Most), Order::ALL, Order::label))
            }
            (legend())
            (money("Lugar", "Lugares por el dinero que comprometieron", &lines))
            (sheets::under(rows.len(), page, pages))
        }
    }
}

/// The departments by the part of the money that is already paid.
fn drawing(asked: &Asked, rows: &[Row]) -> Html {
    let mut sums: BTreeMap<&'static str, (&'static Place, Amounts)> = BTreeMap::new();
    for row in rows {
        let department = row.place.department();
        let sum = sums.entry(department.code).or_insert((department, Amounts::default()));
        sum.1 += row.amounts;
    }
    let share = |amounts: &Amounts| amounts.done().and_then(|done| done.round().to_f64());
    let figures: Vec<f64> = sums.values().filter_map(|(_, amounts)| share(amounts)).collect();
    if figures.len() < 2 {
        return html! {};
    }
    let bounds = bounds(&figures);
    let areas: Vec<Area> = places::departments()
        .map(|place| {
            let known = sums.get(place.code).and_then(|(_, amounts)| share(amounts));
            Area {
                code: place.code,
                href: Some(match asked.nivel {
                    Kind::Municipalities => format!("/markets/dinero?dep={}", place.code),
                    Kind::Departments => body::href(place),
                }),
                tip: known.map_or_else(
                    || format!("Sin reportes|{}", place.short()),
                    |share| format!("{} pagado|{}", percent(whole(share)), place.short()),
                ),
                fill: known.map_or(Fill::Unknown, |share| Fill::Step(shade(&bounds, share))),
            }
        })
        .collect();
    let (title, note) = match asked.nivel {
        Kind::Municipalities => (
            "Parte del dinero que ya pagaron los municipios de cada departamento",
            "Elige un departamento para ver solo sus municipios.",
        ),
        Kind::Departments => (
            "Parte del dinero que ya pagó cada departamento",
            "Es el dinero de la gobernación, sin el de sus municipios.",
        ),
    };
    html! {
        figure.chart aria-label=(title) {
            figcaption { b { (title) } span { (note) } }
            (shaded(&areas))
            div.stack.tight aria-hidden="true" {
                div.scale {
                    @for bound in &bounds {
                        span style=(format!("--c:{}", RAMP[shade(&bounds, *bound)])) { (percent(whole(*bound))) }
                    }
                }
                span.muted {
                    "Cada color empieza en la cifra que lleva debajo."
                    @if figures.len() < areas.len() { " Los departamentos con rayas no tienen reportes." }
                }
            }
        }
    }
}

fn whole(share: f64) -> Decimal {
    Decimal::from_f64_retain(share).unwrap_or_default().round()
}

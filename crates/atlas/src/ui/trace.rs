//! Follows one company through every table that names companies. It counts in the copies this
//! installation has, and for the rest it writes the exact question that finds the same rows.

use rust_decimal::Decimal;
use serde::Deserialize;
use traza_access::plan::{self, Product};
use traza_kit::{Str, fmt, nit, text::fold, unchecked};
use traza_net::{
    Access, Expr, Lake, Select,
    lake::{any, one_of, starts},
};
use traza_web::{
    Caller, Html, Out, Query, html,
    ui::{self, Choice, Column, Origin, Page, Section, Tone, cell},
};

use super::tables_origin;
use crate::{
    atlas::{Atlas, atlas},
    model::Record,
    source::{Column as Published, Kind},
};

const PAGE: usize = 25;
/// Seconds a counted answer stays good. These tables change once a day at most.
const FRESH: u64 = 86_400;

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Ask {
    nit: Option<Str<1, 40>>,
    #[serde(rename = "tema")]
    topic: Option<Str<1, 40>>,
    #[serde(rename = "pagina")]
    page: Option<usize>,
    /// Asks the sources of this page how many rows they have.
    #[serde(rename = "contar")]
    count: Option<Str<1, 4>>,
}
unchecked!(Ask);

/// One table where the company may be.
struct Step {
    table: usize,
    /// Its columns that hold a company number.
    columns: Vec<usize>,
    rows: Rows,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Rows {
    /// Counted in the copy of this installation.
    Stored(u64),
    /// Counted in the source just now, or in an answer that is still good.
    Asked(u64),
    /// The source did not answer.
    Silent,
    Unknown,
}

pub async fn trace(caller: Caller, Query(ask): Query<Ask>) -> Out<Page> {
    caller.read(|tx| plan::product(tx, Product::Everything))?;
    let atlas = atlas()?;
    let tables: Vec<usize> = atlas
        .with_key("nit")
        .iter()
        .copied()
        .filter(|at| !atlas.readings[*at].people)
        .filter(|at| {
            let topic = atlas.readings[*at].record.map(|record| record.topic.id);
            ask.topic.as_deref().is_none_or(|wanted| topic == Some(wanted))
        })
        .collect();
    let lake = caller.app.get::<Lake>();
    let company = ask.nit.as_deref().map(company);
    let body = match &company {
        None => classes(atlas, &tables),
        Some(Err(why)) => ui::note(Tone::Bad, "Revisa el número", html! { p { (why) } }),
        Some(Ok(company)) => {
            let live = lake.net().access() != Access::Off;
            let steps = steps(atlas, lake, &tables, company)?;
            let pages = steps.len().div_ceil(PAGE).max(1);
            let page = ask.page.unwrap_or(1).clamp(1, pages);
            let found = Tally::of(&steps);
            let mut steps: Vec<Step> =
                steps.into_iter().skip((page - 1) * PAGE).take(PAGE).collect();
            if live && ask.count.is_some() {
                ask_sources(atlas, lake, company, &mut steps).await;
            }
            html! {
                (answer(company, tables.len(), &found))
                (offer(live, ask.count.is_some()))
                (listed(atlas, company, &steps))
                (ui::pager_for(page, pages))
            }
        }
    };
    Ok(Page::new("Rastro de una empresa", Section::Atlas)
        .crumb("/sources", "Atlas de fuentes")
        .lead(html! {
            (fmt::int(atlas.with_key("nit").len() as i64))
            " tablas públicas nombran empresas o entidades por su NIT. Escribe uno para saber en cuáles buscarlo."
        })
        .style("atlas.css")
        .body(html! {
            (ui::swap_form("/sources/rastro", "#rastro", html! {
                div.stack {
                    div.search {
                        input type="search" name="nit" value=(ask.nit.as_deref().unwrap_or_default())
                            aria-label="NIT de la empresa o entidad" placeholder="NIT, con o sin dígito de verificación"
                            inputmode="numeric" autocomplete="off" maxlength="40";
                        button.btn.main type="submit" { "Seguir" }
                    }
                    div.stack id="rastro" {
                        div.filters { (topics(atlas, ask.topic.as_deref())) }
                        (body)
                    }
                }
            }))
        })
        .origin(tables_origin())
        .origin(Origin::new("Filas de cada tabla").note(
            "Se cuentan en la copia de esta instalación o en la fuente, y cada fila de la lista dice en cuál",
        )))
}

/// The number of a company or an office, never of a person.
fn company(text: &str) -> Result<String, &'static str> {
    let nit = nit::parse(text)
        .ok_or("Eso no es un NIT. Escribe solo los números, por ejemplo 900123456.")?;
    if nit.base.len() == 9 && nit.base.starts_with(['8', '9']) {
        Ok(nit.base)
    } else {
        Err(
            "Traza solo sigue empresas y entidades. Sus NIT tienen nueve dígitos y empiezan por 8 o 9.",
        )
    }
}

/// Every table with what its copy says, the ones that can answer first.
fn steps(atlas: &Atlas, lake: &Lake, tables: &[usize], company: &str) -> Out<Vec<Step>> {
    let mut steps = Vec::with_capacity(tables.len());
    for at in tables {
        let table = &atlas.tables[*at];
        let columns = atlas.readings[*at].columns.iter().enumerate();
        let columns: Vec<usize> =
            columns.filter(|(_, column)| column.hub() == Some("nit")).map(|(at, _)| at).collect();
        let mut rows = Rows::Unknown;
        if let Some(local) = lake.local(&table.id)? {
            let stored: Vec<&Published> = columns
                .iter()
                .map(|at| &table.cols[*at])
                .filter(|column| {
                    local.manifest.columns.iter().any(|(name, _)| *name == column.field)
                })
                .collect();
            if !stored.is_empty() {
                let question =
                    Select::from(&table.id).count("filas").filter(names(company, &stored));
                let answer = local.select(&question)?;
                let count = answer.first().and_then(|row| row.integer("filas")).unwrap_or(0);
                rows = Rows::Stored(count.unsigned_abs());
            }
        }
        steps.push(Step { table: *at, columns, rows });
    }
    steps.sort_by(|a, b| {
        let rank = |step: &Step| {
            let known = match step.rows {
                Rows::Stored(count) => 2 + u8::from(count > 0),
                _ => 0,
            };
            (known, atlas.entries[step.table].use_of())
        };
        rank(b).partial_cmp(&rank(a)).unwrap_or(std::cmp::Ordering::Equal)
    });
    Ok(steps)
}

/// Rows where any of these columns holds the number, with or without its check digit.
fn names(company: &str, columns: &[&Published]) -> Expr {
    any(columns.iter().map(|column| {
        if column.kind == Kind::Number {
            let plain = company.parse::<Decimal>().unwrap_or_default();
            let digit = nit::check_digit(company).unwrap_or_default();
            one_of(&column.field, [plain, plain * Decimal::TEN + Decimal::from(digit)])
        } else {
            any([starts(&column.field, company), starts(&column.field, &fmt::group(company))])
        }
    }))
}

/// Counts in the sources, a few at a time so that the portal keeps answering.
async fn ask_sources(atlas: &Atlas, lake: &Lake, company: &str, steps: &mut [Step]) {
    for group in steps.chunks_mut(5) {
        let asked = group.iter().map(|step| async {
            if step.rows != Rows::Unknown {
                return step.rows;
            }
            let table = &atlas.tables[step.table];
            let columns: Vec<&Published> = step.columns.iter().map(|at| &table.cols[*at]).collect();
            let question = Select::from(&table.id)
                .count("filas")
                .filter(names(company, &columns))
                .fresh(FRESH)
                .timeout(12);
            match lake.select(&question).await {
                Ok(answer) => {
                    let count = answer.first().and_then(|row| row.integer("filas")).unwrap_or(0);
                    Rows::Asked(count.unsigned_abs())
                }
                Err(_) => Rows::Silent,
            }
        });
        let counted = futures::future::join_all(asked).await;
        for (step, rows) in group.iter_mut().zip(counted) {
            step.rows = rows;
        }
    }
}

struct Tally {
    stored: usize,
    with: usize,
}

impl Tally {
    fn of(steps: &[Step]) -> Self {
        let stored = steps.iter().filter(|step| matches!(step.rows, Rows::Stored(_)));
        let with = steps.iter().filter(|step| matches!(step.rows, Rows::Stored(1..)));
        Self { stored: stored.count(), with: with.count() }
    }
}

fn answer(company: &str, tables: usize, found: &Tally) -> Html {
    html! {
        section.stack.tight {
            h2 aria-live="polite" { "NIT " (nit::display(company)) }
            p {
                "Puede estar en " (fmt::count(tables as i64, "tabla", "tablas")) ". "
                @if found.stored > 0 {
                    @if found.stored == 1 { "Esta instalación tiene copia de una" }
                    @else { "Esta instalación tiene copia de " (fmt::int(found.stored as i64)) }
                    @match found.with {
                        0 => " y no aparece en ninguna.",
                        1 => " y aparece en una.",
                        with => { " y aparece en " (fmt::int(with as i64)) "." }
                    }
                }
                " "
                a href=(format!("/screening?q={company}")) { "Verificar esta empresa" }
            }
        }
    }
}

/// How to know about the tables that are not here.
fn offer(live: bool, asked: bool) -> Html {
    html! {
        @if !live {
            (ui::note(Tone::Info, "", html! {
                p {
                    "Las consultas en vivo están apagadas, así que Traza no les pregunta a las fuentes. El enlace de cada tabla abre sus filas en el portal. "
                    a href="/datos" { "Ver el estado de los datos" }
                }
            }))
        } @else if !asked {
            div.row {
                button.btn type="submit" name="contar" value="si" { "Contar en las tablas de esta página" }
                span.muted { "Son consultas cortas y se guardan por un día." }
            }
        }
    }
}

fn listed(atlas: &Atlas, company: &str, steps: &[Step]) -> Html {
    let rows = steps.iter().map(|step| {
        let (table, entry) = (&atlas.tables[step.table], &atlas.entries[step.table]);
        let columns: Vec<&Published> = step.columns.iter().map(|at| &table.cols[*at]).collect();
        let named = columns.iter().map(|column| column.name.as_str()).collect::<Vec<_>>();
        vec![
            cell(html! {
                a href=(entry.href()) { (entry.title) }
                small { (entry.publisher) }
            }),
            cell(html! {
                (entry.record.map_or("Sin clase", |record| record.label))
                small { (named.join(", ")) }
            }),
            cell(count(step.rows)),
            cell(html! {
                a href=(question(&table.id, company, &columns)) target="_blank" rel="noopener noreferrer" { "Ver en el portal" }
            }),
        ]
    });
    let heads = [
        Column::new("Tabla"),
        Column::new("Clase y columnas"),
        Column::num("Filas"),
        Column::fit("Fuente"),
    ];
    html! { (ui::table(heads).label("Tablas donde puede estar la empresa").rows(rows)) }
}

fn count(rows: Rows) -> Html {
    let said = |count: u64, whence: &str| {
        html! {
            @if count == 0 { span.muted { "No aparece" } } @else { b { (fmt::int(i128::from(count))) } }
            small { (whence) }
        }
    };
    match rows {
        Rows::Stored(count) => said(count, "En la copia"),
        Rows::Asked(count) => said(count, "En la fuente"),
        Rows::Silent => html! { span.muted { "No respondió" } },
        Rows::Unknown => html! { span.muted { "Sin contar" } },
    }
}

/// The address that shows the rows of the company in the portal.
fn question(table: &str, company: &str, columns: &[&Published]) -> String {
    let select = Select::from(table).filter(names(company, columns)).limit(5_000);
    let address = format!("https://www.datos.gov.co/resource/{table}.csv");
    url::Url::parse_with_params(&address, select.soql()).map_or(address, Into::into)
}

/// Where a company leaves a trace, by class of table.
fn classes(atlas: &Atlas, tables: &[usize]) -> Html {
    let mut classes: Vec<(&'static Record, usize)> = Vec::new();
    for record in tables.iter().filter_map(|at| atlas.readings[*at].record) {
        match classes.iter_mut().find(|(other, _)| other.id == record.id) {
            Some((_, count)) => *count += 1,
            None => classes.push((record, 1)),
        }
    }
    classes.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.label.cmp(b.0.label)));
    let most = classes.first().map_or(1, |(_, count)| *count) as f64;
    let rows: Vec<_> = classes
        .iter()
        .take(16)
        .map(|(record, count)| {
            let href = format!("/sources?clase={}&llave=nit", record.id);
            let share = *count as f64 / most * 100.0;
            (record.label.to_owned(), Some(href), share, fmt::int(*count as i64))
        })
        .collect();
    html! {
        section {
            h2 { "Dónde queda el rastro de una empresa" }
            p { "Número de tablas de cada clase que la nombran por su NIT." }
            (ui::figure_list(&rows))
        }
    }
}

fn topics(atlas: &Atlas, now: Option<&str>) -> Html {
    let mut count: Vec<(&str, &str, usize)> = Vec::new();
    for at in atlas.with_key("nit") {
        let reading = &atlas.readings[*at];
        let Some(record) = reading.record.filter(|_| !reading.people) else { continue };
        match count.iter_mut().find(|(id, ..)| *id == record.topic.id) {
            Some((.., count)) => *count += 1,
            None => count.push((record.topic.id, record.topic.label, 1)),
        }
    }
    count.sort_by_cached_key(|(_, label, _)| fold(label));
    let choices = count
        .iter()
        .map(|(id, label, n)| Choice::new(*id, format!("{label} ({})", fmt::int(*n as i64))))
        .collect();
    html! { (ui::select("tema", "Tema", choices).optional().placeholder("Todos").maybe(now)) }
}

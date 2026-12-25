//! One table of the national catalogue: what each row is, what each column means, what it joins
//! with and how it would be brought here.

use traza_kit::{Result, fmt, text::excerpt, time};
use traza_net::{Lake, lake::Select};
use traza_web::{
    Caller, Html, Out, html,
    ui::{self, Column, Line, Page, Section, Tone, cell},
};

use super::{certainty, line, list::rows, outside, tables_origin, told};
use crate::{
    atlas::{Atlas, Entry},
    convert::{Reader, Value},
    model::{Privacy, Role},
    phrase::{form, kept, phrase},
    plan::{Bring, LEAST, Plan},
    relief::short,
    source::{Column as Published, Table},
    table::{Level, Mapped, Place, Reading, Time},
    title::quiet,
};

/// Columns shown before the rest is folded.
const FIRST: usize = 40;
/// Rows of a downloaded copy shown as an example.
const SAMPLE: u32 = 5;
const SAMPLE_COLUMNS: usize = 6;

pub fn page(caller: &Caller, atlas: &Atlas, entry: &Entry, at: usize) -> Out<Page> {
    let (table, reading, plan) = (&atlas.tables[at], &atlas.readings[at], &atlas.plans[at]);
    let sample = sample(caller, table, reading)?;
    let mut page = Page::new(entry.title.clone(), Section::Atlas)
        .crumb("/sources", "Atlas de fuentes")
        .lead(lead(table, reading))
        .actions(html! {
            (outside(&table.link, "Abrir en datos.gov.co", "btn"))
            @if reading.columns.iter().any(|column| column.hub() == Some("nit")) {
                (ui::link_btn("/sources/rastro", "Buscar una empresa en las tablas"))
            }
        })
        .style("atlas.css")
        .body(html! {
            div.split {
                div.stack.sections {
                    @if !table.about.trim().is_empty() {
                        section { h2 { "Lo que dice quien la publica" } (told(&table.about)) }
                    }
                    (columns(table, reading))
                    @if let Some(sample) = sample { (sample) }
                    (joins(atlas, at))
                    (bring(table, reading, plan))
                    (detail(table, reading, plan))
                }
                aside.stack { (facts(table, reading, entry)) }
            }
        })
        .origin(tables_origin());
    if let Some(record) = reading.record {
        page = page
            .crumb(format!("/sources?tema={}", record.topic.id), record.topic.label)
            .crumb(format!("/sources/clase/{}", record.id), record.label);
    }
    Ok(page)
}

fn lead(table: &Table, reading: &Reading) -> Html {
    let changed = table.data_at.as_deref().and_then(|day| day.get(..10)?.parse().ok());
    html! {
        @match reading.record {
            Some(record) => { "Cada fila es " (record.row) ". " }
            None => "Traza todavía no sabe qué es cada fila. ",
        }
        @if table.rows == 0 { "Está publicada sin filas." }
        @else { "Tiene " (rows(table.rows)) @if let Some(day) = changed { " y cambió por última vez el " (time::date(day)) } "." }
    }
}

/// Every column with its meaning.
fn columns(table: &Table, reading: &Reading) -> Html {
    let known =
        |kind: Line| reading.columns.iter().filter(|column| line(column.sure) == kind).count();
    let lines = [Line::Verified, Line::Rule, Line::Inferred, Line::Literal];
    let used: Vec<(Line, usize)> =
        lines.into_iter().map(|kind| (kind, known(kind))).filter(|(_, count)| *count > 0).collect();
    let all: Vec<(&Published, &Mapped)> = table.cols.iter().zip(&reading.columns).collect();
    let (first, rest) = all.split_at(all.len().min(FIRST));
    html! {
        section {
            div.row.between {
                h2 { (fmt::count(all.len() as i64, "columna", "columnas")) }
                ul.legend aria-label="Qué tan seguro es cada significado" {
                    @for (kind, count) in used {
                        li { (ui::line_with(kind, &format!("{} {}", fmt::int(count as i64), kind.label().to_lowercase()))) }
                    }
                }
            }
            (listed(table, reading, first))
            @if !rest.is_empty() {
                (ui::more(&format!("Ver las otras {}", fmt::int(rest.len() as i64)), listed(table, reading, rest)))
            }
        }
    }
}

fn listed(table: &Table, reading: &Reading, columns: &[(&Published, &Mapped)]) -> Html {
    let subject = reading.record.map(|record| record.thing);
    // The portal counts the values of most tables, and says nothing about the largest.
    let counted = table.cols.iter().any(|column| column.filled.is_some());
    let rows = columns.iter().map(|(published, mapped)| {
        let said = phrase(mapped, subject);
        let about = published.about.trim();
        let mut cells = vec![
            cell(html! {
                b { (published.name) }
                @if !about.is_empty() { small { (excerpt(about, 220)) } }
            }),
            cell(html! {
                @match &said {
                    Some(said) => {
                        (said.text)
                        @if let Some(detail) = &said.detail { small { (detail) } }
                    }
                    None => span.muted { "Se muestra como viene" },
                }
            }),
            cell(certainty(mapped.sure)),
            cell(arrives(mapped)),
        ];
        if counted {
            cells.push(cell(filled(table, published)));
        }
        cells
    });
    let mut heads = vec![
        Column::new("Publicada como"),
        Column::new("Qué significa"),
        Column::new("Certeza"),
        Column::new("Cómo llega"),
    ];
    if counted {
        heads.push(Column::num("Con dato"));
    }
    html! { div.columns { (ui::table(heads).label("Columnas de la tabla").rows(rows)) } }
}

/// The form a value takes here, or why it stays with its publisher.
fn arrives(column: &Mapped) -> Html {
    let unit = column.unit.filter(|unit| !unit.is_empty() && column.convert != "dinero");
    html! {
        @match kept(column) {
            Some(why) if column.privacy == Privacy::Mixed => { (form(column.convert)) small { (why) } }
            Some(why) => span.kept { (why) },
            None => { (form(column.convert)) @if let Some(unit) = unit { small { (unit) } } }
        }
    }
}

/// Share of the rows that have a value.
fn filled(table: &Table, column: &Published) -> Html {
    let share = match (column.filled, column.empty) {
        (Some(filled), Some(empty)) if filled + empty > 0 => {
            Some(filled as f64 / (filled + empty) as f64)
        }
        (Some(filled), None) if table.rows > 0 => {
            Some((filled as f64 / table.rows as f64).min(1.0))
        }
        _ => None,
    };
    html! {
        @match share {
            // Rounding would say that a column with one empty row has none.
            Some(share) if share < 1.0 && share > 0.995 => "Más del 99 %",
            Some(share) if share > 0.0 && share < 0.005 => "Menos del 1 %",
            Some(share) => { (fmt::float(share * 100.0, 0)) " %" }
            None => span.muted title="El portal no contó cuántas filas tienen este dato" { "Sin contar" },
        }
    }
}

/// The first rows of the copy this installation has. The page does without them when the file
/// of the copy is damaged, and the help page says so.
fn sample(caller: &Caller, table: &Table, reading: &Reading) -> Out<Option<Html>> {
    match first_rows(caller, table, reading) {
        Err(error) if error.is("TABLE_DAMAGED") => Ok(None),
        found => Ok(found?),
    }
}

/// The first rows of the copy, already converted.
fn first_rows(caller: &Caller, table: &Table, reading: &Reading) -> Result<Option<Html>> {
    let Some(lake) = caller.app.find::<Lake>() else { return Ok(None) };
    let Some(local) = lake.local(&table.id)? else { return Ok(None) };
    let stored: Vec<&str> = local.manifest.columns.iter().map(|(name, _)| name.as_str()).collect();
    let shown: Vec<usize> = (0..table.cols.len())
        .filter(|at| stored.contains(&table.cols[*at].field.as_str()))
        .filter(|at| {
            let column = &reading.columns[*at];
            matches!(column.privacy, Privacy::Open) && column.role() != Some(Role::Tech)
        })
        .take(SAMPLE_COLUMNS)
        .collect();
    if shown.is_empty() || reading.people {
        return Ok(None);
    }
    let names = shown.iter().map(|at| table.cols[*at].field.as_str());
    let answer = local.select(&Select::from(&table.id).columns(names).limit(SAMPLE))?;
    let readers: Vec<Reader> = shown
        .iter()
        .map(|at| {
            let column = &table.cols[*at];
            let written: Vec<String> = answer
                .rows
                .iter()
                .filter_map(|row| row.text(&column.field).map(|text| text.to_string()))
                .collect();
            Reader::new(&reading.columns[*at], column.kind)
                .after(written.iter().map(String::as_str))
        })
        .collect();
    let rows = answer.rows.iter().map(|row| {
        shown
            .iter()
            .zip(&readers)
            .map(|(at, reader)| {
                let raw = row.raw(&table.cols[*at].field).cloned().unwrap_or_default();
                cell(value(&reader.read(&raw)))
            })
            .collect()
    });
    let subject = reading.record.map(|record| record.thing);
    let heads = shown.iter().map(|at| {
        let said = phrase(&reading.columns[*at], subject).map(|said| said.text);
        Column::new(said.unwrap_or_else(|| table.cols[*at].name.clone()))
    });
    Ok(Some(html! {
        section {
            h2 { @if local.manifest.sample { "Filas de ejemplo" } @else { "Primeras filas" } }
            p.muted {
                @if local.manifest.sample { "Son inventadas y muestran cómo se ven los valores ya convertidos." }
                @else { "De la copia de " (fmt::int(i64::try_from(local.manifest.rows).unwrap_or(i64::MAX))) " filas que tiene esta instalación, con los valores ya convertidos." }
            }
            (ui::table(heads).label("Primeras filas de la tabla").rows(rows))
        }
    }))
}

fn value(value: &Value) -> Html {
    let odd = matches!(value, Value::Odd(_));
    html! {
        @match value.show() {
            Some(text) if odd => {
                (excerpt(&text, 90)) small { "No tiene la forma esperada" }
            }
            // Offices write in capitals, and a page of capitals is hard to read.
            Some(text) => (quiet(&excerpt(&text, 90))),
            None => span.muted { "Sin dato" },
        }
    }
}

/// Other tables that talk about the same things.
fn joins(atlas: &Atlas, at: usize) -> Html {
    let joins = atlas.joins(at);
    html! {
        section {
            h2 { "Con qué se cruza" }
            @if joins.is_empty() {
                p.muted { "Ninguna de sus columnas identifica algo que otra tabla también nombre." }
            }
            @for join in joins {
                @let more = format!("/sources?llave={}", join.hub.id);
                div.join {
                    h3 { (join.hub.label) }
                    p {
                        (match join.total { 1 => "Otra tabla habla ".to_owned(), n => format!("Otras {} tablas hablan ", fmt::int(n as i64)) })
                        (join.hub.of_the_same()) "."
                    }
                    ul.kin {
                        @for other in &join.best {
                            @let entry = &atlas.entries[*other];
                            li {
                                a href=(entry.href()) { (entry.title) }
                                small { (entry.record.map_or("Sin clase", |record| record.label)) ", " (rows(entry.rows)) }
                            }
                        }
                    }
                    @if join.hub.national && join.total > join.best.len() {
                        a href=(more) { "Ver todas" }
                    }
                }
            }
        }
    }
}

/// How it would arrive. Nothing here asks for data.
fn bring(table: &Table, reading: &Reading, plan: &Plan) -> Html {
    let came = plan.columns.len();
    let of = |count: usize| {
        if count == table.cols.len() {
            "todas sus columnas".to_owned()
        } else {
            format!(
                "{} de sus {} columnas",
                fmt::int(count as i64),
                fmt::int(table.cols.len() as i64)
            )
        }
    };
    html! {
        section {
            h2 { "Cómo se traería" }
            @match &plan.bring {
                Bring::Link(why) => {
                    (ui::note(Tone::Warn, "Se queda en la fuente", html! { p { (why.text()) } }))
                }
                Bring::Rows => p { "Todas las filas, con " (of(came)) "." },
                Bring::Companies { proof } => {
                    p {
                        "Con " (of(came)) ". Los datos de quien contrata o factura llegan solo cuando la columna "
                        b { (table.cols[*proof].name) }
                        " prueba que es una empresa. Las filas que nombran a una persona se quedan en la fuente."
                    }
                }
                Bring::Totals { by } => {
                    p {
                        "Cada fila es una persona, así que no llega ninguna. Llegan totales por "
                        (list(by.iter().map(|at| table.cols[*at].name.as_str())))
                        ". Un grupo con menos de " (LEAST) " personas no se muestra."
                    }
                }
            }
            @if plan.comes() {
                p {
                    (match plan.pages {
                        1 => "Es una sola petición al portal".to_owned(),
                        pages => format!("Son {} peticiones de {} filas", fmt::int(pages), fmt::int(plan.page)),
                    })
                    ", cerca de " (fmt::bytes(plan.bytes)) "."
                    @match plan.every {
                        Some(1) => " Se pediría otra vez cada día, que es cuando su publicador dice que la actualiza.",
                        Some(days) => { " Se pediría otra vez cada " (days) " días, según la frecuencia que declara su publicador." }
                        None => " Su publicador no dice cada cuánto la actualiza.",
                    }
                }
                p.muted { "La descarga está cerrada. " a href="/datos" { "Ver el estado de los datos" } }
            }
            @if reading.columns.iter().any(|column| column.privacy == Privacy::Personal) && !reading.people {
                p.muted { "Las columnas que señalan a una persona no se traen en ningún caso." }
            }
        }
    }
}

/// `a, b y c`.
fn list<'a>(names: impl Iterator<Item = &'a str>) -> String {
    let names: Vec<&str> = names.collect();
    match names.as_slice() {
        [] => String::new(),
        [one] => (*one).to_owned(),
        [first @ .., last] => format!("{} y {last}", first.join(", ")),
    }
}

fn facts(table: &Table, reading: &Reading, entry: &Entry) -> Html {
    let office = html! {
        a href=(office(&entry.publisher)) { (entry.publisher) }
        @if let Some(credited) = &table.credited {
            small { "El portal la acredita a " (credited) }
        }
    };
    let place = match &reading.place {
        Place::Column { level, at } => html! {
            (match level {
                Level::Point => "Un punto en cada fila",
                Level::Municipality => "Un municipio en cada fila",
                Level::Department => "Un departamento en cada fila",
            })
            small { "Columna " (table.cols[*at].name) }
        },
        Place::Fixed(_) => match entry.place {
            Some(place) => html! { a href=(place.href()) { (place.full()) } },
            None => html! { "Un solo lugar" },
        },
        Place::Country => html! { "Todo el país" },
    };
    let when = match &reading.time {
        Time::Column(at) => html! { "En cada fila" small { "Columna " (table.cols[*at].name) } },
        Time::Columns => html! { "Una columna por periodo" },
        Time::Year(year) => html! { (year) },
        Time::Now => html! { "Como estaba en su último cambio" },
    };
    let mut rows = vec![
        ("Publica", office),
        ("Lugar", place),
        ("Tiempo", when),
        (
            "Frecuencia declarada",
            html! {
                @match table.meta.frequency.as_deref() { Some(every) => (every), None => span.muted { "No la dice" } }
            },
        ),
        ("Licencia", html! { (entry.terms.label()) small { (entry.terms.in_a_paid_product()) } }),
        ("Consultas en el portal", html! { (short(table.views)) }),
        ("Código", html! { code { (table.id) } }),
    ];
    if let Some(category) = &table.category {
        rows.insert(3, ("Categoría del portal", html! { (category) }));
    }
    html! {
        h2 { "Ficha" }
        (ui::facts_lines(rows))
    }
}

fn office(name: &str) -> String {
    let query =
        url::form_urlencoded::Serializer::new(String::new()).append_pair("entidad", name).finish();
    format!("/sources?{query}")
}

/// What someone who checks the work needs.
fn detail(table: &Table, reading: &Reading, plan: &Plan) -> Html {
    let address = format!("https://www.datos.gov.co/resource/{}.json", table.id);
    let requests: Vec<_> = plan
        .requests(table, reading)
        .into_iter()
        .filter_map(|query| Some((url::Url::parse_with_params(&address, &query).ok()?, query)))
        .collect();
    let day = |text: &str| text.get(..10).and_then(|day| day.parse().ok()).map(time::date);
    html! {
        (ui::more("Detalle técnico", html! {
            div.stack {
                (ui::facts_lines([
                    ("Publicada", html! { (day(&table.created).unwrap_or_default()) }),
                    ("Leída por Traza", html! { (day(&table.seen_at).unwrap_or_default()) }),
                    ("Huella de esa lectura", html! { code { (table.sha) } }),
                ]))
                @if !requests.is_empty() {
                    div.stack.tight {
                        h3 { (if requests.len() == 1 { "Primera petición del plan" } else { "Primeras peticiones del plan" }) }
                        @for (link, query) in &requests {
                            pre { code { @for (name, value) in query { (name) "=" (value) "\n" } } }
                            div.row { (ui::copy(link.as_str(), "Copiar la dirección completa")) }
                        }
                    }
                }
            }
        }))
    }
}

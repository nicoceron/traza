//! The page for whoever writes their own question in SQL.

mod answer;
mod side;

use std::collections::BTreeMap;

use http::header;
use serde::Deserialize;
use serde_json::Value;
use traza_db::Key;
use traza_kit::{Error, Result, time, unchecked};
use traza_net::{Lake, lake::sql};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes,
    axum::response::IntoResponse as _,
    html, redirect_with,
    ui::{self, Origin},
};

use super::{HERE, address, page};
use crate::query::{
    self, Answer, EXECUTE, Limits, Request, Sql,
    file::Format,
    ideas::ideas,
    saved::{self, Draft, Saved, Title},
    tables::{self, Table},
};

pub const ASSETS: &[(&str, &[u8])] = &[
    ("query.css", include_bytes!("../../../assets/query.css")),
    ("query.js", include_bytes!("../../../assets/query.js")),
];
pub const PATH: &str = "/investigations/consulta";
/// Values that a question may leave open.
const VALUES: usize = 20;
/// Rows of an answer in the page, and in a file.
const SHOWN: usize = 200;
const IN_FILE: usize = 100_000;

pub(super) fn routes() -> Routes {
    let below = |rest: &str| format!("{PATH}/{rest}");
    Routes::new()
        .page(PATH, blank)
        .form(PATH, run)
        .form(&below("archivo"), file)
        .form(&below("guardar"), save)
        .page(&below("{id}"), open)
        .form(&below("{id}"), change)
        .form(&below("{id}/borrar"), remove)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Started {
    sql: Option<Sql>,
}

/// The whole form. Each button of it uses its part.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    sql: Sql,
    #[serde(default, rename = "dato[]")]
    names: Vec<String>,
    #[serde(default, rename = "valor[]")]
    values: Vec<String>,
    titulo: Option<Title>,
    /// The saved question that is open, and the version that the person has in view.
    guardada: Option<String>,
    version: Option<i64>,
    formato: Option<Format>,
}
unchecked!(Started, Asked);

impl Asked {
    /// Each value beside its name. An empty one is one that is still missing.
    fn values(&self) -> BTreeMap<String, String> {
        let pairs = self.names.iter().cloned().zip(self.values.iter().cloned());
        pairs.take(VALUES).filter(|(_, value)| !value.trim().is_empty()).collect()
    }

    fn request(&self, limits: Limits) -> Request {
        let values = self.values().into_iter();
        let parameters = values.map(|(name, value)| (name, Value::String(value))).collect();
        Request { sql: self.sql.clone(), parameters, limits }
    }

    fn draft(&self) -> Result<Draft> {
        let title = self
            .titulo
            .clone()
            .ok_or_else(|| Error::validation(Some("titulo".into()), "SAVED_QUERY_UNNAMED"))?;
        Ok(Draft { title, sql: self.sql.clone() })
    }
}

async fn blank(caller: Caller, Query(asked): Query<Started>) -> Out<Page> {
    caller.require(EXECUTE)?;
    let sql = asked.sql.map(|sql| sql.to_string()).unwrap_or_default();
    Ok(Desk { sql, ..Desk::default() }.page(&caller)?)
}

async fn open(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let saved = caller.read(|tx| saved::get(tx, &id))?;
    Ok(Desk { sql: saved.sql.clone(), saved: Some(saved), ..Desk::default() }.page(&caller)?)
}

/// Asks the question. When it leaves values open, the page comes back with a field for each one.
async fn run(caller: Caller, Form(_, asked): Form<Asked>) -> Out<Page> {
    caller.require(EXECUTE)?;
    let saved = match &asked.guardada {
        Some(id) => Some(caller.read(|tx| saved::get(tx, id))?),
        None => None,
    };
    let offers = tables::all(caller.get::<Lake>())?.iter().map(Table::offer).collect();
    let wanted = sql::names(asked.sql.to_string(), offers).await.map_err(beside)?;
    let values = asked.values();
    let missing = wanted.iter().any(|name| !values.contains_key(name));
    let answer = if missing {
        None
    } else {
        // Values of names that the question no longer has are forgotten.
        let mut request = asked.request(Limits { max_rows: SHOWN, ..Limits::default() });
        request.parameters.retain(|name, _| wanted.contains(name));
        Some(query::execute(&caller, &request).await.map_err(beside)?)
    };
    let sql = asked.sql.to_string();
    Ok(Desk { sql, wanted, values, saved, answer }.page(&caller)?)
}

/// What is wrong with a question appears beside it.
fn beside(error: Error) -> Error {
    error.on("sql")
}

/// The answer again, with many more rows, as a file.
async fn file(caller: Caller, Form(_, asked): Form<Asked>) -> Out<Response> {
    let format = asked.formato.unwrap_or(Format::Csv);
    let limits = Limits {
        max_rows: IN_FILE,
        max_result_bytes: 50_000_000,
        timeout_seconds: 60,
        ..Limits::default()
    };
    let answer = query::execute(&caller, &asked.request(limits)).await?;
    let name = format!("attachment; filename=\"traza-consulta-{}.{format}\"", time::today());
    let headers = [
        (header::CONTENT_TYPE, format.media_type().to_owned()),
        (header::CONTENT_DISPOSITION, name),
    ];
    Ok((headers, format.write(&answer)?).into_response())
}

async fn save(caller: Caller, Form(key, asked): Form<Asked>) -> Out<Response> {
    let draft = asked.draft()?;
    let id = caller.write(|tx| saved::save(tx, &key, &draft))?;
    Ok(redirect_with(format!("{PATH}/{id}"), "La consulta quedó guardada."))
}

async fn change(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, asked): Form<Asked>,
) -> Out<Response> {
    let draft = asked.draft()?;
    let version = asked.version.unwrap_or_default();
    caller.write(|tx| saved::change(tx, &key, &id, version, &draft))?;
    Ok(redirect_with(format!("{PATH}/{id}"), "La consulta quedó guardada."))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Gone {}
unchecked!(Gone);

async fn remove(caller: Caller, Path(id): Path<String>, Form(key, _): Form<Gone>) -> Out<Response> {
    caller.write(|tx| saved::remove(tx, &key, &id))?;
    Ok(redirect_with(PATH, "La consulta se borró."))
}

/// What is on the page.
#[derive(Default)]
struct Desk {
    sql: String,
    /// The values that the question leaves open, once somebody asked it.
    wanted: Vec<String>,
    values: BTreeMap<String, String>,
    saved: Option<Saved>,
    answer: Option<Answer>,
}

impl Desk {
    fn page(&self, caller: &Caller) -> Result<Page> {
        let tables = tables::all(caller.get::<Lake>())?;
        let kept = caller.read(saved::list)?;
        let title = self.saved.as_ref().map_or("Consultar con SQL", |saved| &saved.title);
        let mut page = page(title).crumb(HERE, "Investigaciones");
        if self.saved.is_some() {
            page = page.crumb(PATH, "Consultar con SQL");
        }
        page = page.style("query.css").script("query.js").body(html! {
            div.split {
                div.stack {
                    @if tables.is_empty() {
                        (nothing(caller))
                    } @else {
                        (self.form())
                        @if self.sql.is_empty() { (examples(&tables)) }
                        @if let Some(answer) = &self.answer { (self.answered(answer, &tables)) }
                    }
                }
                aside.stack {
                    (side::saved(&kept, self.saved.as_ref()))
                    @if !tables.is_empty() {
                        (side::tables(&tables))
                        (side::functions())
                    }
                }
            }
        });
        if self.saved.is_none() {
            page = page.lead(
                "Compara, suma y cruza las tablas completas que guarda Traza. Aquí solo se lee, así \
                 que nada de lo que escribas las cambia.",
            );
        }
        Ok(page.origins(self.answer.iter().flat_map(|answer| origins(answer, &tables))))
    }

    fn form(&self) -> Html {
        html! {
            form.fields.sql id="consulta" method="post" action=(PATH) data-guard {
                input type="hidden" name="_key" value=(Key::random().as_str());
                (ui::textarea("sql", "Consulta").value(&self.sql).max(100_000)
                    .hint("Empieza por SELECT o WITH. Para un valor que cambia cada vez, escribe un nombre después de dos puntos, como :anio."))
                (self.open_values())
                @if let Some(saved) = &self.saved {
                    (ui::hidden("guardada", &saved.query_id))
                    (ui::hidden("version", saved.version))
                }
                div.row {
                    button.btn.main type="submit" { "Consultar" }
                    (ui::button_dialog("guardar-consulta", "Guardar", ""))
                }
                (ui::dialog("guardar-consulta", "Guardar la consulta", self.keep()))
            }
        }
    }

    /// A field for each value that the question leaves open.
    fn open_values(&self) -> Html {
        html! {
            @for (at, name) in self.wanted.iter().enumerate() {
                @let value = self.values.get(name);
                @let first = value.is_none() && self.wanted[..at].iter().all(|name| self.values.contains_key(name));
                (ui::hidden("dato[]", name))
                div.field {
                    label for={ "valor-" (at) } { "Valor de :" (name) }
                    input id={ "valor-" (at) } name="valor[]" type="text" required maxlength="1000"
                        autocomplete="off" autofocus[first] value=[value];
                }
            }
        }
    }

    /// The name to save it under, over the one that is open or as another one.
    fn keep(&self) -> Html {
        let title = self.saved.as_ref().map(|saved| saved.title.as_str()).unwrap_or_default();
        html! {
            div.fields {
                (ui::text("titulo", "Nombre").sometimes().value(title).max(120))
                div.row {
                    @if let Some(saved) = &self.saved {
                        button.btn.main type="submit" formnovalidate formaction={ (PATH) "/" (saved.query_id) } { "Guardar los cambios" }
                        button.btn type="submit" formnovalidate formaction={ (PATH) "/guardar" } { "Guardar como otra" }
                    } @else {
                        button.btn.main type="submit" formnovalidate formaction={ (PATH) "/guardar" } { "Guardar" }
                    }
                }
            }
        }
    }

    fn answered(&self, answer: &Answer, tables: &[Table]) -> Html {
        html! {
            section {
                (answer::draw(answer, tables))
                @if !answer.rows.is_empty() {
                    form.row method="post" action={ (PATH) "/archivo" } data-native {
                        (ui::hidden("sql", &self.sql))
                        @for name in &self.wanted {
                            (ui::hidden("dato[]", name))
                            (ui::hidden("valor[]", self.values.get(name).map(String::as_str).unwrap_or_default()))
                        }
                        button.btn.small type="submit" name="formato" value="xlsx" { "Descargar en Excel" }
                        button.btn.small type="submit" name="formato" value="csv" { "Descargar en CSV" }
                    }
                }
            }
        }
    }
}

fn examples(tables: &[Table]) -> Html {
    let ideas = ideas(tables);
    html! {
        @if !ideas.is_empty() {
            section {
                h2 { "Prueba con" }
                ul role="list" {
                    @for (title, sql) in ideas {
                        li { a href=(address(PATH, [("sql", sql)])) { (title) } }
                    }
                }
            }
        }
    }
}

/// Before there is any table to ask.
fn nothing(caller: &Caller) -> Html {
    let actions =
        html! { @if caller.can("source:operate") { (ui::main_btn("/datos", "Ver los datos")) } };
    ui::empty(
        "Todavía no hay tablas completas",
        "Las consultas en SQL leen copias completas de las tablas. Con los datos en vivo, Traza \
         solo pregunta a la fuente por lo que buscas.",
        actions,
    )
}

/// The tables that an answer comes from, with the date of each copy.
fn origins(answer: &Answer, tables: &[Table]) -> Vec<Origin> {
    let read = answer
        .evidence
        .iter()
        .filter_map(|proof| tables.iter().find(|table| table.dataset() == proof.object_id));
    let origin = |table: &Table| {
        let mut origin = Origin::new(&table.title).href(format!("/sources/{}", table.dataset()));
        if table.companies {
            origin = origin.note("Solo las filas de empresas");
        }
        let made = &table.local.manifest;
        match made.source_updated_at.or(made.finished_at) {
            Some(at) => origin.at(at),
            None => origin,
        }
    };
    read.map(origin).collect()
}

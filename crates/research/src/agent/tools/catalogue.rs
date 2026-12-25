//! What Traza knows about the sources of the State, and questions in SQL over the tables that
//! this installation keeps.

use std::{collections::BTreeMap, fmt::Write};

use chrono::NaiveDate;
use rust_decimal::Decimal;
use schemars::JsonSchema;
use serde::Deserialize;
use serde_json::Value;
use traza_cases::folder::ProofKind;
use traza_kit::{
    At, Result, Str, digest, fmt,
    text::{capital, slug},
};
use traza_net::{
    Lake,
    lake::{PORTAL, sql::Sort},
};

use super::{Bench, Desk, Input, Output, refused};
use crate::{
    agent::desk::Found,
    observe::{Draft, Fact, Kind, Locator},
    query::{self, Column, Limits, Request, tables},
    search::{self, Asked},
};

/// Rows that one question in SQL may put on the desk.
const ROWS: usize = 100;

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Search {
    /// De una a cinco palabras, como «pagos contratos» o «calidad del agua».
    palabras: String,
}

impl Input for Search {
    const ABOUT: &str = "Busca en el catálogo de lo que publica el Estado: más de 22.000 tablas, \
        mapas y portales, y las notas de Traza sobre qué significa cada dato. Devuelve qué \
        fuentes existen, quién las publica y qué traen. No devuelve los datos de esas fuentes. \
        Sirve para decir dónde se puede encontrar algo.";

    fn said(&self) -> String {
        format!("Buscó «{}» en el catálogo de fuentes", self.palabras)
    }

    async fn read(self, bench: &Bench, _: &Desk) -> Result<Output> {
        let asked = Asked::of(&self.palabras, &[search::Kind::Source, search::Kind::Note])?;
        let found = search::search(&bench.caller, &asked)?;
        let version = found.index_version;
        Ok(found.hits.into_iter().map(|hit| source(hit, version)).collect::<Vec<_>>().into())
    }
}

fn source(hit: search::Hit, version: &str) -> Found {
    let said = |name: &str| hit.metadata.get(name).and_then(Value::as_str);
    let note = said("object_type") == Some(search::Kind::Note.as_str());
    let kind = if note { Kind::Note } else { Kind::Table };
    let publisher = hit.metadata.get("publisher_names").and_then(|names| names.get(0));
    let updated = said("document_date").and_then(|day| day.parse::<NaiveDate>().ok());
    let mut locator = Locator::new("traza-catalogue", version, At::now(), &hit.document_id);
    if let Some(address) = &hit.evidence.uri {
        locator = locator.url(address.clone());
    }
    let draft = Draft::new(kind, &hit.title, locator).facts([
        Fact::text("publisher", "Quién la publica", publisher.and_then(Value::as_str)),
        Fact::text("about", "Qué trae", Some(&hit.snippet)),
        Fact::date("updated_on", "Última actualización", updated),
    ]);
    Found::new(hit.evidence.evidence_type, draft)
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Tables {
    /// Nombre de una tabla de la lista, para ver sus columnas. Sin él devuelve la lista.
    tabla: Option<String>,
}

impl Input for Tables {
    const ABOUT: &str = "Muestra las tablas del Estado que esta instalación tiene guardadas y que \
        se pueden consultar con consultar_sql. Con el nombre de una, muestra sus columnas y qué \
        dice cada una. Úsala siempre antes de escribir una consulta, porque los nombres no se \
        adivinan.";

    fn said(&self) -> String {
        match &self.tabla {
            Some(name) => format!("Miró las columnas de {name}"),
            None => "Miró qué tablas hay guardadas".into(),
        }
    }

    async fn read(self, bench: &Bench, _: &Desk) -> Result<Output> {
        let all = tables::all(bench.caller.get::<Lake>())?;
        let Some(name) = self.tabla else {
            let mut help = String::from("Tablas:\n");
            for table in &all {
                let row = table.row.map(|row| format!(" Cada fila es {row}.")).unwrap_or_default();
                let _ = writeln!(help, "{}: {}.{row}", table.name, table.title);
            }
            return Ok(Output { help, ..Output::default() });
        };
        let table = all.iter().find(|table| table.name == name.trim()).ok_or_else(|| {
            refused(format!(
                "No hay ninguna tabla que se llame «{name}». Pide la lista sin nombre."
            ))
        })?;
        let mut help = format!("{}: {}\n", table.name, table.title);
        if let Some(rows) = table.rows() {
            let _ = writeln!(help, "{}", fmt::count(rows, "fila", "filas"));
        }
        if table.companies {
            help.push_str(
                "Solo trae las filas de empresas, así que un total no es de todo el Estado.\n",
            );
        }
        for column in &table.columns {
            let means = column.means.as_deref().unwrap_or("nadie ha dicho qué significa");
            let _ = writeln!(help, "{} ({}): {means}", column.name, column.form());
        }
        Ok(Output { help, ..Output::default() })
    }
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Query {
    /// Una sola consulta SELECT en el dialecto de SQLite.
    sql: String,
}

impl Input for Query {
    const ABOUT: &str = "Hace una consulta SELECT sobre las tablas guardadas y devuelve hasta 100 \
        filas, cada una como un registro que se puede citar. Es la herramienta para totales, \
        promedios, conteos y comparaciones sobre muchas filas: pide que la base calcule (sum, \
        avg, count, GROUP BY) en vez de traer filas sueltas. Pon a cada columna calculada un \
        nombre claro en español con AS. Primero mira las columnas con la herramienta tablas.";

    fn said(&self) -> String {
        "Consultó las tablas guardadas".into()
    }

    async fn read(self, bench: &Bench, _: &Desk) -> Result<Output> {
        let sql =
            Str::new(self.sql).map_err(|_| refused("La consulta está vacía o es muy larga."))?;
        let limits = Limits { max_rows: ROWS, ..Limits::default() };
        let request = Request { sql, parameters: BTreeMap::new(), limits };
        let answer = query::execute(&bench.caller, &request).await?;
        let origin = Origin::of(bench.caller.get::<Lake>(), &answer)?;
        let rows = answer.rows.iter().enumerate();
        let found = rows.map(|(at, row)| origin.row(&answer, at, row)).collect();
        let help = if answer.rows.is_empty() {
            "La consulta no devolvió ninguna fila.".into()
        } else if answer.truncated {
            "Había más filas y no se leyeron. Agrupa o filtra más.\n".into()
        } else {
            String::new()
        };
        Ok(Output { found, help })
    }
}

/// Where the rows of a question come from.
struct Origin {
    source: String,
    revision: String,
    page: Option<String>,
    sample: bool,
    limits: Vec<String>,
    at: At,
}

impl Origin {
    fn of(lake: &Lake, answer: &query::Answer) -> Result<Self> {
        // The first proof is the question itself. The rest are the tables it read.
        let read = answer.evidence.iter().skip(1);
        let ids: Vec<&str> = read.map(|proof| proof.object_id.as_str()).collect();
        let all = tables::all(lake)?;
        let tables: Vec<_> = all.iter().filter(|table| ids.contains(&table.dataset())).collect();
        let revisions: Vec<&str> =
            tables.iter().map(|table| table.local.manifest.generation.as_str()).collect();
        let mut limits: Vec<String> = Vec::new();
        if tables.iter().any(|table| table.companies) {
            limits.push("Solo cuenta las filas de empresas. Las de personas no se guardan.".into());
        }
        if let [_, _, ..] = tables.as_slice() {
            let names: Vec<&str> = tables.iter().map(|table| table.title.as_str()).collect();
            limits.push(format!("Junta estas tablas: {}.", names.join("; ")));
        }
        let one = ids.first().filter(|_| ids.len() == 1);
        Ok(Self {
            source: one.map_or_else(|| "traza-query".into(), |id| format!("socrata:{id}")),
            revision: revisions.join(", "),
            page: one.map(|id| format!("https://{PORTAL}/d/{id}")),
            sample: tables.iter().any(|table| table.local.manifest.sample),
            limits,
            at: At::now(),
        })
    }

    fn row(&self, answer: &query::Answer, at: usize, row: &[Value]) -> Found {
        let record = format!("{}#{}", answer.query_execution_id, at + 1);
        let mut locator = Locator::new(&self.source, &self.revision, self.at, &record);
        if let Some(page) = &self.page {
            locator = locator.url(page.clone());
        }
        locator.query_sha256 = Some(answer.query_hash.hex_digest.clone());
        locator.content_sha256 = Some(digest(&row));
        let cells = || answer.columns.iter().zip(row);
        let names: Vec<&str> = cells()
            .filter(|(column, _)| matches!(column.logical_type, Sort::Text | Sort::Date))
            .filter_map(|(_, value)| value.as_str())
            .take(3)
            .collect();
        let label = match names.as_slice() {
            [] => format!("Fila {} de la consulta", at + 1),
            names => names.join(", "),
        };
        let draft = Draft::new(Kind::Row, &label, locator)
            .facts(cells().map(|(column, value)| cell(column, value)))
            .limits(&self.limits)
            .sample(self.sample);
        Found::new(ProofKind::Query, draft)
    }
}

/// A cell under the name that the question gave to its column.
fn cell(column: &Column, value: &Value) -> Fact {
    let field = Some(slug(&column.name)).filter(|field| !field.is_empty());
    let (field, label) = (field.unwrap_or_else(|| "valor".into()), column.name.replace('_', " "));
    let label = capital(&label);
    match (column.logical_type, value) {
        (_, Value::Null) => Fact::text(&field, &label, None::<&str>),
        (_, Value::Number(number)) => {
            let text = number.to_string();
            let number = text.parse::<Decimal>().or_else(|_| Decimal::from_scientific(&text));
            Fact::number(&field, &label, number.ok(), "")
        }
        (_, Value::Bool(flag)) => Fact::flag(&field, &label, *flag),
        (Sort::Date, Value::String(text)) => {
            let day = text.get(..10).and_then(|day| day.parse::<NaiveDate>().ok());
            Fact::date(&field, &label, day)
        }
        (_, Value::String(text)) => Fact::text(&field, &label, Some(text)),
        (_, other) => Fact::text(&field, &label, Some(other.to_string())),
    }
}

//! What a question may touch, and why SQLite refused it in words that help to correct it.

use std::{
    collections::{BTreeSet, HashMap, HashSet},
    sync::Arc,
};

use parking_lot::Mutex;
use rusqlite::{
    Connection, ErrorCode,
    hooks::{AuthAction, AuthContext, Authorization},
};
use traza_kit::Error;

use super::{
    Offer,
    functions::{self, Wrong},
};

/// How alike two names must be to think that somebody meant the other one.
const ALIKE: f64 = 0.88;

/// The names that lead to each table, in small letters, and the ones that SQLite keeps for itself.
pub(super) struct Names {
    tables: HashMap<String, usize>,
    own: HashSet<String>,
}

impl Names {
    pub(super) fn new(offers: &[Offer], connection: &Connection) -> rusqlite::Result<Self> {
        let tables = offers
            .iter()
            .enumerate()
            .flat_map(|(at, offer)| offer.names().map(move |name| (name.to_lowercase(), at)))
            .collect();
        let mut modules = connection.prepare("SELECT name FROM pragma_module_list")?;
        let own = modules.query_map([], |row| row.get(0))?.collect::<Result<_, _>>()?;
        Ok(Self { tables, own })
    }

    /// SQLite tells that a question read nothing of a table by an empty column. It says the same of
    /// a part that the question itself named, and there is nothing to guard in that one.
    fn part(&self, name: &str, column: &str) -> bool {
        let system = name.starts_with("sqlite_") || name.starts_with("pragma_");
        column.is_empty() && !system && !self.own.contains(name)
    }
}

/// What a question asked for before SQLite accepted it.
#[derive(Default)]
pub(super) struct Seen {
    pub tables: BTreeSet<usize>,
    refused: Option<Refused>,
}

enum Refused {
    Table(String),
    Column(String),
    Function(String),
    Repeats,
    Changes,
}

/// Watches a question that is prepared over empty tables.
pub(super) fn watch(
    names: Arc<Names>,
    seen: Arc<Mutex<Seen>>,
) -> impl for<'a> FnMut(AuthContext<'a>) -> Authorization + Send + 'static {
    move |context| {
        let mut seen = seen.lock();
        let refused = match context.action {
            AuthAction::Select => None,
            AuthAction::Read { table_name, column_name } => {
                let name = table_name.to_lowercase();
                match names.tables.get(&name) {
                    // The number that SQLite gives to a row means nothing in the source.
                    Some(_) if column_name == "ROWID" => Some(Refused::Column("rowid".into())),
                    Some(at) => {
                        seen.tables.insert(*at);
                        None
                    }
                    None if names.part(&name, column_name) => None,
                    None => Some(Refused::Table(name)),
                }
            }
            AuthAction::Function { function_name } if functions::allowed(function_name) => None,
            AuthAction::Function { function_name } => Some(Refused::Function(function_name.into())),
            AuthAction::Recursive => Some(Refused::Repeats),
            _ => Some(Refused::Changes),
        };
        let Some(refused) = refused else { return Authorization::Allow };
        seen.refused.get_or_insert(refused);
        Authorization::Deny
    }
}

/// Watches the same question over the files. Only our views may read them.
pub(super) fn hold(
    names: Arc<Names>,
) -> impl for<'a> FnMut(AuthContext<'a>) -> Authorization + Send + 'static {
    move |context| {
        let ours = |name: &str| names.tables.contains_key(&name.to_lowercase());
        let allowed = match context.action {
            AuthAction::Select => true,
            AuthAction::Read { table_name, column_name } => {
                let through = table_name == "data" && context.accessor.is_some_and(ours);
                through || ours(table_name) || names.part(&table_name.to_lowercase(), column_name)
            }
            AuthAction::Function { function_name } => functions::allowed(function_name),
            _ => false,
        };
        if allowed { Authorization::Allow } else { Authorization::Deny }
    }
}

/// What the person who wrote a question needs to know to correct it.
pub(super) fn explain(
    error: &rusqlite::Error,
    sql: &str,
    seen: Option<&Seen>,
    offers: &[Offer],
) -> Error {
    match seen.and_then(|seen| seen.refused.as_ref()) {
        Some(Refused::Table(name)) => return no_table(name, offers),
        Some(Refused::Column(name)) => return no_column(name, sql, offers),
        Some(Refused::Function(name)) => return no_function(name),
        Some(Refused::Repeats) => {
            return Error::policy(
                "RECURSION_FORBIDDEN",
                "Una consulta no puede llamarse a sí misma. Escríbela sin WITH RECURSIVE.",
            );
        }
        Some(Refused::Changes) => return only_reads(),
        None => {}
    }
    match error {
        rusqlite::Error::MultipleStatement => Error::policy(
            "SQL_STATEMENT_COUNT_INVALID",
            "Escribe una sola consulta. Lo que va después del punto y coma sobra.",
        ),
        rusqlite::Error::SqlInputError { msg, offset, .. } => {
            let line = usize::try_from(*offset).ok().and_then(|at| sql.get(..at));
            said(msg, line.map(|before| before.matches('\n').count() + 1), sql, offers)
        }
        rusqlite::Error::SqliteFailure(failure, message) => {
            failed(failure.code, message.as_deref().unwrap_or_default(), sql, offers)
        }
        _ => unreadable(&error.to_string(), None),
    }
}

pub(super) fn only_reads() -> Error {
    Error::policy(
        "READ_QUERY_REQUIRED",
        "Aquí solo se lee. La consulta empieza por SELECT, WITH o VALUES.",
    )
}

/// Too much to sort or to put together, in memory or on the disk.
pub(super) fn too_large() -> Error {
    Error::policy(
        "QUERY_TOO_LARGE",
        "La consulta junta más datos de los que caben. Filtra las filas antes de ordenarlas o agruparlas.",
    )
}

/// The complaints that SQLite makes while it prepares a question.
fn said(message: &str, line: Option<usize>, sql: &str, offers: &[Offer]) -> Error {
    let after = |start: &str| message.strip_prefix(start).map(str::trim);
    if let Some(name) = after("no such table:") {
        return no_table(name, offers);
    }
    if let Some(name) = after("no such column:") {
        // With quotes that name a column where a text was meant.
        return match name.split_once(" - should this be a string") {
            Some((text, _)) => Error::policy(
                "COLUMN_NOT_APPROVED",
                format!(
                    "Ninguna tabla de la consulta tiene la columna {}. Si es un texto, va entre \
                     comillas simples.",
                    text.trim_matches('"')
                ),
            ),
            None => no_column(name, sql, offers),
        };
    }
    if let Some(name) = after("no such function:") {
        return no_function(name);
    }
    if let Some(name) = after("ambiguous column name:") {
        return Error::policy(
            "SQL_PARSE_ERROR",
            format!("Varias tablas tienen la columna {name}. Escribe delante de cuál la quieres."),
        );
    }
    unreadable(message, line)
}

/// The complaints that it makes while it answers.
fn failed(code: ErrorCode, message: &str, sql: &str, offers: &[Offer]) -> Error {
    match code {
        ErrorCode::DiskFull | ErrorCode::OutOfMemory | ErrorCode::TooBig => return too_large(),
        ErrorCode::Unknown => {}
        _ => {
            tracing::error!(?code, message, "a question in SQL failed");
            return Error::unavailable(
                "QUERY_EXECUTION_FAILED",
                "La consulta no terminó. Intenta de nuevo.",
            );
        }
    }
    match Wrong::read(message) {
        Some(Wrong::Many) => too_large(),
        Some(Wrong::Pattern) => Error::policy(
            "SQL_PATTERN_INVALID",
            "La expresión que va después de REGEXP no se entiende.",
        ),
        Some(Wrong::Percentile) => Error::policy(
            "SQL_PERCENTILE_INVALID",
            "El percentil va de 0 a 100. La mitad es percentile(valor, 50).",
        ),
        None if message == "integer overflow" => Error::policy(
            "SQL_NUMBER_TOO_LARGE",
            "La suma pasa del número más grande que cabe. Usa total() en lugar de sum().",
        ),
        None => said(message, None, sql, offers),
    }
}

fn unreadable(message: &str, line: Option<usize>) -> Error {
    let near = message.strip_prefix("near \"").and_then(|rest| rest.split_once("\":"));
    let place = line.map(|line| format!(" en la línea {line}")).unwrap_or_default();
    let text = match near {
        Some((word, _)) => format!("La consulta no se entiende{place}, cerca de «{word}»."),
        None if message == "incomplete input" => {
            "La consulta quedó a medias. Le falta el final.".into()
        }
        None => format!("La consulta tiene un error{place}. SQLite dice «{message}»."),
    };
    Error::policy("SQL_PARSE_ERROR", text)
}

fn no_table(name: &str, offers: &[Offer]) -> Error {
    let names = offers.iter().flat_map(Offer::names);
    Error::policy(
        "VIEW_NOT_APPROVED",
        format!("No hay ninguna tabla «{name}» para consultar.{}", meant(name, names)),
    )
}

fn no_function(name: &str) -> Error {
    let known = functions::functions();
    Error::policy(
        "FUNCTION_NOT_APPROVED",
        format!("La función {name} no se puede usar.{}", meant(name, known.into_iter())),
    )
}

/// `name` may come with the table or its alias before it.
fn no_column(name: &str, sql: &str, offers: &[Offer]) -> Error {
    let column = name.rsplit('.').next().unwrap_or(name);
    let sql = sql.to_lowercase();
    let asked: Vec<&Offer> = offers
        .iter()
        .filter(|offer| offer.names().any(|name| sql.contains(&name.to_lowercase())))
        .collect();
    let closed = asked.iter().flat_map(|offer| &offer.closed);
    if let Some((_, why)) = closed.into_iter().find(|(name, _)| name.eq_ignore_ascii_case(column)) {
        return Error::policy(
            "COLUMN_NOT_APPROVED",
            format!("La columna {column} no se puede consultar porque {why}."),
        );
    }
    let open = asked.iter().flat_map(|offer| offer.columns.iter().map(String::as_str));
    Error::policy(
        "COLUMN_NOT_APPROVED",
        format!("Ninguna tabla de la consulta tiene la columna {column}.{}", meant(column, open)),
    )
}

/// The name that somebody most likely wanted to write.
fn meant<'a>(written: &str, names: impl Iterator<Item = &'a str>) -> String {
    let written = written.to_lowercase();
    names
        .map(|name| (strsim::jaro_winkler(&written, name), name))
        .filter(|(alike, _)| *alike >= ALIKE)
        .max_by(|one, other| one.0.total_cmp(&other.0))
        .map(|(_, name)| format!(" Tal vez querías escribir {name}."))
        .unwrap_or_default()
}

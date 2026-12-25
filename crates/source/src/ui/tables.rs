//! Where a group reads each of its tables from, and what was found there.

use traza_db::Tx;
use traza_kit::{At, Result, fmt, text::together, time};
use traza_net::{Lake, lake::Kind};
use traza_web::{Html, html};

use super::{DATA, day};
use crate::{
    check::{self, Place, Seen},
    reader::{Change, Table},
};

/// A table with the last time its stored copy and its source were compared.
pub(super) struct Looked {
    pub(super) table: &'static Table,
    copy: Option<Copy>,
    /// There is a copy and it cannot be opened.
    damaged: bool,
    published: Option<Seen>,
}

struct Copy {
    downloaded: At,
    rows: u64,
    seen: Seen,
}

pub(super) fn looked(tx: &Tx, lake: &Lake, table: &'static Table) -> Result<Looked> {
    let copy = lake.local(table.dataset);
    let seen = check::stored(lake, table).ok().flatten();
    Ok(Looked {
        table,
        damaged: copy.is_err(),
        copy: copy.ok().flatten().zip(seen).map(|(copy, seen)| Copy {
            downloaded: copy.manifest.finished_at.unwrap_or(copy.manifest.started_at),
            rows: copy.manifest.rows,
            seen,
        }),
        published: check::last(tx, table.dataset, Place::Published)?,
    })
}

/// Columns that readers miss in the place they read a table from.
pub(super) fn breaking(looked: &Looked) -> Vec<(&'static Table, Change)> {
    let copy = looked.copy.as_ref().map(|copy| &copy.seen);
    lost(looked.table, copy.or(looked.published.as_ref()))
}

/// Columns that readers would miss in what the source publishes now.
pub(super) fn unpublished(looked: &Looked) -> Vec<(&'static Table, Change)> {
    lost(looked.table, looked.published.as_ref())
}

fn lost(table: &'static Table, seen: Option<&Seen>) -> Vec<(&'static Table, Change)> {
    let changes = seen.map(|seen| table.compare(&seen.columns).breaking);
    changes.into_iter().flatten().map(|change| (table, change)).collect()
}

pub(super) fn kind(kind: Kind) -> &'static str {
    match kind {
        Kind::Text => "Texto",
        Kind::Number => "Número",
        Kind::Date => "Fecha",
        Kind::Flag => "Sí o no",
        Kind::Json => "Estructura",
    }
}

pub(super) fn copy(looked: &Looked, live: bool) -> Html {
    if looked.damaged {
        return html! { "Dañada. " small { "Hay que " a href=(DATA) { "descargarla de nuevo" } } };
    }
    let Some(copy) = &looked.copy else {
        return html! { "Ninguna. " @if live { small { "Se consulta en vivo" } } };
    };
    html! {
        (day(copy.downloaded))
        small { (fmt::count(copy.rows as i64, "fila", "filas")) }
        @if let Some(updated) = copy.seen.updated_at {
            small { "La fuente la actualizó el " (time::date(updated.local_date())) }
        }
        (missing(looked.table, &copy.seen))
    }
}

pub(super) fn answered(looked: &Looked) -> Html {
    let Some(seen) = &looked.published else {
        return html! { span.muted { "Nadie le ha preguntado" } };
    };
    let whole = looked.table.compare(&seen.columns).breaking.is_empty();
    html! {
        @if whole { "Trae lo que Traza necesita" } @else { "Cambió de formato" }
        small { (time::moment(seen.observed_at)) }
        (missing(looked.table, seen))
    }
}

/// Columns that are gone, or that changed, in the words of the source.
fn missing(table: &Table, seen: &Seen) -> Html {
    let changes = table.compare(&seen.columns);
    let names = |changes: &[Change]| {
        together(&changes.iter().map(|change| change.column).collect::<Vec<_>>(), "y")
    };
    html! {
        @if !changes.breaking.is_empty() { small { "Falta o cambió " (names(&changes.breaking)) } }
        @if !changes.minor.is_empty() { small { "Sin " (names(&changes.minor)) ", que Traza puede dejar en blanco" } }
    }
}

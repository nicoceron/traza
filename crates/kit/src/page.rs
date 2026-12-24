use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use serde::{Deserialize, Serialize};
use serde_json::json;

use crate::{Error, Result, canonical};

/// One page of a stable listing. `next_cursor` is opaque and bound to its query.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Page<T> {
    pub items: Vec<T>,
    pub next_cursor: Option<String>,
}

impl<T> Page<T> {
    /// Builds a page from `limit + 1` rows, using the last kept row as the next position.
    pub fn from_rows(
        mut rows: Vec<T>,
        limit: usize,
        scope: &str,
        position: impl Fn(&T) -> Vec<String>,
    ) -> Self {
        let more = rows.len() > limit;
        rows.truncate(limit);
        let next_cursor =
            if more { rows.last().map(|row| cursor_encode(scope, &position(row))) } else { None };
        Self { items: rows, next_cursor }
    }

    pub fn map<U>(self, f: impl FnMut(T) -> U) -> Page<U> {
        Page { items: self.items.into_iter().map(f).collect(), next_cursor: self.next_cursor }
    }
}

pub fn cursor_encode(scope: &str, values: &[String]) -> String {
    URL_SAFE_NO_PAD.encode(canonical(&json!({"kind": scope, "values": values})))
}

/// `None` when there is no cursor; an error when it belongs to another query.
pub fn cursor_decode(cursor: Option<&str>, scope: &str) -> Result<Option<Vec<String>>> {
    #[derive(Deserialize)]
    struct Cursor {
        kind: String,
        values: Vec<String>,
    }
    let Some(cursor) = cursor.filter(|cursor| !cursor.is_empty()) else { return Ok(None) };
    let decoded: Cursor = URL_SAFE_NO_PAD
        .decode(cursor.trim_end_matches('='))
        .ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .ok_or_else(|| Error::invalid("CURSOR_INVALID", "La página solicitada no es válida."))?;
    if decoded.kind != scope {
        return Err(Error::invalid(
            "CURSOR_SCOPE_MISMATCH",
            "La página solicitada pertenece a otra búsqueda.",
        ));
    }
    Ok(Some(decoded.values))
}

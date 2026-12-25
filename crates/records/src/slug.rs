//! Short names for the questions, documents and parties of a form.

use serde::{Deserialize, Deserializer, Serialize};
use traza_kit::rusqlite::{
    self,
    types::{Assign, FromSql, FromSqlError, FromSqlResult, ToSql, ValueRef},
};

/// A name for the program: a lowercase letter, then up to 63 letters, digits or `_`.
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize)]
#[serde(transparent)]
pub struct Slug(String);

impl Slug {
    pub fn new(value: impl Into<String>) -> Result<Self, &'static str> {
        let value = value.into();
        let value = value.trim();
        let valid = (1..=64).contains(&value.len())
            && value.starts_with(|c: char| c.is_ascii_lowercase())
            && value.bytes().all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'_'));
        if valid { Ok(Self(value.into())) } else { Err("KEY_INVALID") }
    }

    /// A name made from a label, different from the ones already taken.
    pub fn from_label(label: &str, taken: &[Self]) -> Self {
        let mut base = traza_kit::text::slug(label);
        if !base.starts_with(|c: char| c.is_ascii_lowercase()) {
            base.insert_str(0, "dato_");
        }
        base.truncate(56);
        let base = base.trim_end_matches('_').to_owned();
        let mut found = Self(base.clone());
        for number in 2.. {
            if !taken.contains(&found) {
                break;
            }
            found = Self(format!("{base}_{number}"));
        }
        found
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl std::ops::Deref for Slug {
    type Target = str;
    fn deref(&self) -> &str {
        &self.0
    }
}

impl std::fmt::Display for Slug {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl<'de> Deserialize<'de> for Slug {
    fn deserialize<D: Deserializer<'de>>(source: D) -> Result<Self, D::Error> {
        Self::new(String::deserialize(source)?).map_err(serde::de::Error::custom)
    }
}

impl ToSql for Slug {
    fn to_sql(&self, slot: Assign) -> rusqlite::Result<()> {
        self.0.to_sql(slot)
    }
}

impl FromSql for Slug {
    fn column_result(value: ValueRef<'_>) -> FromSqlResult<Self> {
        Self::new(value.as_str()?).map_err(|_| FromSqlError::InvalidType)
    }
}

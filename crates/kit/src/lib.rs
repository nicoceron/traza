//! Shared vocabulary: errors, canonical JSON, bounded text, identifiers and formatting.

pub mod canon;
pub mod env;
pub mod error;
pub mod fmt;
pub mod folder;
mod month;
pub mod nit;
pub mod page;
pub mod spelling;
mod sql;
pub mod text;
pub mod time;

pub use canon::{canonical, digest, sha256};
pub use error::{Error, Kind, Result, Rule};
pub use month::Month;
pub use page::{Limit, Page, cursor_decode, cursor_encode};
pub use rusqlite;
pub use text::{CheckRef, Digest, Identifier, List, Note, Str, Text};
pub use time::At;

/// Semantic rules that serde cannot express. Requests are checked right after parsing.
pub trait Check {
    fn check(&self) -> std::result::Result<(), Rule> {
        Ok(())
    }
}

impl<T: Check> Check for Option<T> {
    fn check(&self) -> std::result::Result<(), Rule> {
        self.as_ref().map_or(Ok(()), Check::check)
    }
}

impl<T: Check> Check for Vec<T> {
    fn check(&self) -> std::result::Result<(), Rule> {
        self.iter().try_for_each(Check::check)
    }
}

impl<T: Check, const N: usize> Check for List<T, N> {
    fn check(&self) -> std::result::Result<(), Rule> {
        self.iter().try_for_each(Check::check)
    }
}

impl<T: Check> Check for Box<T> {
    fn check(&self) -> std::result::Result<(), Rule> {
        (**self).check()
    }
}

/// Marks request types that need no rule beyond their field types.
#[macro_export]
macro_rules! unchecked {
    ($($name:ty),+ $(,)?) => { $(impl $crate::Check for $name {})+ };
}

/// Fails a `check` with a stable code unless the condition holds.
#[macro_export]
macro_rules! rule {
    ($condition:expr, $code:expr) => {
        if !$condition {
            return Err($crate::Rule::new($code));
        }
    };
    ($condition:expr, $code:expr, $field:expr) => {
        if !$condition {
            return Err($crate::Rule::on($code, $field));
        }
    };
}

/// A closed set of text values with its Spanish label.
///
/// ```ignore
/// choice! {
///     /// Where a task stands.
///     pub enum TaskStatus { Open = "open" => "Abierta", Done = "done" => "Hecha" }
/// }
/// ```
#[macro_export]
macro_rules! choice {
    ($(#[$meta:meta])* $vis:vis enum $name:ident { $($(#[$vmeta:meta])* $variant:ident = $value:literal => $label:literal),+ $(,)? }) => {
        $(#[$meta])*
        #[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, ::serde::Serialize, ::serde::Deserialize)]
        $vis enum $name { $($(#[$vmeta])* #[serde(rename = $value)] $variant),+ }

        impl $name {
            pub const ALL: &'static [Self] = &[$(Self::$variant),+];
            /// Stored and transmitted value.
            pub const fn as_str(self) -> &'static str {
                match self { $(Self::$variant => $value),+ }
            }
            /// Text shown to people.
            pub const fn label(self) -> &'static str {
                match self { $(Self::$variant => $label),+ }
            }
            pub fn parse(value: &str) -> Option<Self> {
                match value { $($value => Some(Self::$variant),)+ _ => None }
            }
        }

        impl ::std::fmt::Display for $name {
            fn fmt(&self, f: &mut ::std::fmt::Formatter<'_>) -> ::std::fmt::Result {
                f.write_str(self.as_str())
            }
        }

        impl $crate::rusqlite::types::ToSql for $name {
            fn to_sql(&self, slot: $crate::rusqlite::types::Assign) -> $crate::rusqlite::Result<()> {
                self.as_str().to_sql(slot)
            }
        }

        impl $crate::rusqlite::types::FromSql for $name {
            fn column_result(
                value: $crate::rusqlite::types::ValueRef<'_>,
            ) -> $crate::rusqlite::types::FromSqlResult<Self> {
                Self::parse(value.as_str()?)
                    .ok_or($crate::rusqlite::types::FromSqlError::InvalidType)
            }
        }
    };
}

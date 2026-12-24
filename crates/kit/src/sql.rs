//! Lets the shared types travel to and from SQLite without conversions at every call.

use rusqlite::{
    ErrorCode,
    types::{Assign, FromSql, FromSqlError, FromSqlResult, ToSql, ValueRef},
};

use crate::{CheckRef, Digest, Error, Identifier, Str};

impl<const MIN: usize, const MAX: usize> ToSql for Str<MIN, MAX> {
    fn to_sql(&self, slot: Assign) -> rusqlite::Result<()> {
        self.as_str().to_sql(slot)
    }
}

impl<const MIN: usize, const MAX: usize> FromSql for Str<MIN, MAX> {
    fn column_result(value: ValueRef<'_>) -> FromSqlResult<Self> {
        Self::new(value.as_str()?).map_err(|_| FromSqlError::InvalidType)
    }
}

macro_rules! token_sql {
    ($($name:ty),+) => {$(
        impl ToSql for $name {
            fn to_sql(&self, slot: Assign) -> rusqlite::Result<()> {
                self.as_str().to_sql(slot)
            }
        }
        impl FromSql for $name {
            fn column_result(value: ValueRef<'_>) -> FromSqlResult<Self> {
                Self::new(value.as_str()?).map_err(|_| FromSqlError::InvalidType)
            }
        }
    )+};
}
token_sql!(Identifier, Digest, CheckRef);

impl From<rusqlite::Error> for Error {
    fn from(error: rusqlite::Error) -> Self {
        if let rusqlite::Error::SqliteFailure(failure, message) = &error {
            if matches!(failure.code, ErrorCode::DatabaseBusy | ErrorCode::DatabaseLocked) {
                return Self::unavailable(
                    "DATABASE_BUSY",
                    "El espacio de trabajo está ocupado. Intenta de nuevo en unos segundos.",
                );
            }
            // Triggers guard append-only records by raising a stable code.
            let code = message.as_deref().unwrap_or_default();
            if failure.code == ErrorCode::ConstraintViolation
                && code.len() > 3
                && code.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_')
            {
                return Self::conflict(
                    code.to_owned(),
                    "El cambio contradice un registro protegido.",
                );
            }
        }
        Self::internal(error)
    }
}

//! What an installation reads from its environment.
//!
//! Every `TRAZA_…` name is also accepted as `CPDI_…`, as installations wrote it before. A secret
//! may come from the variable itself or from the file that the same name plus `_FILE` points to.

use std::{fmt, path::Path};

use crate::{Error, Result};

/// A value that must never reach a log, an error or a page.
#[derive(Clone)]
pub struct Secret<T = String>(T);

impl<T> fmt::Debug for Secret<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("(secreto)")
    }
}

impl<T> Secret<T> {
    pub const fn new(value: T) -> Self {
        Self(value)
    }

    pub const fn expose(&self) -> &T {
        &self.0
    }
}

/// A variable, unless it is empty.
pub fn text(name: &str) -> Option<String> {
    [name.to_owned(), name.replacen("TRAZA_", "CPDI_", 1)]
        .iter()
        .filter_map(|name| std::env::var(name).ok())
        .map(|value| value.trim().to_owned())
        .find(|value| !value.is_empty())
}

/// A secret of at least `shortest` characters.
pub fn secret(name: &str, shortest: usize) -> Result<Option<Secret>> {
    let value = match text(&format!("{name}_FILE")) {
        Some(path) => Some(private_file(name, Path::new(&path))?),
        None => text(name),
    };
    let Some(value) = value else { return Ok(None) };
    if value.chars().count() < shortest || value.chars().any(char::is_control) {
        return Err(Error::invalid(
            "SECRET_INVALID",
            format!("{name} es demasiado corta o tiene caracteres que no van en una clave."),
        ));
    }
    Ok(Some(Secret(value)))
}

/// Reads a file that only its owner can open.
fn private_file(name: &str, path: &Path) -> Result<String> {
    let refused = || {
        Error::invalid(
            "SECRET_FILE_INVALID",
            format!(
                "{name}_FILE debe ser la ruta completa de un archivo que solo su dueño pueda leer."
            ),
        )
    };
    let about = std::fs::symlink_metadata(path).map_err(|_| refused())?;
    if !path.is_absolute() || !about.is_file() || !closed(&about) {
        return Err(refused());
    }
    Ok(std::fs::read_to_string(path).map_err(|_| refused())?.trim().to_owned())
}

#[cfg(unix)]
fn closed(about: &std::fs::Metadata) -> bool {
    std::os::unix::fs::PermissionsExt::mode(&about.permissions()) & 0o077 == 0
}

#[cfg(not(unix))]
fn closed(_: &std::fs::Metadata) -> bool {
    true
}

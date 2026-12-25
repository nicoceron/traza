//! Private files kept on this computer.
//!
//! A file lives at `<root>/<bucket>/<key>`, the layout the backup already copies, so a restored
//! folder opens as it is. A key holds one content for good: it is written once, checked against
//! its digest on every read, and removed only by naming that exact content.

use std::{
    fs::{self, DirBuilder, File, OpenOptions},
    io::{ErrorKind, Write},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
};

use serde::{Deserialize, Serialize};
use traza_kit::{Digest, Error, Result, folder, sha256};

/// Where a private file is and what it must contain.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Stored {
    pub bucket: String,
    pub key: String,
    pub sha256: Digest,
    pub size_bytes: u64,
}

/// A folder of private files. New ones go to `bucket`; other buckets of the folder stay readable.
#[derive(Debug, Clone)]
pub struct Store {
    root: PathBuf,
    bucket: &'static str,
}

impl Store {
    pub fn new(root: impl Into<PathBuf>, bucket: &'static str) -> Self {
        Self { root: root.into(), bucket }
    }

    /// The reference that `bytes` will have under `key`, before anything is written.
    pub fn locate(&self, key: impl Into<String>, bytes: &[u8]) -> Result<Stored> {
        let stored = Stored {
            bucket: self.bucket.into(),
            key: key.into(),
            sha256: Digest::new(sha256(bytes)).map_err(Error::internal)?,
            size_bytes: bytes.len() as u64,
        };
        self.path(&stored)?;
        Ok(stored)
    }

    /// Writes the bytes at the place [`Store::locate`] chose. Writing the same bytes again
    /// changes nothing; other bytes under the same key are refused.
    pub fn put(&self, stored: &Stored, bytes: &[u8]) -> Result<()> {
        let path = self.path(stored)?;
        if sha256(bytes) != *stored.sha256 || bytes.len() as u64 != stored.size_bytes {
            return Err(damaged());
        }
        let folder = path.parent().ok_or_else(outside)?;
        DirBuilder::new().recursive(true).mode(0o700).create(folder)?;
        let draft = folder.join(format!(".cpdi-staging-{}", uuid::Uuid::new_v4().simple()));
        let written = write(&draft, bytes).and_then(|()| fs::hard_link(&draft, &path));
        let _ = fs::remove_file(&draft);
        match written {
            Ok(()) => Ok(File::open(folder)?.sync_all()?),
            Err(error) if error.kind() == ErrorKind::AlreadyExists => match self.open(stored) {
                Ok(_) => Ok(()),
                Err(_) => Err(Error::conflict(
                    "IMMUTABLE_OBJECT_CONFLICT",
                    "Ya hay otro contenido guardado en ese lugar.",
                )),
            },
            Err(error) => Err(error.into()),
        }
    }

    /// Reads the exact content, or fails when it is missing or is not the same.
    pub fn open(&self, stored: &Stored) -> Result<Vec<u8>> {
        let path = self.path(stored)?;
        let bytes = match size(&path)? {
            Some(size) if size == stored.size_bytes => fs::read(&path)?,
            Some(_) => return Err(damaged()),
            None => {
                return Err(Error::missing("OBJECT_NOT_FOUND", "El archivo ya no está guardado."));
            }
        };
        if sha256(&bytes) == *stored.sha256 { Ok(bytes) } else { Err(damaged()) }
    }

    /// Removes the exact content. `false` when it was already gone.
    pub fn delete(&self, stored: &Stored) -> Result<bool> {
        let path = self.path(stored)?;
        if size(&path)?.is_none() {
            return Ok(false);
        }
        self.open(stored)?;
        fs::remove_file(&path)?;
        if let Some(folder) = path.parent() {
            File::open(folder)?.sync_all()?;
        }
        Ok(true)
    }

    /// Erases a folder with everything in it, from every bucket, and says how many files it had.
    pub fn erase(&self, name: &str) -> Result<u64> {
        if !name.split('/').all(safe) {
            return Err(outside());
        }
        let buckets = folder::inside(&self.root)?;
        buckets.iter().map(|bucket| folder::clear(&bucket.join(name))).sum()
    }

    /// Keys are built by Traza, but a stored one is checked again before it touches the disk.
    fn path(&self, stored: &Stored) -> Result<PathBuf> {
        let parts = std::iter::once(stored.bucket.as_str()).chain(stored.key.split('/'));
        let mut path = self.root.clone();
        for part in parts {
            if !safe(part) {
                return Err(outside());
            }
            path.push(part);
        }
        Ok(path)
    }
}

/// `text` as one part of a key, written the way earlier files were.
pub fn key_part(text: &str) -> String {
    let mut part = String::with_capacity(text.len());
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'.' | b'_' | b'~') {
            part.push(byte as char);
        } else {
            part.push_str(&format!("%{byte:02X}"));
        }
    }
    part
}

fn safe(part: &str) -> bool {
    !part.is_empty()
        && part.len() <= 255
        && !part.starts_with('.')
        && part
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_' | b'~' | b'%'))
}

fn write(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let mut file = OpenOptions::new().write(true).create_new(true).mode(0o600).open(path)?;
    file.write_all(bytes)?;
    file.sync_all()
}

/// Size of a regular file. A link or a folder in its place is not one.
fn size(path: &Path) -> Result<Option<u64>> {
    match fs::symlink_metadata(path) {
        Ok(found) if found.is_file() => Ok(Some(found.len())),
        Ok(_) => Err(damaged()),
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error.into()),
    }
}

fn damaged() -> Error {
    Error::integrity(
        "OBJECT_INTEGRITY_FAILURE",
        "El archivo guardado no es el mismo que se recibió.",
    )
}

fn outside() -> Error {
    Error::forbidden("DOCUMENT_SCOPE", "Ese archivo no pertenece a esta carpeta.")
}

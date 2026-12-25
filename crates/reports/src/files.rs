//! Report files kept on this computer.
//!
//! A file lives at `<data>/object-store/<bucket>/<key>`, the layout the backup copies. Its key
//! names its content, so it is written once, checked on every read and never changed.

use std::{
    fs::{self, DirBuilder, File, OpenOptions},
    io::{ErrorKind, Write},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
};

use serde::{Deserialize, Serialize};
use traza_db::HashRef;
use traza_kit::{Error, Result, sha256};

/// Where new reports go. Files of any other bucket stay readable.
const BUCKET: &str = "traza-reports";
const DRAFT: &str = ".cpdi-staging-";

/// Where a file is and what it must contain.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Stored {
    pub bucket: String,
    pub key: String,
    pub sha256: HashRef,
    pub size_bytes: u64,
    #[serde(default)]
    pub content_type: Option<String>,
    #[serde(default)]
    pub etag: Option<String>,
}

#[derive(Debug, Clone)]
pub struct Files {
    root: PathBuf,
}

impl Files {
    pub fn new(data: &Path) -> Self {
        Self { root: data.join("object-store") }
    }

    /// Keeps one file of a report.
    pub fn put(&self, report: &str, kind: &str, media: &str, bytes: &[u8]) -> Result<Stored> {
        let digest = HashRef::new(sha256(bytes));
        let stored = Stored {
            bucket: BUCKET.into(),
            key: key(report, kind, &digest),
            sha256: digest,
            size_bytes: bytes.len() as u64,
            content_type: Some(media.into()),
            etag: None,
        };
        let path = self.path(&stored)?;
        let folder = path.parent().ok_or_else(outside)?;
        DirBuilder::new().recursive(true).mode(0o700).create(folder)?;
        let draft = folder.join(format!("{DRAFT}{}", uuid::Uuid::new_v4().simple()));
        let written = write(&draft, bytes).and_then(|()| fs::hard_link(&draft, &path));
        let _ = fs::remove_file(&draft);
        match written {
            Ok(()) => File::open(folder)?.sync_all()?,
            Err(error) if error.kind() == ErrorKind::AlreadyExists => drop(self.open(&stored)?),
            Err(error) => return Err(error.into()),
        }
        Ok(stored)
    }

    /// Reads the exact content, or fails when it is missing or is not the same.
    pub fn open(&self, stored: &Stored) -> Result<Vec<u8>> {
        let path = self.path(stored)?;
        let bytes = match size(&path)? {
            Some(size) if size == stored.size_bytes => fs::read(&path)?,
            Some(_) => return Err(damaged()),
            None => {
                return Err(Error::unavailable(
                    "REPORT_ARTIFACT_UNAVAILABLE",
                    "Este archivo del informe ya no está guardado.",
                ));
            }
        };
        if sha256(&bytes) == stored.sha256.hex_digest { Ok(bytes) } else { Err(damaged()) }
    }

    /// Erases the exact content for good. `false` when it was already gone.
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

    /// Clears what an interrupted attempt left, so a report only has the files it lists.
    pub fn sweep(&self, report: &str, keep: &[Stored]) -> Result<()> {
        let kept: Vec<_> = keep.iter().map(|stored| self.path(stored)).collect::<Result<_>>()?;
        let folder = self.root.join(BUCKET).join("reports").join(part(report));
        for kind in read(&folder)? {
            for file in read(&kind)? {
                if !kept.contains(&file) && size(&file)?.is_some() {
                    fs::remove_file(&file)?;
                }
            }
        }
        Ok(())
    }

    /// Keys are built by Traza, but a stored one is checked again before it touches the disk.
    fn path(&self, stored: &Stored) -> Result<PathBuf> {
        let mut path = self.root.clone();
        for part in std::iter::once(stored.bucket.as_str()).chain(stored.key.split('/')) {
            if !safe(part) {
                return Err(outside());
            }
            path.push(part);
        }
        Ok(path)
    }
}

/// Where a file of a report goes.
pub fn key(report: &str, kind: &str, digest: &HashRef) -> String {
    format!("reports/{}/{}/{}", part(report), part(kind), digest.hex_digest)
}

/// `text` as one part of a key, written the way earlier files were.
fn part(text: &str) -> String {
    text.bytes().fold(String::with_capacity(text.len()), |mut part, byte| {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'.' | b'_' | b'~') {
            part.push(char::from(byte));
        } else {
            part.push_str(&format!("%{byte:02X}"));
        }
        part
    })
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

fn read(folder: &Path) -> Result<Vec<PathBuf>> {
    match fs::read_dir(folder) {
        Ok(found) => Ok(found.map(|entry| entry.map(|e| e.path())).collect::<Result<_, _>>()?),
        Err(error) if matches!(error.kind(), ErrorKind::NotFound | ErrorKind::NotADirectory) => {
            Ok(Vec::new())
        }
        Err(error) => Err(error.into()),
    }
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
    Error::unavailable(
        "REPORT_ARTIFACT_INTEGRITY",
        "El archivo guardado de este informe no es el mismo que se emitió, así que no se muestra.",
    )
}

fn outside() -> Error {
    Error::integrity("REPORT_ARTIFACT_INTEGRITY", "La ubicación guardada del informe no es válida.")
}

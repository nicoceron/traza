//! Versions of a downloaded table that a person accepts one by one.
//!
//! Until somebody accepts a version, readers use the newest download, like with any other table.
//! From then on every finished download waits beside it, and readers stay on the accepted one.

use std::{
    fs,
    io::{ErrorKind, Read},
    path::{Path, PathBuf},
    sync::Arc,
};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use traza_kit::{At, Error, Result};

use super::{
    Lake, LocalTable, Manifest,
    local::{file, open},
};

/// Names the version that readers use.
const ACCEPTED: &str = "accepted";

/// An exact copy of a table, named by the digest of its file.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Version {
    pub sha256: String,
    pub bytes: u64,
    pub manifest: Manifest,
}

impl Version {
    pub fn downloaded_at(&self) -> At {
        self.manifest.finished_at.unwrap_or(self.manifest.started_at)
    }
}

impl Lake {
    fn shelf(&self, dataset: &str) -> Result<PathBuf> {
        // Only names of tables reach the disk.
        file(&self.root, dataset)?;
        Ok(self.root.join("versions").join(dataset))
    }

    fn version_file(&self, dataset: &str, sha256: &str) -> Result<PathBuf> {
        let named = sha256.len() == 64 && sha256.bytes().all(|b| b.is_ascii_hexdigit());
        if !named {
            return Err(missing());
        }
        Ok(self.shelf(dataset)?.join(format!("{sha256}.sqlite")))
    }

    /// Digest of the version that readers use, once a person has accepted one.
    pub fn accepted(&self, dataset: &str) -> Result<Option<String>> {
        match fs::read_to_string(self.shelf(dataset)?.join(ACCEPTED)) {
            Ok(sha256) => Ok(Some(sha256)),
            Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
            Err(error) => Err(error.into()),
        }
    }

    /// Stored versions of a table, newest first. A damaged file is no longer one of them.
    pub fn versions(&self, dataset: &str) -> Result<Vec<Version>> {
        let entries = match fs::read_dir(self.shelf(dataset)?) {
            Ok(entries) => entries,
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Vec::new()),
            Err(error) => return Err(error.into()),
        };
        let mut versions = Vec::new();
        for entry in entries {
            let entry = entry?;
            let name = entry.file_name().into_string().unwrap_or_default();
            let Some(sha256) = name.strip_suffix(".sqlite") else { continue };
            match open(&entry.path()) {
                Ok(table) => versions.push(Version {
                    sha256: sha256.into(),
                    bytes: entry.metadata()?.len(),
                    manifest: table.manifest,
                }),
                Err(error) => {
                    tracing::error!(%error, dataset, sha256, "a version cannot be opened");
                }
            }
        }
        versions.sort_by_key(|version| std::cmp::Reverse(version.downloaded_at()));
        Ok(versions)
    }

    /// Opens one exact version, after checking that its file is the one that was stored.
    pub fn version(&self, dataset: &str, sha256: &str) -> Result<LocalTable> {
        let path = self.version_file(dataset, sha256)?;
        if !path.exists() {
            return Err(missing());
        }
        if fingerprint(&path)?.0 != sha256 {
            return Err(Error::integrity(
                "TABLE_VERSION_DAMAGED",
                "El archivo de esta versión cambió después de guardarse.",
            ));
        }
        open(&path)
    }

    /// Stores an exact copy of the table that readers use now.
    pub fn keep(&self, dataset: &str) -> Result<Option<Version>> {
        let _turn = self.changing.lock();
        let Some(table) = self.local(dataset)? else { return Ok(None) };
        let copy = self.shelf(dataset)?.join(format!("{}.part", table.manifest.generation));
        duplicate(&file(&self.root, dataset)?, &copy)?;
        self.set_aside(dataset, &copy).map(Some)
    }

    /// Makes an exact version the one that readers use. New downloads wait from now on.
    pub fn serve(&self, dataset: &str, sha256: &str) -> Result<()> {
        let _turn = self.changing.lock();
        self.version(dataset, sha256)?;
        let served = file(&self.root, dataset)?;
        if fingerprint(&served).ok().is_none_or(|(now, _)| now != sha256) {
            let copy = served.with_extension(format!("{sha256}.part"));
            duplicate(&self.version_file(dataset, sha256)?, &copy)?;
            fs::rename(copy, served)?;
            self.tables.forget(dataset);
        }
        let mark = self.shelf(dataset)?.join(ACCEPTED);
        let draft = mark.with_extension("part");
        fs::write(&draft, sha256)?;
        Ok(fs::rename(draft, mark)?)
    }

    /// Forgets which version was accepted. The next download replaces the one in use again.
    pub fn release(&self, dataset: &str) -> Result<()> {
        let _turn = self.changing.lock();
        self.forget(dataset)
    }

    fn forget(&self, dataset: &str) -> Result<()> {
        match fs::remove_file(self.shelf(dataset)?.join(ACCEPTED)) {
            Err(error) if error.kind() != ErrorKind::NotFound => Err(error.into()),
            _ => Ok(()),
        }
    }

    /// Forgets which version was accepted and throws the made-up ones away.
    pub(super) fn clear(&self, dataset: &str) -> Result<()> {
        self.forget(dataset)?;
        for version in self.versions(dataset)?.iter().filter(|version| version.manifest.sample) {
            fs::remove_file(self.version_file(dataset, &version.sha256)?)?;
        }
        Ok(())
    }

    /// Throws a stored version away. Readers keep the copy they use.
    pub fn drop_version(&self, dataset: &str, sha256: &str) -> Result<()> {
        Ok(fs::remove_file(self.version_file(dataset, sha256)?)?)
    }

    /// Size of the file that readers use.
    pub fn size(&self, dataset: &str) -> Option<u64> {
        Some(fs::metadata(file(&self.root, dataset).ok()?).ok()?.len())
    }

    /// Digest and size of the file that readers use.
    pub fn served(&self, dataset: &str) -> Result<Option<(String, u64)>> {
        let path = file(&self.root, dataset)?;
        if path.exists() { fingerprint(&path).map(Some) } else { Ok(None) }
    }

    /// Whether a finished download has to wait for a person.
    pub(super) fn holds(&self, dataset: &str) -> Result<bool> {
        Ok(self.accepted(dataset)?.is_some())
    }

    /// The last download of a table, also when it still waits for a person.
    pub(super) fn newest(&self, dataset: &str) -> Result<Option<Arc<LocalTable>>> {
        if !self.holds(dataset)? {
            return self.local(dataset);
        }
        let Some(last) = self.versions(dataset)?.into_iter().next() else { return Ok(None) };
        Ok(Some(Arc::new(open(&self.version_file(dataset, &last.sha256)?)?)))
    }

    /// Puts a finished download beside the accepted version. The same content is kept once.
    pub(super) fn hold(&self, dataset: &str, finished: &Path) -> Result<Arc<LocalTable>> {
        let version = self.set_aside(dataset, finished)?;
        Ok(Arc::new(open(&self.version_file(dataset, &version.sha256)?)?))
    }

    fn set_aside(&self, dataset: &str, finished: &Path) -> Result<Version> {
        let manifest = open(finished)?.manifest;
        let known = self
            .versions(dataset)?
            .into_iter()
            .find(|version| version.manifest.sha256 == manifest.sha256);
        if let Some(version) = known {
            fs::remove_file(finished)?;
            return Ok(version);
        }
        let (sha256, bytes) = fingerprint(finished)?;
        let path = self.version_file(dataset, &sha256)?;
        fs::create_dir_all(self.shelf(dataset)?)?;
        fs::rename(finished, path)?;
        Ok(Version { sha256, bytes, manifest })
    }
}

fn missing() -> Error {
    Error::missing("TABLE_VERSION_MISSING", "Esta versión de la tabla ya no está guardada.")
}

/// Copies a file and waits until the disk has it.
fn duplicate(from: &Path, to: &Path) -> Result<()> {
    if let Some(folder) = to.parent() {
        fs::create_dir_all(folder)?;
    }
    fs::copy(from, to)?;
    Ok(fs::File::open(to)?.sync_all()?)
}

/// Digest and size of a file, read in small parts because tables can be large.
fn fingerprint(path: &Path) -> Result<(String, u64)> {
    let mut file = fs::File::open(path)?;
    let (mut digest, mut part, mut bytes) = (Sha256::new(), vec![0; 1 << 20], 0);
    loop {
        match file.read(&mut part)? {
            0 => return Ok((hex::encode(digest.finalize()), bytes)),
            read => {
                digest.update(&part[..read]);
                bytes += read as u64;
            }
        }
    }
}

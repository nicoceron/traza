use std::path::PathBuf;

use traza_db::write_private;
use traza_kit::{Error, Result, sha256};

/// Files named after their content. Storing the same bytes twice keeps one copy, and reading
/// checks that nothing changed on disk.
#[derive(Clone)]
pub struct Blobs {
    root: PathBuf,
}

impl Blobs {
    pub fn new(root: impl Into<PathBuf>) -> Self {
        Self { root: root.into() }
    }

    fn path(&self, digest: &str) -> Result<PathBuf> {
        let valid = digest.len() == 64 && digest.bytes().all(|b| b.is_ascii_hexdigit());
        if !valid {
            return Err(Error::invalid("DIGEST_INVALID", "La huella del archivo no es válida."));
        }
        Ok(self.root.join(&digest[..2]).join(format!("{digest}.zst")))
    }

    /// Stores bytes and returns their SHA-256.
    pub fn put(&self, bytes: &[u8]) -> Result<String> {
        let digest = sha256(bytes);
        let path = self.path(&digest)?;
        if !path.exists() {
            let partial = path.with_extension(format!("{}.part", uuid::Uuid::new_v4().simple()));
            write_private(&partial, &zstd::encode_all(bytes, 6)?)?;
            std::fs::rename(&partial, &path)?;
        }
        Ok(digest)
    }

    pub fn get(&self, digest: &str) -> Result<Vec<u8>> {
        let path = self.path(digest)?;
        let packed = std::fs::read(&path).map_err(|_| {
            Error::missing("FILE_MISSING", "El archivo ya no está en esta instalación.")
        })?;
        let bytes = zstd::decode_all(packed.as_slice())?;
        if sha256(&bytes) != digest {
            return Err(Error::integrity("FILE_DAMAGED", "El archivo guardado está dañado."));
        }
        Ok(bytes)
    }

    pub fn contains(&self, digest: &str) -> bool {
        self.path(digest).is_ok_and(|path| path.exists())
    }

    pub fn remove(&self, digest: &str) -> Result<()> {
        match std::fs::remove_file(self.path(digest)?) {
            Err(error) if error.kind() != std::io::ErrorKind::NotFound => Err(error.into()),
            _ => Ok(()),
        }
    }
}

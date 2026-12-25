//! The folder that holds everything Traza writes. One program uses it at a time.

use std::{
    fs::{File, TryLockError},
    path::{Path, PathBuf},
};

use traza_kit::{Error, Result};

/// Application database.
pub const DATABASE: &str = "app.sqlite";
/// Key mixed into every stored credential.
pub const PEPPER: &str = "pepper";
/// Key that seals the secrets Traza has to read again.
pub const VAULT: &str = traza_db::Vault::FILE;
/// Downloaded tables.
pub const LAKE: &str = "lake";
/// What public sources answered.
pub const CACHE: &str = "cache";
/// Folders with the files people upload and the ones Traza makes for them.
pub const FILES: [&str; 2] = ["object-store", "tenant-documents"];

/// One copy of each of the last days.
pub const COPIES: &str = "copias";

const LOCK: &str = "traza.lock";
const ADDRESS: &str = "traza.address";

/// The folder of this person when nobody chose another one.
pub fn usual() -> Result<PathBuf> {
    let named =
        |name: &str| std::env::var_os(name).filter(|value| !value.is_empty()).map(PathBuf::from);
    let home = || named("HOME");
    let folder = if cfg!(target_os = "macos") {
        home().map(|home| home.join("Library/Application Support/Traza"))
    } else if cfg!(windows) {
        named("APPDATA").map(|roaming| roaming.join("Traza"))
    } else {
        named("XDG_DATA_HOME")
            .or_else(|| home().map(|home| home.join(".local/share")))
            .map(|share| share.join("traza"))
    };
    folder.ok_or_else(|| {
        Error::invalid("DATA_FOLDER_UNKNOWN", "Indica con --carpeta dónde guardar todo.")
    })
}

/// A folder that no other program uses until this value is dropped.
pub struct Folder {
    pub path: PathBuf,
    _lock: File,
}

pub enum Taken {
    Mine(Folder),
    /// Traza is already open there, at this address when it finished starting.
    Busy(Option<String>),
}

impl Folder {
    pub fn take(path: PathBuf) -> Result<Taken> {
        create(&path)?;
        let lock = File::options()
            .create(true)
            .truncate(false)
            .write(true)
            .open(path.join(LOCK))
            .map_err(|error| unusable(&path, &error))?;
        match lock.try_lock() {
            Ok(()) => {
                // An address left by a program that stopped at once would mislead the next one.
                let _ = std::fs::remove_file(path.join(ADDRESS));
                Ok(Taken::Mine(Self { path, _lock: lock }))
            }
            Err(TryLockError::WouldBlock) => {
                Ok(Taken::Busy(std::fs::read_to_string(path.join(ADDRESS)).ok()))
            }
            Err(TryLockError::Error(error)) => Err(unusable(&path, &error)),
        }
    }

    /// Takes a folder for a change that needs Traza closed.
    pub fn alone(path: PathBuf) -> Result<Self> {
        match Self::take(path)? {
            Taken::Mine(folder) => Ok(folder),
            Taken::Busy(_) => Err(Error::conflict(
                "DATA_FOLDER_BUSY",
                "Traza está abierta con esa carpeta. Ciérrala y vuelve a intentarlo.",
            )),
        }
    }

    /// Tells other programs where this one answers.
    pub fn announce(&self, address: &str) -> Result<()> {
        Ok(std::fs::write(self.path.join(ADDRESS), address)?)
    }
}

/// Creates a folder that only its owner can open. One that exists keeps its permissions.
pub fn create(path: &Path) -> Result<()> {
    let mut builder = std::fs::DirBuilder::new();
    builder.recursive(true);
    #[cfg(unix)]
    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
    builder.create(path).map_err(|error| unusable(path, &error))
}

fn unusable(path: &Path, error: &std::io::Error) -> Error {
    tracing::debug!(%error, "folder unusable");
    Error::invalid(
        "DATA_FOLDER_UNUSABLE",
        format!("Traza no puede escribir en {}. Elige otra con --carpeta.", path.display()),
    )
}

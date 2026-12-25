//! Copies of a workspace in one file, and the way back from one.
//!
//! A copy holds the database, the key of the installation and the files people keep in it.
//! Downloaded tables stay out, because their source still has them. [`restore`] also reads the
//! checkpoints that the earlier application left in its bucket.

use std::{
    collections::BTreeMap,
    fs::File,
    io::{Read, Write},
    path::{Path, PathBuf},
};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use traza_db::{Db, rusqlite};
use traza_kit::{At, Error, Result, time};
use zip::{ZipArchive, ZipWriter, write::SimpleFileOptions};

use crate::folder::{COPIES, DATABASE, FILES, Folder, PEPPER, VAULT, create};

const ABOUT: &str = "traza.json";
const FORMAT: &str = "traza-copy/1";

/// What a copy says about itself.
#[derive(Debug, Serialize, Deserialize)]
pub struct About {
    format: String,
    pub created_at: At,
    release: String,
    /// Digest of everything the copy covers, by its place in the folder.
    files: BTreeMap<String, String>,
}

/// Whether the files go inside the copy or stay in the folder it was made from.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Files {
    Inside,
    InPlace,
}

/// Writes a copy to `target`, which appears only when it is complete.
pub fn save(folder: &Path, db: &Db, target: &Path, files: Files) -> Result<()> {
    let partial = target.with_extension("parte");
    let database = folder.join("copia.sqlite.parte");
    let written = write(folder, db, &partial, &database, files);
    let _ = std::fs::remove_file(&database);
    if written.is_err() {
        let _ = std::fs::remove_file(&partial);
    }
    written?;
    Ok(std::fs::rename(&partial, target)?)
}

fn write(folder: &Path, db: &Db, partial: &Path, database: &Path, files: Files) -> Result<()> {
    let _ = std::fs::remove_file(database);
    // Files are saved before the database names them, so copying the database first never
    // leaves it naming one that is not here.
    db.backup(database)?;
    let mut zip = ZipWriter::new(private(partial)?);
    let mut about = About {
        format: FORMAT.into(),
        created_at: At::now(),
        release: crate::RELEASE.into(),
        files: BTreeMap::new(),
    };
    let options = SimpleFileOptions::default().large_file(true);
    let mut add = |name: String, path: &Path| -> Result<()> {
        zip.start_file(&name, options).map_err(Error::internal)?;
        about.files.insert(name, pour(File::open(path)?, &mut zip)?);
        Ok(())
    };
    add(DATABASE.into(), database)?;
    add(PEPPER.into(), &folder.join(PEPPER))?;
    // It exists since the first secret was sealed.
    if folder.join(VAULT).exists() {
        add(VAULT.into(), &folder.join(VAULT))?;
    }
    let kept = kept(folder)?;
    if files == Files::Inside {
        for name in &kept {
            add(name.clone(), &folder.join(name))?;
        }
    } else {
        for name in kept {
            let digest = pour(File::open(folder.join(&name))?, &mut std::io::sink())?;
            about.files.insert(name, digest);
        }
    }
    zip.start_file(ABOUT, options).map_err(Error::internal)?;
    zip.write_all(&serde_json::to_vec_pretty(&about)?)?;
    zip.finish().map_err(Error::internal)?.sync_all()?;
    Ok(())
}

/// How many days a daily copy stays.
const DAYS: usize = 14;

/// Keeps one copy of each day in the folder, against mistakes and a damaged database. Today's
/// is written again when something changed, so at most an hour of work is missing from it.
pub fn daily(folder: &Path, db: &Db) -> Result<()> {
    let copies = folder.join(COPIES);
    let today = copies.join(format!("traza-{}.zip", time::today()));
    let changed = |path: &Path| std::fs::metadata(path).and_then(|about| about.modified()).ok();
    let last = [DATABASE.to_owned(), format!("{DATABASE}-wal")]
        .iter()
        .filter_map(|name| changed(&folder.join(name)))
        .max();
    if last <= changed(&today) {
        return Ok(());
    }
    create(&copies)?;
    save(folder, db, &today, Files::InPlace)?;
    // Other files that someone left here are not ours to remove.
    let mut kept: Vec<_> = std::fs::read_dir(&copies)?
        .filter_map(|entry| entry.ok()?.file_name().into_string().ok())
        .filter(|name| {
            let day = name.strip_prefix("traza-").and_then(|name| name.strip_suffix(".zip"));
            day.is_some_and(|day| day.parse::<chrono::NaiveDate>().is_ok())
        })
        .collect();
    kept.sort_unstable_by(|a, b| b.cmp(a));
    for name in kept.iter().skip(DAYS) {
        std::fs::remove_file(copies.join(name))?;
    }
    Ok(())
}

/// Every file people keep, by its place in the folder. Unfinished ones are left out.
fn kept(folder: &Path) -> Result<Vec<String>> {
    let mut names = Vec::new();
    let mut pending: Vec<String> = FILES.iter().map(|name| (*name).to_owned()).collect();
    while let Some(place) = pending.pop() {
        let Ok(entries) = std::fs::read_dir(folder.join(&place)) else { continue };
        for entry in entries {
            let entry = entry?;
            let name = entry.file_name().to_string_lossy().into_owned();
            let unfinished = name.starts_with('.') || name.ends_with(".part");
            let place = format!("{place}/{name}");
            match entry.file_type()? {
                kind if kind.is_dir() => pending.push(place),
                kind if kind.is_file() && !unfinished => names.push(place),
                _ => {}
            }
        }
    }
    names.sort();
    Ok(names)
}

/// Copies everything and returns its digest.
fn pour(mut from: impl Read, to: &mut impl Write) -> Result<String> {
    let mut digest = Sha256::new();
    let mut buffer = vec![0; 128 * 1024];
    loop {
        match from.read(&mut buffer)? {
            0 => break,
            size => {
                digest.update(&buffer[..size]);
                to.write_all(&buffer[..size])?;
            }
        }
    }
    Ok(digest.finalize().iter().map(|byte| format!("{byte:02x}")).collect())
}

/// Creates a file that only its owner can read, because a copy holds keys and documents.
fn private(path: &Path) -> Result<File> {
    if let Some(parent) = path.parent().filter(|parent| !parent.as_os_str().is_empty()) {
        create(parent)?;
    }
    let mut options = File::options();
    options.create(true).truncate(true).write(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    Ok(options.open(path)?)
}

pub struct Restored {
    /// Where the workspace that was here is now, when there was one.
    pub before: Option<PathBuf>,
    pub created_at: Option<At>,
    /// Files that the copy names and nobody has.
    pub missing: usize,
}

/// Replaces the workspace of a folder with a copy, after proving that the copy is whole.
pub fn restore(folder: &Folder, archive: &Path) -> Result<Restored> {
    let fresh = folder.path.join(".recuperando");
    if fresh.exists() {
        std::fs::remove_dir_all(&fresh)?;
    }
    create(&fresh)?;
    let read = unpack(archive, &fresh, &folder.path).and_then(|found| {
        prove(&fresh)?;
        Ok(found)
    });
    let (created_at, missing) = match read {
        Ok(found) => found,
        Err(error) => {
            std::fs::remove_dir_all(&fresh)?;
            return Err(error);
        }
    };
    let before = swap(&folder.path, &fresh)?;
    Ok(Restored { before, created_at, missing })
}

/// Moves what was in the folder aside and puts the copy in its place.
fn swap(folder: &Path, fresh: &Path) -> Result<Option<PathBuf>> {
    let before = folder.join(format!("anterior-{}", At::now().local().format("%Y-%m-%d-%H%M%S")));
    let sidecars = ["-wal", "-shm"].map(|end| format!("{DATABASE}{end}"));
    let brought = |name: &str| fresh.join(name).exists() || name.starts_with(DATABASE);
    let names = FILES.into_iter().chain([PEPPER, VAULT]).chain(sidecars.iter().map(String::as_str));
    let mut moved = false;
    for name in names.chain([DATABASE]).filter(|name| brought(name)) {
        if folder.join(name).exists() {
            create(&before)?;
            std::fs::rename(folder.join(name), before.join(name))?;
            moved = true;
        }
    }
    for entry in std::fs::read_dir(fresh)? {
        let entry = entry?;
        std::fs::rename(entry.path(), folder.join(entry.file_name()))?;
    }
    std::fs::remove_dir(fresh)?;
    Ok(moved.then_some(before))
}

type Found = (Option<At>, usize);

/// Writes what a copy holds into `fresh` and checks every digest. Files that the copy only
/// names are looked for in `folder`.
fn unpack(archive: &Path, fresh: &Path, folder: &Path) -> Result<Found> {
    let file = File::open(archive).map_err(|_| {
        Error::missing("COPY_NOT_FOUND", format!("No hay una copia en {}.", archive.display()))
    })?;
    let mut zip = ZipArchive::new(file).map_err(|_| damaged())?;
    if zip.index_for_name(earlier::DATABASE).is_some() {
        return earlier::unpack(&mut zip, archive, fresh).map(|()| (None, 0));
    }
    let about: About = serde_json::from_slice(&entry(&mut zip, ABOUT)?).map_err(|_| damaged())?;
    if about.format != FORMAT {
        return Err(Error::integrity(
            "COPY_NEWER",
            "Esa copia la hizo una versión más nueva de Traza. Actualiza el programa.",
        ));
    }
    let mut missing = 0;
    for (name, digest) in &about.files {
        if !allowed(name) {
            return Err(damaged());
        }
        let Some(index) = zip.index_for_name(name) else {
            let here = File::open(folder.join(name)).map_err(Error::from);
            let whole = here.and_then(|file| pour(file, &mut std::io::sink()));
            missing += usize::from(whole.ok().as_ref() != Some(digest));
            continue;
        };
        let body = zip.by_index(index).map_err(|_| damaged())?;
        if pour(body, &mut private(&fresh.join(name))?).map_err(|_| damaged())? != *digest {
            return Err(damaged());
        }
    }
    Ok((Some(about.created_at), missing))
}

fn entry(zip: &mut ZipArchive<File>, name: &str) -> Result<Vec<u8>> {
    let mut bytes = Vec::new();
    zip.by_name(name).map_err(|_| damaged())?.read_to_end(&mut bytes).map_err(|_| damaged())?;
    Ok(bytes)
}

/// A place inside the folder that a copy may fill.
fn allowed(name: &str) -> bool {
    let plain =
        name.split('/').all(|part| !matches!(part, "" | "." | "..") && !part.contains('\\'));
    let kept = name.split_once('/').is_some_and(|(root, _)| FILES.contains(&root));
    plain && (kept || matches!(name, DATABASE | PEPPER | VAULT))
}

/// Opens the copied workspace as Traza will, which also brings it up to date.
fn prove(fresh: &Path) -> Result<()> {
    let path = fresh.join(DATABASE);
    let known = rusqlite::Connection::open(&path)
        .and_then(|db| db.prepare("SELECT 1 FROM identity_tenant").map(|_| ()));
    let key = std::fs::read(fresh.join(PEPPER)).unwrap_or_default();
    if known.is_err() || key.len() < 32 {
        return Err(damaged());
    }
    let db = Db::open(&path, true)?;
    db.check()?;
    db.checkpoint()
}

fn damaged() -> Error {
    Error::integrity("COPY_DAMAGED", "Ese archivo no es una copia de Traza o está incompleto.")
}

/// Checkpoints of the earlier application. The files stay beside the checkpoint, each one
/// named after its content.
mod earlier {
    use std::{collections::BTreeMap, fs::File, path::Path};

    use serde_json::{Map, Value};
    use traza_db::write_private;
    use traza_kit::{Error, Result, sha256};
    use zip::ZipArchive;

    use super::{PEPPER, allowed, damaged, entry, private};

    pub const DATABASE: &str = "state/app.sqlite";
    const SECRETS: &str = "state/runtime-secrets.json";
    const FILES: &str = "state/files-v3.json";
    const BODIES: &str = "private/v3/";

    pub fn unpack(zip: &mut ZipArchive<File>, archive: &Path, fresh: &Path) -> Result<()> {
        let secrets: Map<String, Value> =
            serde_json::from_slice(&entry(zip, SECRETS)?).map_err(|_| damaged())?;
        let pepper = secrets.get("pepper").and_then(Value::as_str).ok_or_else(damaged)?.trim();
        write_private(&fresh.join(PEPPER), pepper.as_bytes())?;
        write_private(&fresh.join(super::DATABASE), &entry(zip, DATABASE)?)?;
        if zip.index_for_name(FILES).is_none() {
            return Err(Error::integrity(
                "COPY_TOO_OLD",
                "Esa copia es anterior al 16 de diciembre de 2026 y no trae la lista de sus archivos.",
            ));
        }
        let list = entry(zip, FILES)?;
        if zip.comment() != sha256(&list).as_bytes() {
            return Err(damaged());
        }
        let list: BTreeMap<String, String> =
            serde_json::from_slice(&list).map_err(|_| damaged())?;
        for (name, key) in list {
            let digest = key.strip_prefix(BODIES).and_then(|key| key.split_once('-'));
            let Some((_, digest)) = digest.filter(|_| allowed(&name)) else {
                return Err(damaged());
            };
            let body = body(archive, &key).ok_or_else(|| {
                Error::missing(
                    "COPY_FILES_MISSING",
                    format!("Junto a esa copia falta la carpeta {BODIES} con sus archivos."),
                )
            })?;
            if super::pour(body, &mut private(&fresh.join(&name))?)? != digest {
                return Err(damaged());
            }
        }
        Ok(())
    }

    /// The bucket keeps the checkpoint in `state` and the bodies in `private`, side by side.
    fn body(archive: &Path, key: &str) -> Option<File> {
        archive.ancestors().skip(1).take(2).find_map(|root| File::open(root.join(key)).ok())
    }
}

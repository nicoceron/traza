//! Folders of private files.

use std::{
    fs,
    io::ErrorKind,
    path::{Path, PathBuf},
};

use crate::Result;

/// What a folder has. Nothing, when it is not there.
pub fn inside(folder: &Path) -> Result<Vec<PathBuf>> {
    match fs::read_dir(folder) {
        Ok(found) => Ok(found.map(|entry| entry.map(|it| it.path())).collect::<Result<_, _>>()?),
        Err(error) if matches!(error.kind(), ErrorKind::NotFound | ErrorKind::NotADirectory) => {
            Ok(Vec::new())
        }
        Err(error) => Err(error.into()),
    }
}

/// Removes a folder and counts the files that were in it. A link is removed, never followed.
pub fn clear(folder: &Path) -> Result<u64> {
    if !fs::symlink_metadata(folder).is_ok_and(|found| found.is_dir()) {
        return Ok(0);
    }
    let mut files = 0;
    for path in inside(folder)? {
        if fs::symlink_metadata(&path)?.is_dir() {
            files += clear(&path)?;
        } else {
            fs::remove_file(&path)?;
            files += 1;
        }
    }
    fs::remove_dir(folder)?;
    Ok(files)
}

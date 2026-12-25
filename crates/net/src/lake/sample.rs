//! Made-up tables for the demonstration, for development and for the browser tests.
//!
//! A sample file is JSON: `{"dataset", "name", "columns": [[name, type]], "rows": [{…}]}`.
//! Everything read from it says it is a sample.

use serde::Deserialize;
use serde_json::{Map, Value};
use traza_kit::{At, Error, Result, sha256};

use super::{Kind, Lake, Manifest};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct File {
    dataset: String,
    name: String,
    columns: Vec<(String, String)>,
    #[serde(default)]
    index: Vec<String>,
    rows: Vec<Map<String, Value>>,
}

impl Lake {
    /// Stores a sample table. A real downloaded table is never replaced.
    pub fn load_sample(&self, text: &str) -> Result<()> {
        let file: File = serde_json::from_str(text)
            .map_err(|error| Error::internal(format!("sample table: {error}")))?;
        // A damaged copy is worth nothing, so the sample may take its place.
        if matches!(self.local(&file.dataset), Ok(Some(table)) if !table.manifest.sample) {
            return Ok(());
        }
        for column in file.rows.iter().flat_map(|row| row.keys()) {
            if !file.columns.iter().any(|(name, _)| name == column) {
                return Err(Error::internal(format!("sample {}: column {column}", file.dataset)));
            }
        }
        let digest = sha256(text);
        let now = At::now();
        let mut loader = self.loader(Manifest {
            dataset: file.dataset,
            name: file.name,
            generation: format!("sample-{}", &digest[..12]),
            started_at: now,
            finished_at: None,
            source_updated_at: Some(now),
            columns: file
                .columns
                .iter()
                .map(|(name, kind)| (name.clone(), Kind::of(kind)))
                .collect(),
            excluded: Vec::new(),
            rows: 0,
            expected: Some(file.rows.len() as u64),
            sha256: String::new(),
            sample: true,
        })?;
        loader.append(&file.rows, &digest)?;
        loader.index(&file.index)?;
        self.publish(loader)?;
        Ok(())
    }
}

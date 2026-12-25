//! Editions of the city layers that this installation keeps.

use serde_json::Value;
use traza_kit::{Error, Result, digest};
use traza_net::{
    Lake, Select,
    lake::{Manifest, all, eq},
};

/// The list that the maps keep of their editions.
const LIST: &str = "geo-layers";

/// The edition of a layer that maps use.
#[derive(Debug, Clone)]
pub struct Edition {
    pub revision: String,
    /// Digest of the record that was published with it.
    pub manifest_sha256: String,
    pub dataset: String,
    /// `None` when its file is gone or cannot be opened.
    pub table: Option<Manifest>,
}

pub(crate) fn damaged() -> Error {
    Error::unavailable(
        "TABLE_DAMAGED",
        "El archivo guardado de esta capa se dañó o ya no está. Hay que descargarla de nuevo.",
    )
}

pub fn in_use(lake: &Lake, layer: &str) -> Result<Option<Edition>> {
    let Some(list) = lake.local(LIST)? else { return Ok(None) };
    let select = Select::from(LIST)
        .columns(["revision_id", "dataset", "manifest"])
        .filter(all([eq("layer_id", layer), eq("current", "true")]))
        .limit(1);
    let rows = list.select(&select)?;
    let Some((revision, dataset)) =
        rows.first().and_then(|row| Some((row.string("revision_id")?, row.string("dataset")?)))
    else {
        return Ok(None);
    };
    let record: Option<Value> = rows
        .first()
        .and_then(|row| row.text("manifest"))
        .and_then(|text| serde_json::from_str(text).ok());
    let sealed = record.as_ref().and_then(|record| record["sha256"].as_str());
    let table = lake.local(&dataset).unwrap_or_else(|error| {
        tracing::warn!(%error, dataset, "the edition in use cannot be opened");
        None
    });
    Ok(Some(Edition {
        manifest_sha256: sealed.map_or_else(|| digest(&record), str::to_owned),
        table: table.map(|table| table.manifest.clone()),
        revision,
        dataset,
    }))
}

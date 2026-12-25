//! Sealed answers to searches. A person picks records from one of them and the case keeps them
//! exactly as they were, without asking the source again.

use chrono::TimeDelta;
use traza_cases::buyer::{BuyerScope, Snapshot};
use traza_db::Tx;
use traza_kit::{Error, Result, digest};
use traza_net::Lake;

use crate::portal;

/// How long a search answers with what it already read.
const CURRENT: TimeDelta = TimeDelta::hours(6);
/// How long a person has to save something from a search.
const KEPT: TimeDelta = TimeDelta::days(30);

/// Keeps an answer. `sample` tells whether it came from made-up data, because then it only
/// answers while this installation shows that data.
pub fn save(tx: &Tx, snapshot: &Snapshot, sample: bool) -> Result<()> {
    tx.run(
        "INSERT INTO market_buyer_snapshot
         (snapshot_id, scope_sha256, sample, stored_at, payload_json) VALUES (?, ?, ?, ?, ?)
         ON CONFLICT (snapshot_id) DO UPDATE SET stored_at = excluded.stored_at",
        (
            &snapshot.snapshot_id,
            digest(&snapshot.scope),
            sample,
            tx.now().stamp(),
            serde_json::to_string(snapshot)?,
        ),
    )?;
    Ok(())
}

/// The latest answer to exactly this search, while it is current.
pub fn current(tx: &Tx, lake: &Lake, scope: &BuyerScope) -> Result<Option<Snapshot>> {
    let sample = portal::sample(lake, scope.stage.dataset());
    let text: Option<String> = tx.one(
        "SELECT payload_json FROM market_buyer_snapshot
         WHERE scope_sha256 = ? AND sample = ? AND stored_at > ? ORDER BY stored_at DESC LIMIT 1",
        (digest(scope), sample, (tx.now() - CURRENT).stamp()),
        |row| row.get(0),
    )?;
    text.map(|text| read(&text)).transpose()
}

/// One answer by its identifier, checked against the digests that name it.
pub fn find(tx: &Tx, lake: &Lake, id: &str) -> Result<Snapshot> {
    let named = id.strip_prefix("bd-").is_some_and(|hash| traza_kit::Digest::new(hash).is_ok());
    if !named {
        return Err(Error::invalid("BUYER_SNAPSHOT_ID_INVALID", "Esa búsqueda no existe."));
    }
    let gone = || {
        Error::missing(
            "BUYER_SNAPSHOT_NOT_FOUND",
            "Esa búsqueda ya no está guardada. Vuelve a buscar y elige de nuevo.",
        )
    };
    let found: Option<(String, bool)> = tx.one(
        "SELECT payload_json, sample FROM market_buyer_snapshot WHERE snapshot_id = ?",
        [id],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    let (text, sample) = found.ok_or_else(gone)?;
    let snapshot = read(&text)?;
    if snapshot.snapshot_id != id {
        return Err(altered());
    }
    if sample != portal::sample(lake, &snapshot.dataset_id) {
        return Err(gone());
    }
    Ok(snapshot)
}

fn read(text: &str) -> Result<Snapshot> {
    let snapshot: Snapshot = serde_json::from_str(text).map_err(|_| altered())?;
    let sealed = snapshot.clone().seal()?;
    if sealed == snapshot { Ok(snapshot) } else { Err(altered()) }
}

fn altered() -> Error {
    Error::integrity("BUYER_SNAPSHOT_INTEGRITY", "La búsqueda guardada no se pudo comprobar.")
}

/// Whether some search is old enough to be forgotten.
pub fn any_old(tx: &Tx) -> Result<bool> {
    let before = (tx.now() - KEPT).stamp();
    tx.exists("SELECT 1 FROM market_buyer_snapshot WHERE stored_at < ?", [before])
}

/// Forgets searches nobody saved anything from in a month.
pub fn forget_old(tx: &Tx) -> Result<()> {
    let before = (tx.now() - KEPT).stamp();
    tx.run("DELETE FROM market_buyer_snapshot WHERE stored_at < ?", [before])?;
    Ok(())
}

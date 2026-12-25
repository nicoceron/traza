//! Questions in SQL that somebody wants to ask again. Everybody in the workspace who may ask
//! sees them and may improve them.

use serde::{Deserialize, Serialize};
use traza_db::{Event, Key, Tx};
use traza_kit::{At, Error, Result, Str, digest};

use super::{EXECUTE, Sql};

/// Questions that one workspace keeps.
const MOST: i64 = 500;

pub type Title = Str<1, 120>;

#[derive(Debug, Clone)]
pub struct Saved {
    pub query_id: String,
    pub title: String,
    pub sql: String,
    pub version: i64,
    pub updated_at: At,
}

/// What a person saves.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Draft {
    pub title: Title,
    pub sql: Sql,
}

const COLUMNS: &str = "query_id, title, sql, version, updated_at";

fn read(row: &traza_kit::rusqlite::Row<'_>) -> traza_kit::rusqlite::Result<Saved> {
    Ok(Saved {
        query_id: row.get(0)?,
        title: row.get(1)?,
        sql: row.get(2)?,
        version: row.get(3)?,
        updated_at: row.get(4)?,
    })
}

/// All of them, by their title.
pub fn list(tx: &Tx) -> Result<Vec<Saved>> {
    tx.require(EXECUTE)?;
    let ask =
        format!("SELECT {COLUMNS} FROM saved_query WHERE tenant_id=? ORDER BY title, query_id");
    tx.all(&ask, [tx.tenant()?], read)
}

pub fn get(tx: &Tx, id: &str) -> Result<Saved> {
    tx.require(EXECUTE)?;
    let ask = format!("SELECT {COLUMNS} FROM saved_query WHERE tenant_id=? AND query_id=?");
    tx.one(&ask, [tx.tenant()?, id], read)?.ok_or_else(missing)
}

fn missing() -> Error {
    Error::missing("SAVED_QUERY_NOT_FOUND", "Esa consulta no existe o alguien la borró.")
}

/// Keeps a question under a name and gives its address.
pub fn save(tx: &Tx, key: &Key, draft: &Draft) -> Result<String> {
    tx.require(EXECUTE)?;
    tx.once(key, "query.save", draft, || {
        let count = "SELECT count(*) FROM saved_query WHERE tenant_id=?";
        if tx.count(count, [tx.tenant()?])? >= MOST {
            return Err(Error::conflict(
                "SAVED_QUERIES_FULL",
                format!("Ya hay {MOST} consultas guardadas. Borra alguna que no uses."),
            ));
        }
        let id = tx.id("sql");
        tx.run(
            "INSERT INTO saved_query VALUES (?,?,?,?,1,?,?,?)",
            (tx.tenant()?, &id, &draft.title, &draft.sql, tx.principal_id()?, tx.now(), tx.now()),
        )?;
        told(tx, "query.saved", &id, &draft.sql)?;
        Ok(id)
    })
}

/// Puts a newer text in place of the one that the person had in view.
pub fn change(tx: &Tx, key: &Key, id: &str, version: i64, draft: &Draft) -> Result<()> {
    tx.require(EXECUTE)?;
    tx.once(key, "query.change", &(id, version, draft), || {
        if get(tx, id)?.version != version {
            return Err(Error::conflict(
                "SAVED_QUERY_CHANGED",
                "Alguien cambió esta consulta mientras la editabas. Guárdala con otro nombre o recarga la página.",
            ));
        }
        tx.run(
            "UPDATE saved_query SET title=?, sql=?, version=version+1, updated_at=? \
             WHERE tenant_id=? AND query_id=?",
            (&draft.title, &draft.sql, tx.now(), tx.tenant()?, id),
        )?;
        told(tx, "query.changed", id, &draft.sql)
    })
}

pub fn remove(tx: &Tx, key: &Key, id: &str) -> Result<()> {
    tx.require(EXECUTE)?;
    tx.once(key, "query.remove", &id, || {
        let gone = "DELETE FROM saved_query WHERE tenant_id=? AND query_id=?";
        tx.run_one(gone, (tx.tenant()?, id), missing)?;
        tx.audit(Event::new("query.removed", EXECUTE, "saved_query", id))?;
        Ok(())
    })
}

fn told(tx: &Tx, kind: &str, id: &str, sql: &Sql) -> Result<()> {
    tx.audit(Event::new(kind, EXECUTE, "saved_query", id).meta("sql_sha256", digest(sql)))?;
    Ok(())
}

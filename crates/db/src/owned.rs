//! Everything that a workspace has in the database. It is found in the database itself, so a
//! table that somebody adds one day is never forgotten when a workspace leaves.

use std::collections::BTreeSet;

use traza_kit::{Error, Result};

use crate::Tx;

/// The rows of one table that belong to a workspace.
#[derive(Debug, Clone)]
pub struct Owned {
    pub table: String,
    /// The condition that chooses them. Its only parameter, `?1`, is the workspace.
    pub rows: String,
    /// The tables that say which ones they are, when they do not name the workspace themselves.
    under: Vec<String>,
}

/// A reference to another table: its name, and the columns here and there.
struct Link {
    to: String,
    columns: Vec<(String, String)>,
}

fn quoted(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}

fn links(tx: &Tx, table: &str) -> Result<Vec<Link>> {
    let mut links: Vec<Link> = Vec::new();
    let sql =
        "SELECT id, \"table\", \"from\", \"to\" FROM pragma_foreign_key_list(?) ORDER BY id, seq";
    let mut last = None;
    for (id, to, from, there) in tx.all(sql, [table], |row| {
        // Without a name there, it is the key of the other table, which is called the same.
        let from: String = row.get(2)?;
        let there = row.get::<_, Option<String>>(3)?.unwrap_or_else(|| from.clone());
        Ok((row.get::<_, i64>(0)?, row.get::<_, String>(1)?, from, there))
    })? {
        if last != Some(id) {
            links.push(Link { to, columns: Vec::new() });
            last = Some(id);
        }
        if let Some(link) = links.last_mut() {
            link.columns.push((from, there));
        }
    }
    Ok(links)
}

/// The rows that name the workspace themselves.
fn direct(tx: &Tx, table: &str, links: &[Link]) -> Result<Vec<String>> {
    let columns: Vec<String> = tx.values("SELECT name FROM pragma_table_info(?)", [table])?;
    let mut naming: BTreeSet<&str> = links
        .iter()
        .filter(|link| link.to == "identity_tenant")
        .flat_map(|link| link.columns.iter().map(|(from, _)| from.as_str()))
        .collect();
    let named = columns.iter().map(String::as_str);
    naming.extend(named.filter(|name| matches!(*name, "tenant_id" | "tenant_scope")));
    Ok(naming.into_iter().map(|column| format!("{} = ?1", quoted(column))).collect())
}

/// The rows that belong to a row of `parent` that belongs to the workspace.
fn under(link: &Link, parent: &Owned) -> String {
    let join = |pick: fn(&(String, String)) -> &String| {
        link.columns.iter().map(|pair| quoted(pick(pair))).collect::<Vec<_>>().join(", ")
    };
    let (here, there) = (join(|pair| &pair.0), join(|pair| &pair.1));
    format!("({here}) IN (SELECT {there} FROM {} WHERE {})", quoted(&parent.table), parent.rows)
}

/// Every table with something of a workspace. A table comes after the ones it hangs from.
pub fn owned(tx: &Tx) -> Result<Vec<Owned>> {
    let tables: Vec<String> = tx.values(
        "SELECT name FROM sqlite_schema WHERE type = 'table' AND sql NOT LIKE 'CREATE VIRTUAL%'
         ORDER BY name",
        [],
    )?;
    let mut found: Vec<Owned> = Vec::new();
    let mut rest = Vec::new();
    for table in tables {
        let links = links(tx, &table)?;
        let direct = direct(tx, &table, &links)?;
        if direct.is_empty() {
            rest.push((table, links));
        } else {
            found.push(Owned { table, rows: direct.join(" OR "), under: Vec::new() });
        }
    }
    // A table that hangs from two waits for both, so that none of its rows is left behind.
    let mut hanging: BTreeSet<String> = BTreeSet::new();
    while let Some((table, _)) = rest.iter().find(|(table, links)| {
        let known = |link: &Link| {
            hanging.contains(&link.to) || found.iter().any(|parent| parent.table == link.to)
        };
        !hanging.contains(table) && links.iter().any(known)
    }) {
        hanging.insert(table.clone());
    }
    rest.retain(|(table, _)| hanging.contains(table));
    while !rest.is_empty() {
        let waits = |(table, links): &(String, Vec<Link>)| {
            links
                .iter()
                .any(|link| link.to != *table && rest.iter().any(|(other, _)| *other == link.to))
        };
        // Tables that hang from each other in a circle would wait for ever.
        let next = rest.iter().position(|table| !waits(table)).unwrap_or(0);
        let (table, links) = rest.swap_remove(next);
        let parent = |link: &Link| found.iter().find(|parent| parent.table == link.to);
        let rows: BTreeSet<String> =
            links.iter().filter_map(|link| Some(under(link, parent(link)?))).collect();
        let above = links.iter().filter_map(parent).map(|parent| parent.table.clone()).collect();
        if !rows.is_empty() {
            let rows = Vec::from_iter(rows).join(" OR ");
            found.push(Owned { table, rows, under: above });
        }
    }
    Ok(found)
}

/// The order in which they are emptied, each one before those that say which rows it has. The
/// ones that do something else when a row goes, such as taking its words out of an index, are
/// emptied while everything they need for it is still here.
fn order<'a>(tx: &Tx, owned: &'a [Owned]) -> Result<Vec<&'a Owned>> {
    let busy: Vec<String> = tx.values(
        "SELECT tbl_name FROM sqlite_schema WHERE type = 'trigger' AND sql LIKE '%AFTER DELETE ON%'",
        [],
    )?;
    let mut first: BTreeSet<&str> = BTreeSet::new();
    for own in owned {
        if busy.contains(&own.table) || own.under.iter().any(|table| first.contains(table.as_str()))
        {
            first.insert(&own.table);
        }
    }
    let (mut now, later): (Vec<_>, Vec<_>) =
        owned.iter().rev().partition(|own| first.contains(own.table.as_str()));
    now.extend(later);
    Ok(now)
}

/// Erases everything that a workspace has in the database, also what is never edited nor removed
/// one by one, and says how many rows each table had. The database overwrites what it erases.
pub fn erase(tx: &Tx, tenant: &str) -> Result<Vec<(String, u64)>> {
    tx.value::<i64>("PRAGMA secure_delete = ON", [])?;
    if tx.value::<i64>("PRAGMA secure_delete", [])? != Some(1) {
        return Err(Error::internal("the database would not overwrite what it erases"));
    }
    tx.run("PRAGMA defer_foreign_keys = ON", [])?;
    let owned = owned(tx)?;
    let guards: Vec<(String, String, String)> = tx.all(
        "SELECT name, tbl_name, sql FROM sqlite_schema
         WHERE type = 'trigger' AND sql LIKE '%BEFORE DELETE ON%' AND sql LIKE '%RAISE(ABORT%'",
        [],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )?;
    let guards: Vec<_> = guards
        .into_iter()
        .filter(|(_, table, _)| owned.iter().any(|own| own.table == *table))
        .collect();
    for (name, _, _) in &guards {
        tx.run(&format!("DROP TRIGGER {}", quoted(name)), [])?;
    }
    let count = |own: &Owned| {
        tx.count(
            &format!("SELECT count(*) FROM {} WHERE {}", quoted(&own.table), own.rows),
            [tenant],
        )
    };
    // Some rows go together with others, so they are counted before any of them does.
    let mut had = Vec::new();
    for own in &owned {
        had.push((own.table.clone(), count(own)? as u64));
    }
    for own in order(tx, &owned)? {
        tx.run(&format!("DELETE FROM {} WHERE {}", quoted(&own.table), own.rows), [tenant])?;
    }
    for own in &owned {
        if count(own)? > 0 {
            return Err(Error::internal(format!(
                "{} still has something of a workspace",
                own.table
            )));
        }
    }
    for (_, _, sql) in &guards {
        tx.run(sql, [])?;
    }
    had.retain(|(_, rows)| *rows > 0);
    Ok(had)
}

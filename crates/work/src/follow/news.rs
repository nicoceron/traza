//! What each look found that was not there before.

use std::collections::HashMap;

use chrono::TimeDelta;
use traza_db::Tx;
use traza_kit::{At, Result, choice, fmt, rusqlite};

use super::READ;
use crate::store;

choice! {
    pub enum What {
        New = "new" => "Nuevo",
        Changed = "changed" => "Cambió",
        /// The ones that a look with too many leaves out.
        More = "more" => "Hay más",
    }
}

/// Something that is different.
#[derive(Debug, Clone)]
pub struct Finding {
    pub kind: What,
    /// What happened: `Abrió un proceso de $ 47,9 millones`, `Cambió la fecha de cierre`.
    pub what: String,
    /// To what it happened, when it is not the thing itself.
    pub title: Option<String>,
    pub detail: Option<String>,
    pub before: Option<String>,
    pub now: Option<String>,
    pub href: Option<String>,
    /// The table that says it.
    pub dataset: String,
    /// It was already there when somebody began to follow.
    pub first: bool,
}

impl Finding {
    pub fn of(dataset: &str) -> Self {
        Self {
            kind: What::New,
            what: String::new(),
            title: None,
            detail: None,
            before: None,
            now: None,
            href: None,
            dataset: dataset.to_owned(),
            first: false,
        }
    }
}

/// A finding and the thing that it is about.
#[derive(Debug, Clone)]
pub struct News {
    pub thing_id: String,
    pub thing: String,
    pub found_at: At,
    pub finding: Finding,
}

/// Which ones to list.
#[derive(Debug, Clone, Copy, Default)]
pub struct Filter<'a> {
    pub made: bool,
    pub thing: Option<&'a str>,
    /// Only what this person follows, since they do.
    pub person: Option<&'a str>,
    /// Only what was found from this moment on.
    pub since: Option<At>,
    /// Leaves out what somebody already found there, and what came before this one.
    pub after: Option<i64>,
}

/// Rows that match a [`Filter`], in the order of `parameters`.
const MATCHING: &str = "FROM follow_news n JOIN follow_thing t ON t.thing_id = n.thing_id
    LEFT JOIN follow_person f ON f.thing_id = n.thing_id AND f.principal_id = ?4
    WHERE n.tenant_id = ?1 AND t.made = ?2 AND (?3 IS NULL OR n.thing_id = ?3)
      AND (?4 IS NULL OR (f.since IS NOT NULL AND (n.first = 1 OR n.found_at >= f.since)))
      AND (?5 IS NULL OR n.found_at >= ?5)
      AND (?6 IS NULL OR (n.news_id > ?6 AND n.first = 0))";

type Parameters<'a> =
    (&'a str, bool, Option<&'a str>, Option<&'a str>, Option<String>, Option<i64>);

impl Filter<'_> {
    fn parameters<'a>(&'a self, tx: &'a Tx) -> Result<Parameters<'a>> {
        let since = self.since.map(At::stamp);
        Ok((tx.tenant()?, self.made, self.thing, self.person, since, self.after))
    }

    pub fn count(&self, tx: &Tx) -> Result<i64> {
        store::scope(tx, READ)?;
        tx.count(&format!("SELECT COUNT(*) {MATCHING}"), self.parameters(tx)?)
    }

    /// The last look first, and inside each one what matters most.
    pub fn list(&self, tx: &Tx, skip: usize, limit: usize) -> Result<Vec<News>> {
        store::scope(tx, READ)?;
        let sql = format!(
            "SELECT n.thing_id, t.title, n.found_at, n.kind, n.what, n.title, n.detail, n.before,
                n.now, n.href, n.dataset, n.first {MATCHING}
             ORDER BY n.found_at DESC, n.news_id LIMIT {limit} OFFSET {skip}"
        );
        tx.all(&sql, self.parameters(tx)?, |row| {
            Ok(News {
                thing_id: row.get(0)?,
                thing: row.get(1)?,
                found_at: row.get(2)?,
                finding: finding(row)?,
            })
        })
    }
}

fn finding(row: &rusqlite::Row<'_>) -> rusqlite::Result<Finding> {
    Ok(Finding {
        kind: row.get(3)?,
        what: row.get(4)?,
        title: row.get(5)?,
        detail: row.get(6)?,
        before: row.get(7)?,
        now: row.get(8)?,
        href: row.get(9)?,
        dataset: row.get(10)?,
        first: row.get(11)?,
    })
}

/// How many news each thing had lately.
pub struct Counts(HashMap<String, i64>);

impl Counts {
    /// Days that count.
    const DAYS: i64 = 30;

    pub fn read(tx: &Tx, made: bool) -> Result<Self> {
        let rows = tx.all(
            "SELECT n.thing_id, COUNT(*) FROM follow_news n
             JOIN follow_thing t ON t.thing_id = n.thing_id AND t.made = ?
             WHERE n.tenant_id = ? AND n.found_at >= ? GROUP BY n.thing_id",
            (made, store::scope(tx, READ)?, tx.now() - TimeDelta::days(Self::DAYS)),
            |row| Ok((row.get(0)?, row.get(1)?)),
        )?;
        Ok(Self(rows.into_iter().collect()))
    }

    /// `3 este mes`, `Ninguna este mes`
    pub fn said(&self, thing: &str) -> String {
        match self.0.get(thing) {
            None => "Ninguna este mes".into(),
            Some(count) => format!("{} este mes", fmt::int(*count)),
        }
    }
}

/// Keeps what a look found.
pub fn keep(tx: &Tx, thing: &str, findings: &[Finding]) -> Result<()> {
    for one in findings {
        tx.run(
            "INSERT INTO follow_news (tenant_id, thing_id, found_at, kind, what, title, detail,
                before, now, href, dataset, first)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tx.tenant()?,
                thing,
                tx.now(),
                one.kind,
                &one.what,
                &one.title,
                &one.detail,
                &one.before,
                &one.now,
                &one.href,
                &one.dataset,
                one.first,
            ),
        )?;
    }
    Ok(())
}

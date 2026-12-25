//! What changes for readers when one version of the directory replaces another.

use std::collections::BTreeMap;

use traza_kit::{At, Result};
use traza_net::{
    Select,
    lake::{Kind, LocalTable},
};

use crate::reader::COMPANIES;

/// Rows read at a time.
const PAGE: u32 = 50_000;
/// Companies that the page names in each list.
const NAMED: usize = 15;

pub struct Side {
    pub rows: u64,
    pub companies: usize,
    /// First and last year that the publication covers.
    pub years: Option<(i64, i64)>,
    pub downloaded_at: At,
    pub updated_at: Option<At>,
    pub sample: bool,
    names: BTreeMap<String, (i64, String)>,
}

/// Companies that share one kind of change, with a few of them by name.
#[derive(Default)]
pub struct Group {
    pub count: usize,
    pub named: Vec<Company>,
}

pub struct Company {
    pub nit: String,
    pub name: String,
    /// The name it had, when that is what changed.
    pub before: Option<String>,
}

pub struct Comparison {
    pub now: Side,
    pub next: Side,
    pub arriving: Group,
    pub leaving: Group,
    pub renamed: Group,
    /// Columns that only one of the two has.
    pub new_columns: Vec<String>,
    pub lost_columns: Vec<String>,
    /// Columns that stopped holding what they held.
    pub retyped: Vec<String>,
}

impl Comparison {
    pub fn same_companies(&self) -> bool {
        self.arriving.count + self.leaving.count + self.renamed.count == 0
    }
}

impl Side {
    pub fn read(table: &LocalTable) -> Result<Self> {
        let mut names: BTreeMap<String, (i64, String)> = BTreeMap::new();
        let mut years: Option<(i64, i64)> = None;
        for page in 0.. {
            let rows = table.select(
                &Select::from(COMPANIES.dataset)
                    .columns(["nit", "raz_n_social", "a_o_de_corte"])
                    .asc("nit")
                    .asc("a_o_de_corte")
                    .limit(PAGE)
                    .offset(page * PAGE),
            )?;
            for row in &rows {
                let (Some(nit), Some(name)) = (row.integer("nit"), row.text("raz_n_social")) else {
                    continue;
                };
                let year = row.integer("a_o_de_corte").unwrap_or_default();
                years =
                    Some(years.map_or((year, year), |(from, to)| (from.min(year), to.max(year))));
                // Years come in order, so the newest name of each company stays.
                names.insert(nit.to_string(), (year, name.to_owned()));
            }
            if rows.evidence.complete {
                break;
            }
        }
        let manifest = &table.manifest;
        Ok(Self {
            rows: manifest.rows,
            companies: names.len(),
            years,
            downloaded_at: manifest.finished_at.unwrap_or(manifest.started_at),
            updated_at: manifest.source_updated_at,
            sample: manifest.sample,
            names,
        })
    }
}

impl Group {
    fn add(&mut self, nit: &str, name: &str, before: Option<&str>) {
        self.count += 1;
        if self.named.len() < NAMED {
            self.named.push(Company {
                nit: nit.into(),
                name: name.into(),
                before: before.map(Into::into),
            });
        }
    }
}

/// Compares the table that people read now with the one that would replace it.
pub fn compare(now: &LocalTable, next: &LocalTable) -> Result<Comparison> {
    let (before, after) = (Side::read(now)?, Side::read(next)?);
    let (mut arriving, mut leaving, mut renamed) =
        (Group::default(), Group::default(), Group::default());
    for (nit, (_, name)) in &after.names {
        match before.names.get(nit) {
            None => arriving.add(nit, name, None),
            Some((_, old)) if old != name => renamed.add(nit, name, Some(old)),
            Some(_) => {}
        }
    }
    for (nit, (_, name)) in &before.names {
        if !after.names.contains_key(nit) {
            leaving.add(nit, name, None);
        }
    }
    let columns = |table: &LocalTable| -> BTreeMap<String, Kind> {
        table.manifest.columns.iter().cloned().collect()
    };
    let (old, new) = (columns(now), columns(next));
    Ok(Comparison {
        new_columns: new.keys().filter(|name| !old.contains_key(*name)).cloned().collect(),
        lost_columns: old.keys().filter(|name| !new.contains_key(*name)).cloned().collect(),
        retyped: old
            .iter()
            .filter(|(name, kind)| new.get(*name).is_some_and(|now| now != *kind))
            .map(|(name, _)| name.clone())
            .collect(),
        now: before,
        next: after,
        arriving,
        leaving,
        renamed,
    })
}

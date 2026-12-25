//! What the search box finds here: private lists by name, never who is in them.

use traza_kit::{Result, fmt};
use traza_web::{Caller, Finder, Hit};

use crate::lists;

pub struct Lists;

impl Finder for Lists {
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        if !caller.can("private_list:read") || caller.viewer.tenant.is_none() {
            return Ok(Vec::new());
        }
        let found = caller.read(|tx| lists::named(tx, query, limit))?;
        Ok(found
            .into_iter()
            .map(|card| Hit {
                group: "Listas propias",
                title: card.metadata.name.to_string(),
                detail: format!(
                    "{}, {}",
                    card.metadata.purpose_code.label(),
                    fmt::count(card.active_entries, "entrada", "entradas")
                ),
                href: format!("/lists/{}", card.list_id),
            })
            .collect())
    }
}

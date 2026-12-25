//! Answers the search box with sources and with descriptions of their data.

use traza_kit::{
    Result,
    text::{fold, words},
};
use traza_web::{Caller, Finder, Hit};

use crate::{catalog, contract, ui};

pub(crate) struct Find;

impl Finder for Find {
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        let mut hits = Vec::new();
        if caller.can("source:operate") {
            let found = catalog::ALL.iter().filter(|binding| matches(query, binding.label));
            hits.extend(found.map(|binding| Hit {
                group: "Fuentes",
                title: binding.label.into(),
                detail: binding.description.into(),
                href: ui::href(&binding.capability_id),
            }));
        }
        if caller.can("semantics:review") {
            let found = contract::all().iter().filter(|contract| matches(query, &contract.title));
            hits.extend(found.map(|contract| Hit {
                group: "Significado de los datos",
                title: contract.title.clone(),
                detail: contract.publisher.clone(),
                href: ui::meaning_href(&contract.mapping_id),
            }));
        }
        hits.truncate(limit);
        Ok(hits)
    }
}

/// Every word of the question is in the text, whatever its accents and capitals.
pub(crate) fn matches(query: &str, text: &str) -> bool {
    let text = fold(text);
    words(query).iter().all(|word| text.contains(word))
}

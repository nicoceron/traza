//! Answers the search box with sources, descriptions of their data and the pages about both.

use traza_kit::{
    Result,
    text::{mentions, words},
};
use traza_web::{Caller, Finder, Hit};

use crate::{capability, catalog, contract, ui};

pub(crate) struct Find;

/// A page, who may open it and the words that people use when they look for it.
struct Place {
    title: &'static str,
    detail: &'static str,
    href: &'static str,
    permission: &'static str,
    words: &'static str,
}

const PLACES: [Place; 3] = [
    Place {
        title: "Estado de las fuentes",
        detail: "Cuáles responden y cuáles están en pausa",
        href: "/source-operations",
        permission: "source:operate",
        words: "estado de las fuentes pausa pausar capas versiones directorio",
    },
    Place {
        title: "Significado de los datos",
        detail: "Descripciones por revisar",
        href: "/meaning-review",
        permission: "semantics:review",
        words: "significado de los datos descripciones revisar aprobar campos unidades",
    },
    Place {
        title: "Consumo",
        detail: "Cuánto se ha usado y qué límites hay",
        href: "/usage",
        permission: "usage:read",
        words: "consumo uso limites presupuesto gasto verificaciones intentos",
    },
];

impl Finder for Find {
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        if words(query).is_empty() {
            return Ok(Vec::new());
        }
        let places = PLACES
            .iter()
            .filter(|place| caller.can(place.permission) && mentions(place.words, query));
        let mut hits: Vec<Hit> = places
            .map(|place| Hit {
                group: "Fuentes y consumo",
                title: place.title.into(),
                detail: place.detail.into(),
                href: place.href.into(),
            })
            .collect();
        if caller.can("source:operate") {
            hits.extend(sources(caller, query, limit)?);
        }
        if caller.can("semantics:review") {
            let found = contract::all().iter().filter(|contract| mentions(&contract.title, query));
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

/// Sources with how they are now, which is what somebody who runs them looks for.
fn sources(caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
    let found = catalog::ALL.iter().filter(|binding| mentions(binding.label, query)).take(limit);
    caller.read(|tx| {
        found
            .map(|binding| {
                let serving = capability::serving(tx, &binding.capability_id)?;
                Ok(Hit {
                    group: "Fuentes y consumo",
                    title: binding.label.into(),
                    detail: serving.state.label().into(),
                    href: ui::href(&binding.capability_id),
                })
            })
            .collect()
    })
}

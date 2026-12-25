//! Answers the search box with the pages of help and with what the person asked.

use traza_kit::{
    Result,
    text::{mentions, words},
};
use traza_web::{Caller, Finder, Hit};

use crate::{acting::Acting, support, ui::href};

pub(crate) struct Find;

/// Pages of help and the words that people use when they look for them.
const PAGES: [(&str, &str, &str, &str); 4] = [
    (
        "Pedir ayuda",
        "Cuéntale el problema a quien puede resolverlo",
        "/support/nueva",
        "pedir ayuda soporte problema error falla contacto escribir",
    ),
    (
        "Cómo está Traza ahora",
        "Fuentes en pausa y partes que no funcionan",
        "/support",
        "ayuda soporte estado servicio traza funciona caida pausa fuentes",
    ),
    (
        "Lo que falló",
        "Páginas, acciones y consultas que no terminaron bien",
        "/support/fallas",
        "lo que fallo fallas errores problemas ayuda soporte",
    ),
    (
        "Sugerencias",
        "Qué cambiarías de Traza",
        "/sugerencias",
        "sugerencias sugerir ideas mejorar cambio propuesta comentarios",
    ),
];
/// Requests of the person that a search goes through.
const RECENT: usize = 50;

impl Finder for Find {
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        if words(query).is_empty() || !caller.can("support:write") {
            return Ok(Vec::new());
        }
        let pages = PAGES.iter().filter(|(.., known)| mentions(known, query));
        let mut hits: Vec<Hit> = pages
            .map(|(title, detail, href, _)| Hit {
                group: "Ayuda",
                title: (*title).into(),
                detail: (*detail).into(),
                href: (*href).into(),
            })
            .collect();
        let mine = caller.read(|tx| support::mine(&Acting::own(tx)?, None, RECENT))?;
        let mine = mine.items.iter().filter(|request| mentions(&request.submission.summary, query));
        hits.extend(mine.map(|request| Hit {
            group: "Ayuda",
            title: request.submission.summary.to_string(),
            detail: format!("Solicitud de ayuda, {}", request.status.label().to_lowercase()),
            href: href(&request.request_id),
        }));
        hits.truncate(limit);
        Ok(hits)
    }
}

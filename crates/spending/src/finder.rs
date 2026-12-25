//! The accounts of a place in the search box, for who asks about its money.

use traza_kit::{Result, text::words};
use traza_territory::places;
use traza_web::{Caller, Finder, Hit};

use crate::body;

const GROUP: &str = "Dinero público";

/// Words of a question about public money, without accents.
const ABOUT: [&str; 10] = [
    "cuentas",
    "dinero",
    "ejecucion",
    "gasta",
    "gasto",
    "gastos",
    "inversion",
    "pago",
    "plata",
    "presupuesto",
];
/// Words that join the others.
const JOINING: [&str; 10] =
    ["de", "del", "en", "la", "el", "municipio", "alcaldia", "departamento", "gobernacion", "que"];

pub struct Money;

impl Finder for Money {
    fn find(&self, caller: &Caller, text: &str, limit: usize) -> Result<Vec<Hit>> {
        if !caller.can("geography:read") {
            return Ok(Vec::new());
        }
        let typed = words(text);
        let (about, rest): (Vec<String>, Vec<String>) =
            typed.into_iter().partition(|word| ABOUT.contains(&word.as_str()));
        if about.is_empty() {
            return Ok(Vec::new());
        }
        let rest: Vec<String> =
            rest.into_iter().filter(|word| !JOINING.contains(&word.as_str())).collect();
        if rest.is_empty() {
            return Ok(vec![Hit {
                group: GROUP,
                title: "En qué gastan los municipios".into(),
                detail: "Lo que cada uno comprometió y pagó".into(),
                href: "/markets/dinero".into(),
            }]);
        }
        let mut found: Vec<Hit> = Vec::new();
        for place in places::find(&rest.join(" "), limit) {
            let href = body::href(place);
            if !found.iter().any(|known| known.href == href) {
                found.push(Hit {
                    group: GROUP,
                    title: format!("En qué gasta {}", body::reporting(place).full()),
                    detail: "Lo que comprometió y pagó, y sus proyectos".into(),
                    href,
                });
            }
        }
        Ok(found)
    }
}

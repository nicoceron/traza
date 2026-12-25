//! What the address of a buyer page says: the search, its order and the part being looked at.
//! Everything is there, so a search can be shared or kept as a bookmark.

use serde::Deserialize;
use traza_kit::{Error, Result, Str, unchecked};
use traza_reports::tabular::Format;
use traza_web::Req;
use url::form_urlencoded::Serializer;

use super::parts::inside;
use crate::{
    buyers::{
        rhythm::Month,
        search::{Order, Search},
    },
    life::Shift,
    places,
    unspsc::Class,
};

traza_kit::choice! {
    /// Moment of a public purchase.
    pub enum Stage {
        Buyers = "compradores" => "Compradores",
        Processes = "procesos" => "Procesos abiertos",
        Plans = "planes" => "Planes de compra",
    }
}

/// Years that a search covers when nobody says otherwise. Three show a yearly rhythm.
pub const YEARS: i32 = 3;

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Address {
    #[serde(default)]
    pub q: Str<0, 120>,
    pub familia: Option<Str<1, 12>>,
    pub dep: Option<Str<1, 2>>,
    pub anios: Option<i32>,
    /// Activity of the person's own company, to find which categories it sells.
    #[serde(default)]
    pub actividad: Str<0, 120>,
    pub orden: Option<Order>,
    pub etapa: Option<Stage>,
    /// Only the contracts that changed in one way after they were signed.
    pub cambio: Option<Shift>,
    pub pagina: Option<usize>,
    /// How a file of the list is written.
    pub formato: Option<Format>,
}
unchecked!(Address);

impl Address {
    pub fn search(&self) -> Result<Search> {
        let class = match self.familia.as_deref() {
            None => None,
            Some(code) => Some(
                Class::parse(code)
                    .ok_or_else(|| Error::validation(Some("familia".into()), "CATEGORY_INVALID"))?,
            ),
        };
        if self.dep.as_deref().is_some_and(|code| places::department(code).is_none()) {
            return Err(Error::validation(Some("dep".into()), "BUYER_DEPARTMENT_INVALID"));
        }
        Ok(Search {
            text: self.q.to_string(),
            class,
            department: self.dep.as_ref().map(ToString::to_string),
            years: self.anios.unwrap_or(YEARS).clamp(1, 5),
        })
    }

    pub fn stage(&self) -> Stage {
        self.etapa.unwrap_or(Stage::Buyers)
    }

    pub fn order(&self) -> Order {
        self.orden.unwrap_or(Order::Soon)
    }

    /// The same search in another page, with other parameters added.
    pub fn link(&self, path: &str, more: &[(&str, &str)]) -> String {
        let mut query = Serializer::new(String::new());
        if !self.q.is_empty() {
            query.append_pair("q", &self.q);
        }
        for (name, value) in [("familia", self.familia.as_deref()), ("dep", self.dep.as_deref())] {
            if let Some(value) = value {
                query.append_pair(name, value);
            }
        }
        if let Some(years) = self.anios {
            query.append_pair("anios", &years.to_string());
        }
        for (name, value) in more {
            query.append_pair(name, value);
        }
        let query = query.finish();
        if query.is_empty() { path.to_owned() } else { format!("{path}?{query}") }
    }

    /// Address of one part of the search. The part being looked at keeps its own address, with
    /// its page and order.
    pub fn part(&self, stage: Stage) -> String {
        let here = Req::current().filter(|_| stage == self.stage());
        match here {
            Some(req) if !req.query.is_empty() => format!("{}?{}", req.path, req.query),
            _ if stage == Stage::Buyers => self.link("/customers", &[]),
            _ => self.link("/customers", &[("etapa", stage.as_str())]),
        }
    }
}

/// What is being bought, to complete a sentence: the words, or the category without them.
pub fn topic(search: &Search) -> String {
    match &search.class {
        Some(class) if search.text.trim().is_empty() => inside(&class.name()),
        _ => inside(search.text.trim()),
    }
}

/// What the search covers, as one line: `Útiles de oficina, en Antioquia, desde enero de 2024`.
pub fn coverage(search: &Search) -> String {
    let class = search.class.as_ref().map_or_else(|| "Todas las categorías".into(), Class::name);
    let place = place(search);
    let place = if place.is_empty() { " en todo el país".into() } else { place };
    format!("{class},{place}, {}", since(search))
}

/// Where the search looks: `en Antioquia`, or nothing for the whole country.
pub fn place(search: &Search) -> String {
    let name = search.department.as_deref().and_then(places::department);
    name.map(|name| format!(" en {name}")).unwrap_or_default()
}

/// `desde enero de 2024`, `en los últimos 12 meses`
pub fn since(search: &Search) -> String {
    if search.years <= 1 {
        return "en los últimos 12 meses".into();
    }
    format!("desde {}", Month::of(search.since()).long())
}

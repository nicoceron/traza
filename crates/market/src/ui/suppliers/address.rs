//! What the address of a supplier search says: the words, the view and the companies already
//! chosen. Everything is there, so a search can be shared or kept as a bookmark.

use serde::Deserialize;
use traza_kit::{Error, Identifier, Result, Str, unchecked};
use traza_reports::tabular::Format;
use traza_web::Req;
use url::form_urlencoded::Serializer;

use crate::{
    buyers::search::Search,
    ciiu,
    companies::{Asked, sellers::Order},
    names::Name,
    places,
    ui::address::YEARS,
    unspsc::Class,
};

traza_kit::choice! {
    /// Where the companies of a list come from.
    pub enum View {
        Sold = "ventas" => "Ya lo vendieron al Estado",
        Named = "nombre" => "Se llaman así",
        Trade = "actividad" => "Tienen esa actividad",
    }
}

traza_kit::choice! {
    /// What a company is wanted for.
    pub enum Purpose {
        Compare = "comparar" => "Comparar",
        Verify = "verificar" => "Verificar",
    }
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Address {
    #[serde(default)]
    pub q: Str<0, 120>,
    pub vista: Option<View>,
    pub para: Option<Purpose>,
    /// Companies already chosen to compare, by one of their descriptions.
    #[serde(default)]
    pub empresa: Vec<Identifier>,
    pub familia: Option<Str<1, 12>>,
    /// Department of the entities that bought.
    pub dep: Option<Str<1, 2>>,
    pub anios: Option<i32>,
    pub orden: Option<Order>,
    /// One activity among the ones that the words stand for.
    pub actividad: Option<Str<1, 4>>,
    /// Chamber of commerce, as the registry writes it.
    pub camara: Option<Str<1, 80>>,
    pub pagina: Option<usize>,
    /// How a file of the list is written.
    pub formato: Option<Format>,
    /// The previous application opened a company this way.
    pub candidate: Option<Str<1, 160>>,
}
unchecked!(Address);

impl Address {
    pub fn text(&self) -> &str {
        self.q.trim()
    }

    pub fn is_empty(&self) -> bool {
        self.text().is_empty() && self.familia.is_none() && self.actividad.is_none()
    }

    /// The words as a product or a service, in the contracts of the State.
    pub fn search(&self) -> Result<Search> {
        let wrong = |field: &str, code| Error::validation(Some(field.into()), code);
        let class = match self.familia.as_deref() {
            None => None,
            Some(code) => {
                Some(Class::parse(code).ok_or_else(|| wrong("familia", "CATEGORY_INVALID"))?)
            }
        };
        if self.dep.as_deref().is_some_and(|code| places::department(code).is_none()) {
            return Err(wrong("dep", "BUYER_DEPARTMENT_INVALID"));
        }
        Ok(Search {
            text: self.q.to_string(),
            class,
            department: self.dep.as_ref().map(ToString::to_string),
            years: self.anios.unwrap_or(YEARS).clamp(1, 5),
        })
    }

    /// The words as the name or the number of a company.
    pub fn asked(&self) -> Option<Asked> {
        Asked::parse(self.text()).ok()
    }

    /// What is wrong with a number that is neither the one of a company nor an activity.
    pub fn wrong_number(&self) -> Option<Error> {
        let number =
            |error: &Error| error.is("DIRECTORY_DV_INVALID") || error.is("DIRECTORY_NIT_INVALID");
        let wrong = Asked::parse(self.text()).err().filter(number);
        wrong.filter(|_| self.suggested() != View::Trade)
    }

    /// Activities that the words stand for, or the one that was chosen.
    pub fn activities(&self) -> Vec<(&'static str, &'static str)> {
        let text = self.actividad.as_deref().unwrap_or_else(|| self.text());
        let is_code = text.len() == 4 && text.bytes().all(|b| b.is_ascii_digit());
        if self.actividad.is_some() && !is_code {
            return Vec::new();
        }
        ciiu::search(text, 12)
    }

    /// The view that the words suggest, before anything is read.
    pub fn suggested(&self) -> View {
        let code = self.text().len() == 4 && ciiu::name(self.text()).is_some();
        if self.actividad.is_some() || code {
            return View::Trade;
        }
        match self.asked() {
            Some(Asked::Nit(_)) => View::Named,
            Some(Asked::Name(name)) if Name::new(&name).form().is_some() => View::Named,
            _ => View::Sold,
        }
    }

    pub fn order(&self) -> Order {
        self.orden.unwrap_or(Order::Often)
    }

    /// The same search with other parameters added.
    pub fn link(&self, more: &[(&str, &str)]) -> String {
        let mut query = Serializer::new(String::new());
        let own = [
            ("q", Some(self.text()).filter(|text| !text.is_empty())),
            ("para", self.para.map(Purpose::as_str)),
            ("familia", self.familia.as_deref()),
            ("dep", self.dep.as_deref()),
        ];
        for (name, value) in own {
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
        for id in &self.empresa {
            query.append_pair("empresa", id);
        }
        let query = query.finish();
        if query.is_empty() { "/suppliers".into() } else { format!("/suppliers?{query}") }
    }

    /// Address of one view. The one being looked at keeps its own, with its page and order.
    pub fn part(&self, view: View, current: View) -> String {
        match Req::current().filter(|_| view == current) {
            Some(req) if !req.query.is_empty() => format!("{}?{}", req.path, req.query),
            _ => self.link(&[("vista", view.as_str())]),
        }
    }
}

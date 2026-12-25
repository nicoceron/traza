//! What the slices of companies and places would answer to a search, with the sample companies
//! and their cities.

use traza_cases::search::{CompanyHit, Likeness, Matches, TerritoryHit};
use traza_kit::{Error, Identifier, Result, nit, text::fold};
use traza_web::{Caller, Finder, Hit};

use crate::market::{Company, DIRECTORY};

/// A search that no slice answers, to see how the page says so.
const SILENT: &str = "sin respuesta";

const PLACES: [(&str, &str); 6] = [
    ("05", "Antioquia"),
    ("05001", "Medellín"),
    ("11", "Bogotá D.C."),
    ("68001", "Bucaramanga"),
    ("76", "Valle del Cauca"),
    ("76001", "Cali"),
];

fn silent(query: &str) -> Result<()> {
    if fold(query) == SILENT {
        return Err(Error::unavailable("DIRECTORY_SILENT", "El directorio no respondió."));
    }
    Ok(())
}

pub fn companies(query: &str) -> Result<Matches<CompanyHit>> {
    silent(query)?;
    let found = Company::matching(query).map(|company| {
        let id = Identifier::new(company.id()).map_err(Error::internal)?;
        let likeness = if nit::parse(query).is_some() {
            Likeness::Number
        } else if fold(query) == fold(company.name) {
            Likeness::Name
        } else {
            Likeness::Start
        };
        Ok(CompanyHit::new(id, company.name, company.nit, [DIRECTORY], likeness))
    });
    Ok(found.collect::<Result<Vec<_>>>()?.into())
}

pub fn places(query: &str) -> Matches<TerritoryHit> {
    let found =
        PLACES.iter().filter(|(code, name)| *code == query || fold(name).starts_with(&fold(query)));
    let id = |code: &str| format!("geo-divipola-{code}");
    let found = found.map(|(code, name)| {
        let parent = (code.len() == 5).then(|| id(&code[..2]));
        TerritoryHit::new(&id(code), "divipola-muestra", code, name, parent.as_deref())
    });
    found.collect::<Vec<_>>().into()
}

/// The companies in the search box. Here they lead to a new case about them.
pub struct Known;

impl Finder for Known {
    fn find(&self, _: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        silent(query)?;
        let found = Company::matching(query).take(limit).map(|company| Hit {
            group: "Empresas",
            title: company.name.into(),
            detail: format!("NIT {}, {}", nit::display(company.nit), company.city),
            href: format!("/cases/nuevo?tipo=relationship&empresa={}", company.id()),
        });
        Ok(found.collect())
    }
}

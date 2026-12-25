//! What the search box finds here: companies and public buyers this installation already knows.
//! It answers while somebody types, so it never asks a source.

use traza_kit::{Result, fmt, nit, text::words};
use traza_net::{
    Select,
    lake::{all, has},
};
use traza_web::{App, Caller, Finder, Hit};

use crate::{
    companies::{Asked, Company, Directory, known::recent},
    names::{rank, search_words},
    portal::{CONTRACTS, paused, small},
    ui::{contract, step},
};

/// Rows of each directory that are compared with what somebody types.
const ROWS: u32 = 500;

pub struct Known;

impl Finder for Known {
    fn find(&self, caller: &Caller, text: &str, limit: usize) -> Result<Vec<Hit>> {
        if !caller.can("entity:read") || text.trim().chars().count() < 3 {
            return Ok(Vec::new());
        }
        if contract::is_number(text) {
            return open(signed(&caller.app, text));
        }
        let mut hits = companies(caller, text, limit)?;
        hits.extend(open(buyers(&caller.app, text, limit))?);
        Ok(hits)
    }
}

/// A source on pause offers nothing, and what the other ones know still shows.
fn open<T>(found: Result<Vec<T>>) -> Result<Vec<T>> {
    found.or_else(|error| if paused(&error).is_some() { Ok(Vec::new()) } else { Err(error) })
}

/// Companies this workspace opened before, and then the ones in the directories stored here with
/// the closest name first.
fn companies(caller: &Caller, text: &str, limit: usize) -> Result<Vec<Hit>> {
    let opened = recent(caller, text, limit)?;
    let mut hits: Vec<Hit> =
        opened.into_iter().map(|company| hit(company.name, &company.nit, None)).collect();
    let Ok(asked) = Asked::parse(text) else { return Ok(hits) };
    let mut found: Vec<([i64; 4], Company)> = Vec::new();
    for directory in Directory::ALL {
        let wanted = match &asked {
            Asked::Nit(base) => directory.numbered(std::slice::from_ref(base)),
            Asked::Name(name) => all(search_words(name).iter().map(|word| directory.named(word))),
        };
        let companies = open(directory.stored(&caller.app, wanted, ROWS))?.into_iter();
        found.extend(companies.filter_map(|company| match &asked {
            Asked::Nit(_) => Some(([0; 4], company)),
            Asked::Name(name) => Some((rank(name, &company.name, false)?.order, company)),
        }));
    }
    found.sort_by_key(|(order, company)| (*order, company.in_capitals()));
    for (_, company) in found {
        let hit = hit(company.name.clone(), &company.nit, company.place());
        if hits.len() < limit && !hits.iter().any(|known| known.href == hit.href) {
            hits.push(hit);
        }
    }
    Ok(hits)
}

/// A contract by its number. One that is not stored here can still be opened, because its page
/// does ask the source.
fn signed(app: &App, number: &str) -> Result<Vec<Hit>> {
    let number = number.trim().to_uppercase();
    let (title, detail) = contract::stored(app, &number)?
        .unwrap_or_else(|| (format!("Contrato {number}"), "Buscarlo en SECOP II".into()));
    Ok(vec![Hit { group: "Contratos", title, detail, href: contract::href(&number) }])
}

fn hit(title: String, base: &str, place: Option<String>) -> Hit {
    let number = format!("NIT {}", nit::display(base));
    let detail = std::iter::once(number).chain(place).collect::<Vec<_>>().join(", ");
    Hit { group: "Empresas", title, detail, href: format!("/suppliers/{base}") }
}

fn buyers(app: &App, text: &str, limit: usize) -> Result<Vec<Hit>> {
    let words = words(text);
    let table = small(app, CONTRACTS)?.filter(|_| !words.is_empty());
    let Some(table) = table else { return Ok(Vec::new()) };
    let select = Select::from(CONTRACTS)
        .columns(["codigo_entidad", "nombre_entidad"])
        .count("contratos")
        .filter(all(words.iter().map(|word| has("nombre_entidad", word))))
        .group(["codigo_entidad", "nombre_entidad"])
        .desc("contratos")
        .limit(100);
    let mut hits: Vec<Hit> = Vec::new();
    for row in &table.select(&select)?.rows {
        let (Some(code), Some(name)) = (row.text("codigo_entidad"), row.string("nombre_entidad"))
        else {
            continue;
        };
        let href = format!("/customers/{}", step(code));
        if hits.len() < limit && !hits.iter().any(|hit| hit.href == href) {
            let count = row.integer("contratos").unwrap_or_default();
            let detail = fmt::count(count, "contrato en SECOP II", "contratos en SECOP II");
            hits.push(Hit { group: "Entidades públicas", title: name, detail, href });
        }
    }
    Ok(hits)
}

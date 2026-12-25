//! What the search box finds here: companies and public buyers this installation already knows.
//! It answers while somebody types, so it never asks a source.

use traza_kit::{Result, fmt, nit, text::words};
use traza_net::{
    Lake, Select,
    lake::{all, has},
};
use traza_web::{Caller, Finder, Hit};

use crate::{
    companies::{Asked, Directory, known::recent},
    portal::{CONTRACTS, small},
    ui::step,
};

pub struct Known;

impl Finder for Known {
    fn find(&self, caller: &Caller, text: &str, limit: usize) -> Result<Vec<Hit>> {
        if !caller.can("entity:read") || text.trim().chars().count() < 3 {
            return Ok(Vec::new());
        }
        let mut hits = companies(caller, text, limit)?;
        hits.extend(buyers(caller.get(), text, limit)?);
        Ok(hits)
    }
}

/// Companies of this workspace first, then the ones in the directories stored here.
fn companies(caller: &Caller, text: &str, limit: usize) -> Result<Vec<Hit>> {
    let mut found: Vec<(String, String)> = caller
        .read(|tx| recent(tx, text, limit))?
        .into_iter()
        .map(|company| (company.name, company.nit))
        .collect();
    if let Ok(asked) = Asked::parse(text) {
        for directory in Directory::ALL {
            let wanted = match &asked {
                Asked::Nit(base) => directory.numbered(std::slice::from_ref(base)),
                Asked::Name(name) => {
                    all(words(name).iter().map(|word| has(directory.name_column(), word)))
                }
            };
            found.extend(directory.stored(caller.get(), wanted, 50)?);
        }
    }
    let mut hits: Vec<Hit> = Vec::new();
    for (name, base) in found {
        let href = format!("/suppliers/{base}");
        if hits.len() < limit && !hits.iter().any(|hit| hit.href == href) {
            let detail = format!("NIT {}", nit::display(&base));
            hits.push(Hit { group: "Empresas", title: name, detail, href });
        }
    }
    Ok(hits)
}

fn buyers(lake: &Lake, text: &str, limit: usize) -> Result<Vec<Hit>> {
    let words = words(text);
    let table = small(lake, CONTRACTS)?.filter(|_| !words.is_empty());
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

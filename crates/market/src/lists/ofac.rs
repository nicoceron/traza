//! The list of the United States Treasury: comma-separated files without a header, where `-0-`
//! means that there is nothing to say.

use std::collections::{HashMap, HashSet};

use traza_kit::{Error, Result, nit, text::capital};

use super::entry::{Entry, Trust, Who};

pub const MAIN: &str =
    "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV";
pub const OTHER_NAMES: &str =
    "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/ALT.CSV";
pub const PLACES: &str =
    "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/ADD.CSV";

/// The addresses above answer with a redirection to the second host.
pub const HOSTS: [&str; 2] = [
    "sanctionslistservice.ofac.treas.gov",
    "wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com",
];

const ROWS: usize = 100_000;
const CELL: usize = 20_000;

fn changed(what: &str) -> Error {
    tracing::warn!(what, "the OFAC publication has another shape");
    Error::unavailable(
        "OFAC_FORMAT_INVALID",
        "La lista cambió de formato y Traza no la puede leer.",
    )
}

fn empty() -> Error {
    Error::unavailable("OFAC_EMPTY_PUBLICATION", "La fuente entregó una lista vacía.")
}

fn rows(body: &[u8], width: usize) -> Result<Vec<Vec<String>>> {
    let text = std::str::from_utf8(body).map_err(|_| changed("encoding"))?;
    // The published file still ends with the end-of-file mark of old systems.
    let text = text.trim_start_matches('\u{feff}').trim_end_matches('\u{1a}');
    let mut reader = csv::ReaderBuilder::new().has_headers(false).from_reader(text.as_bytes());
    let mut out = Vec::new();
    for row in reader.records() {
        let row: Vec<String> =
            row.map_err(|_| changed("row"))?.iter().map(|cell| cell.trim().to_owned()).collect();
        let number = row.first().is_some_and(|id| !id.is_empty() && digits(id));
        if row.len() != width || !number || row.iter().any(|cell| cell.len() > CELL) {
            return Err(changed("row"));
        }
        out.push(row);
    }
    if out.len() > ROWS {
        return Err(changed("length"));
    }
    if out.is_empty() { Err(empty()) } else { Ok(out) }
}

fn digits(text: &str) -> bool {
    text.bytes().all(|byte| byte.is_ascii_digit())
}

fn said(cell: &str) -> Option<&str> {
    Some(cell).filter(|cell| !cell.is_empty() && *cell != "-0-")
}

/// Companies and people under their main name. Ships and aircraft are left out.
pub fn main(body: &[u8]) -> Result<Vec<Entry>> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for row in rows(body, 12)? {
        let who = match row[2].to_ascii_lowercase().as_str() {
            "-0-" | "entity" => Some(Who::Company),
            "individual" => Some(Who::Person),
            "vessel" | "aircraft" => None,
            _ => return Err(changed("type")),
        };
        if !seen.insert(row[0].clone()) {
            return Err(changed("repeated record"));
        }
        let Some(who) = who else { continue };
        let (Some(name), Some(programs)) = (said(&row[1]), said(&row[3])) else {
            return Err(changed("name or programme"));
        };
        let mut entry = Entry::new(&row[0], name);
        entry.who = Some(who);
        entry.reason = Some(programs.to_owned());
        entry.number = said(&row[11]).and_then(colombian);
        out.push(entry);
    }
    if out.iter().any(|entry| entry.who == Some(Who::Company)) { Ok(out) } else { Err(empty()) }
}

/// A Colombian tax number or identity document inside the remarks of a record. Nothing else
/// from the remarks is kept.
fn colombian(remarks: &str) -> Option<String> {
    remarks.split(';').map(|part| part.trim().trim_end_matches('.')).find_map(|part| {
        let part = part.strip_suffix("(Colombia)")?;
        let (_, number) =
            ["NIT #", "Tax ID No.", "Cedula No."].iter().find_map(|name| part.split_once(name))?;
        nit::parse(number).map(|number| number.base)
    })
}

/// Other names of the records in `entries`.
pub fn other_names(body: &[u8], entries: &[Entry]) -> Result<Vec<Entry>> {
    let known: HashMap<&str, &Entry> =
        entries.iter().map(|entry| (entry.record.as_str(), entry)).collect();
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for row in rows(body, 5)? {
        let name = said(&row[3]).ok_or_else(|| changed("other name"))?;
        if !digits(&row[1]) || !seen.insert(row[1].clone()) {
            return Err(changed("repeated name"));
        }
        if let Some(entry) = known.get(row[0].as_str()) {
            out.push(entry.also(name, Trust::Strong, said(&row[2]).map(str::to_owned)));
        }
    }
    Ok(out)
}

/// Countries where each record has an address, to help discard a company of another place.
pub fn countries(body: &[u8]) -> Result<HashMap<String, String>> {
    let mut out: HashMap<String, Vec<String>> = HashMap::new();
    for row in rows(body, 6)? {
        if let Some(country) = said(&row[4]) {
            let known = out.entry(row[0].clone()).or_default();
            if !known.iter().any(|other| other == country) {
                known.push(country.to_owned());
            }
        }
    }
    Ok(out.into_iter().map(|(record, countries)| (record, countries.join(", "))).collect())
}

/// The programmes of a record in words, with their codes. `SDNT] [SDNTK` names two.
pub fn programmes(codes: &str) -> String {
    let codes = codes.split(['[', ']', ';']).map(str::trim).filter(|code| !code.is_empty());
    let named = codes.map(|code| match programme(code) {
        Some(about) => format!("{about} ({code})"),
        None => format!("programa {code}"),
    });
    capital(&named.collect::<Vec<_>>().join(" y "))
}

/// What the programmes that matter most from Colombia are about.
fn programme(code: &str) -> Option<&'static str> {
    Some(match code {
        "SDNT" => "narcotraficantes colombianos",
        "SDNTK" => "narcotráfico internacional",
        "ILLICIT-DRUGS-EO14059" => "tráfico de drogas",
        "TCO" => "crimen organizado transnacional",
        "SDGT" => "terrorismo",
        "FTO" => "organizaciones terroristas extranjeras",
        "GLOMAG" => "corrupción y abusos de derechos humanos",
        "CUBA" => "embargo a Cuba",
        code if code.starts_with("VENEZUELA") => "sanciones sobre Venezuela",
        code if code.starts_with("NICARAGUA") => "sanciones sobre Nicaragua",
        code if code.starts_with("RUSSIA") || code.starts_with("UKRAINE") => {
            "sanciones sobre Rusia"
        }
        code if code.starts_with("IRAN") => "sanciones sobre Irán",
        _ => return None,
    })
}

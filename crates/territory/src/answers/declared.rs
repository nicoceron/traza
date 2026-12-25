//! What somebody said about whom they sell to, and which part of a question that leaves open.

use serde::Serialize;
use traza_cases::buyer::Industry as Declared;
use traza_kit::{Error, Result, choice};

use super::{Activity, Buyer, Cell, Level, Match, channel, industry};

const VERSION: &str = "market-answerability/1";
const CROSSWALK: &str = "ciiu-rev4ac2022-cpdi/1";
/// The only classification whose relations somebody reviewed.
pub const SCHEME: &str = "CIIU";
pub const EDITION: &str = "Rev. 4 A.C. 2022";

choice! {
    /// Whom a question is about.
    pub enum Population {
        State = "public_entities" => "Entidades públicas",
        Households = "households" => "Hogares",
        People = "persons" => "Personas",
        Companies = "registered_companies" => "Empresas registradas",
        Micro = "micro_businesses" => "Micronegocios",
        Place = "territory" => "Un lugar en general",
    }
}

impl Population {
    /// The buyer it belongs to. A place belongs to none.
    pub const fn buyer(self) -> Option<Buyer> {
        match self {
            Self::State => Some(Buyer::State),
            Self::Households | Self::People => Some(Buyer::Households),
            Self::Companies | Self::Micro => Some(Buyer::Companies),
            Self::Place => None,
        }
    }
}

choice! {
    pub enum Settled {
        Unknown = "unknown" => "No se sabe",
        Scheme = "scheme_not_covered" => "Otra clasificación",
        Version = "version_not_covered" => "Otra versión",
        Code = "code_not_in_classification" => "El código no existe",
        Resolved = "resolved" => "Actividad reconocida",
    }
}

/// What the activity somebody declared leads to. It never proves that a company belongs to it.
#[derive(Debug, Clone, Serialize)]
pub struct Resolution {
    crosswalk_version: &'static str,
    pub status: Settled,
    declared_scheme: Option<String>,
    declared_version: Option<String>,
    pub declared_code: Option<String>,
    pub path: Vec<Activity>,
    matches: Vec<Match>,
    /// Sectors with a source of their own.
    pub selected_packs: Vec<String>,
    pub reason: &'static str,
}

/// What the sources can say to somebody who sells to `buyer`.
#[derive(Debug, Clone, Serialize)]
pub struct Scope {
    version: &'static str,
    pub population: Option<Population>,
    pub buyer_channel: Option<Buyer>,
    verdict: Option<String>,
    pub summary: String,
    pub cells: Vec<Cell>,
    pub industry: Option<Resolution>,
}

/// The buyer that was named, or the one a population belongs to. They cannot disagree.
pub fn buyer(population: Option<Population>, named: Option<Buyer>) -> Result<Option<Buyer>> {
    let implied = population.and_then(Population::buyer);
    match (named, implied) {
        (Some(named), Some(implied)) if named != implied => Err(Error::invalid(
            "ANSWERABILITY_POPULATION_CHANNEL_MISMATCH",
            "Ese tipo de comprador no corresponde a esa población.",
        )),
        _ => Ok(named.or(implied)),
    }
}

pub fn scope(
    population: Option<Population>,
    named: Option<Buyer>,
    declared: Option<&Declared>,
) -> Result<Scope> {
    let buyer = buyer(population, named)?;
    let row = buyer.and_then(channel);
    Ok(Scope {
        version: VERSION,
        population,
        buyer_channel: buyer,
        verdict: row.map(|row| row.verdict.clone()),
        summary: row.map_or_else(
            || "Sin canal comprador: solo contexto territorial.".to_owned(),
            |row| row.summary.clone(),
        ),
        cells: row.map(|row| row.cells.clone()).unwrap_or_default(),
        industry: declared.map(resolve),
    })
}

pub fn resolve(declared: &Declared) -> Resolution {
    let settled = |status, reason| Resolution {
        crosswalk_version: CROSSWALK,
        status,
        declared_scheme: None,
        declared_version: None,
        declared_code: None,
        path: Vec::new(),
        matches: Vec::new(),
        selected_packs: Vec::new(),
        reason,
    };
    let Declared::Declared { scheme, version, code } = declared else {
        return settled(
            Settled::Unknown,
            "No se sabe a qué se dedica el comprador, así que no se consulta ningún sector.",
        );
    };
    let path = industry().path(code);
    let known = path.first().is_some_and(|class| class.level == Level::Class);
    let found = if *scheme != SCHEME {
        settled(
            Settled::Scheme,
            "Solo están revisadas las relaciones de la CIIU Rev. 4 A.C. 2022. Las de otra \
             clasificación no se suponen.",
        )
    } else if *version != EDITION {
        settled(
            Settled::Version,
            "Esa no es la CIIU Rev. 4 A.C. 2022. Las equivalencias entre versiones no se suponen.",
        )
    } else if !known {
        settled(Settled::Code, "Ese código no es de una actividad de la CIIU Rev. 4 A.C. 2022.")
    } else {
        settled(
            Settled::Resolved,
            "La actividad existe. Que la declares no prueba que el comprador se dedique a ella.",
        )
    };
    let found = Resolution {
        declared_scheme: Some(scheme.to_string()),
        declared_version: Some(version.to_string()),
        declared_code: Some(code.to_string()),
        ..found
    };
    if found.status != Settled::Resolved {
        return found;
    }
    let matches = industry().matches(code).to_vec();
    let packs = matches.iter().filter(|found| found.selects_pack);
    let mut selected: Vec<String> = packs.map(|pack| pack.target_code.clone()).collect();
    selected.sort();
    selected.dedup();
    Resolution {
        path: path.into_iter().rev().cloned().collect(),
        matches,
        selected_packs: selected,
        ..found
    }
}

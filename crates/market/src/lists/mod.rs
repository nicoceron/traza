//! Official lists of sanctions and fines, and whether a company or a person is on them.
//!
//! Every list is read whole from its source and kept here in one shape, so the name somebody
//! checks never leaves this installation. The only exception is the list of disciplinary
//! sanctions, which describes tens of thousands of people and is asked about one at a time.

mod api;
mod bank;
mod colombia;
mod countries;
mod entry;
mod eu;
mod execution;
mod explain;
mod keep;
pub(crate) mod ofac;
mod published;
mod read;
mod run;
mod screen;
mod un;

use std::time::Instant;

use tokio::sync::Mutex;
use traza_cases::screening::source_name;
use traza_kit::Error;

pub(crate) use api::routes;
pub(crate) use colombia::SECOP2;
pub(crate) use countries::spanish;
pub(crate) use entry::day;
pub use entry::{Entry, Trust, Who};
pub(crate) use explain::{gap, unread};
pub use keep::{Copy, Part, held, ready, refresh_old};
pub use published::Record;
pub use read::closed;
pub use run::{Reach, asked, check_case, compared, ending, of_case};
pub use screen::{Answer, Hit, Link, Screened, State, Subject, Trouble, screen};

/// Hosts the lists are read from when live reading is on, besides the open data portal.
pub const HOSTS: [&str; 4] =
    [ofac::HOSTS[0], ofac::HOSTS[1], "webgate.ec.europa.eu", "apigwext.worldbank.org"];

/// Hosts of the list of the United Nations. They stay out until the owner records who
/// authorised reading it automatically. Meanwhile Traza sends people to its official page.
pub const UN_HOSTS: [&str; 2] = un::HOSTS;

/// Where a list is read from.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Source {
    Ofac,
    Un,
    Eu,
    Bank,
    /// A table of the open data portal that is read whole.
    Table(&'static str),
    /// A table about people that is asked about one of them at a time.
    People(&'static str),
}

/// What a list says about identity, which decides how sure a match can be.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Compares {
    /// It gives a Colombian number for every record.
    Number,
    /// It gives a number for some records.
    SomeNumbers,
    /// It gives the account of the company in SECOP II.
    Account,
    /// It only gives names.
    Name,
}

/// One official list.
#[derive(Debug)]
pub struct List {
    pub id: &'static str,
    pub publisher: &'static str,
    /// What being on it means.
    pub about: &'static str,
    /// Official page where a person can repeat the search.
    pub page: &'static str,
    pub compares: Compares,
    source: Source,
    /// Held while the list is being read, so that it is read once.
    turn: Mutex<Option<Failure>>,
}

/// The last time a list could not be read.
#[derive(Debug)]
struct Failure {
    at: Instant,
    error: Error,
}

impl List {
    pub fn name(&self) -> &'static str {
        source_name(self.id)
    }

    /// Name of the stored copy. The one made up for a demonstration has another, so that neither
    /// takes the place of the other.
    fn table(&self, sample: bool) -> String {
        let kind = if sample { "lista-ejemplo" } else { "lista" };
        format!("{kind}-{}", self.id.to_ascii_lowercase().replace('_', "-"))
    }

    /// Whether only people can be on it.
    pub fn only_people(&self) -> bool {
        matches!(self.source, Source::People(_))
    }

    const fn new(
        id: &'static str,
        source: Source,
        compares: Compares,
        publisher: &'static str,
        about: &'static str,
        page: &'static str,
    ) -> Self {
        Self { id, publisher, about, page, compares, source, turn: Mutex::const_new(None) }
    }
}

/// Every list Traza can read, the ones that bind or block a business first.
pub static LISTS: [List; 10] = [
    List::new(
        "UN_SECURITY_COUNCIL",
        Source::Un,
        Compares::Name,
        "Consejo de Seguridad de las Naciones Unidas",
        "Sanciones por terrorismo y otras amenazas a la paz. Colombia está obligada a aplicarlas.",
        "https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list",
    ),
    List::new(
        "OFAC_SDN",
        Source::Ofac,
        Compares::SomeNumbers,
        "Departamento del Tesoro de Estados Unidos",
        "Empresas y personas con bienes bloqueados, que nadie sujeto a la ley de Estados Unidos puede contratar.",
        "https://sanctionssearch.ofac.treas.gov/",
    ),
    List::new(
        "EU_FINANCIAL_SANCTIONS",
        Source::Eu,
        Compares::Name,
        "Comisión Europea",
        "Empresas y personas con fondos congelados en la Unión Europea.",
        "https://www.sanctionsmap.eu/",
    ),
    List::new(
        "WORLD_BANK_DEBARRED",
        Source::Bank,
        Compares::Name,
        "Banco Mundial",
        "Empresas y personas que no pueden ganar contratos pagados por el Banco Mundial.",
        "https://www.worldbank.org/en/projects-operations/procurement/debarred-firms",
    ),
    List::new(
        "CO_FISCAL_RESPONSIBILITY",
        Source::Table(colombia::FISCAL),
        Compares::Number,
        "Contraloría General de la República",
        "Fallos por daño al patrimonio público que la Contraloría publicó en datos abiertos.",
        "https://www.datos.gov.co/d/jr8e-e8tu",
    ),
    List::new(
        "CO_DISCIPLINARY_SIRI",
        Source::People(colombia::DISCIPLINARY),
        Compares::Number,
        "Procuraduría General de la Nación",
        "Sanciones a servidores públicos y a particulares con funciones públicas.",
        "https://www.datos.gov.co/d/iaeu-rcn6",
    ),
    List::new(
        "CO_SECOP2_FINES",
        Source::Table(colombia::SECOP2),
        Compares::Account,
        "Colombia Compra Eficiente",
        "Multas y otras sanciones que una entidad registró contra un contratista en SECOP II.",
        "https://www.datos.gov.co/d/it5q-hg94",
    ),
    List::new(
        "CO_SECOP1_FINES",
        Source::Table(colombia::SECOP1),
        Compares::Number,
        "Colombia Compra Eficiente",
        "Multas y otras sanciones que una entidad registró contra un contratista en SECOP I.",
        "https://www.datos.gov.co/d/4n4q-k399",
    ),
    List::new(
        "CO_SIC_FINES",
        Source::Table(colombia::CONSUMER),
        Compares::Name,
        "Superintendencia de Industria y Comercio",
        "Multas en firme por faltas contra los consumidores.",
        "https://www.datos.gov.co/d/73dx-n59j",
    ),
    List::new(
        "CO_INVIMA_FINES",
        Source::Table(colombia::HEALTH),
        Compares::Number,
        "INVIMA",
        "Procesos sancionatorios terminados sobre alimentos, medicamentos y otros productos.",
        "https://www.datos.gov.co/d/rq4n-pzga",
    ),
];

pub fn list(id: &str) -> Option<&'static List> {
    LISTS.iter().find(|list| list.id == id)
}

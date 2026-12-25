//! What there is to know today about something that a person follows: a public body, a contract, a
//! company or a search. Everything has one shape, so comparing it with what there was another day
//! says what is new without knowing what it is about.

mod body;
mod company;
mod contract;
mod search;

use chrono::{NaiveDate, TimeDelta};
use traza_kit::{
    Error, Result, fmt,
    text::{capital, excerpt},
    time,
};
use traza_net::{
    Expr, Select,
    lake::{all, any, company as is_company, gte, lt, null, one_of},
};
use traza_web::App;

pub use body::{body, buyer};
pub use company::{company, firm};
pub use contract::{contract, deal};
pub use search::{question, search};

use crate::{
    buyers::{announced::Announcement, search::split},
    contracts::{COLUMNS, Contract, NOT_BOUGHT},
    names::sentence,
    portal::{self, CONTRACTS, FRESH},
    ui::contract::href,
};

/// Days back that a look covers. Bodies publish late, so what was signed weeks ago can be news.
const BACK: i64 = 90;
/// Most contracts of one look.
const MOST: u32 = 500;

/// What somebody asks to follow.
#[derive(Debug, Clone)]
pub struct Subject {
    /// The same for everybody who asks for it.
    pub key: String,
    /// Its page in Traza.
    pub href: String,
    /// How to call it, when what they ask already says it.
    pub title: Option<String>,
}

/// Something that is news when it appears and that can change later.
#[derive(Debug, Clone, Default)]
pub struct Item {
    /// Tells it from the others of the same list, today and in a year. The thing that is followed
    /// is the one without a key, and it is never new.
    pub key: String,
    /// What to say when it appears: `Firmó un contrato con Papeles del Llano SAS`.
    pub news: String,
    /// What it is about.
    pub title: String,
    pub detail: String,
    /// Its page in Traza.
    pub href: Option<String>,
    /// The day on which it happened.
    pub on: Option<NaiveDate>,
    /// What can change in it, each one with a name that completes "Cambió".
    pub facts: Vec<(&'static str, String)>,
}

/// What one table says, the newest first.
#[derive(Debug, Clone)]
pub struct List {
    pub name: &'static str,
    pub dataset: &'static str,
    pub items: Vec<Item>,
    /// There are older ones that did not fit.
    pub cut: bool,
}

/// Everything that one look found.
#[derive(Debug, Clone, Default)]
pub struct Look {
    /// How to call the thing, when its source says it.
    pub title: Option<String>,
    pub detail: Option<String>,
    pub lists: Vec<List>,
}

/// The source no longer has what is followed.
pub fn gone() -> Error {
    Error::missing("FOLLOWED_NOT_FOUND", "La fuente ya no publica esto.")
}

/// Something that no source has.
pub fn unknown() -> Error {
    Error::invalid("FOLLOWED_INVALID", "Eso no se puede seguir.")
}

fn short(text: &str) -> String {
    let text = excerpt(&sentence(text), 160);
    if text.is_empty() { "Sin descripción en la fuente".into() } else { capital(&text) }
}

/// Contracts with companies signed lately, the newest first, and whether there are more.
async fn signed(app: &App, whose: Expr) -> Result<(Vec<Contract>, bool)> {
    let today = time::today();
    let select = Select::from(CONTRACTS)
        .columns(COLUMNS)
        .filter(all([
            whose,
            // Most contracts of a public body are with people, and nobody follows those.
            any([is_company("documento_proveedor"), one_of("es_grupo", ["Si", "Sí", "SI"])]),
            any([null("estado_contrato"), !one_of("estado_contrato", NOT_BOUGHT)]),
            gte("fecha_de_firma", today - TimeDelta::days(BACK)),
            lt("fecha_de_firma", today + TimeDelta::days(1)),
        ]))
        .desc("fecha_de_firma")
        .asc(":id")
        .limit(MOST)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let cut = !rows.evidence.complete;
    let contracts = split(rows)?.contracts.into_iter();
    Ok((contracts.filter(|contract| !contract.supplier.person).collect(), cut))
}

/// Contracts as items. `news` says who signed with whom.
fn deals(found: &(Vec<Contract>, bool), news: impl Fn(&Contract) -> String) -> List {
    let item = |contract: &Contract| {
        let day = contract.signed.map(time::date).unwrap_or_default();
        Item {
            key: contract.id.clone(),
            news: news(contract),
            title: short(&contract.object),
            detail: match contract.value {
                Some(value) => format!("Vale {} y se firmó el {day}.", fmt::cop_short(value)),
                None => format!("Se firmó el {day}, sin un valor publicado."),
            },
            href: Some(href(&contract.id)),
            on: contract.signed,
            facts: Vec::new(),
        }
    };
    List {
        name: "contratos",
        dataset: CONTRACTS,
        items: found.0.iter().map(item).collect(),
        cut: found.1,
    }
}

/// Processes that are open, as items. A process appears once although it has several lots.
fn calls(found: &[Announcement], cut: bool, news: impl Fn(&Announcement) -> String) -> List {
    let item = |one: &Announcement| {
        let closes = one.closes.map(time::date);
        let mut facts = Vec::new();
        facts.extend(closes.clone().map(|day| ("la fecha de cierre", day)));
        facts.extend(one.price.map(|price| ("el precio base", fmt::cop(price))));
        Item {
            key: one.record.record_id.clone(),
            news: news(one),
            title: short(&one.record.description),
            detail: closes.map_or_else(
                || "No dice hasta cuándo recibe ofertas.".into(),
                |day| format!("Recibe ofertas hasta el {day}."),
            ),
            href: one.record.source_url.clone(),
            on: published(one),
            facts,
        }
    };
    let mut items: Vec<Item> = Vec::new();
    for one in found.iter().map(item) {
        if items.iter().all(|known| known.key != one.key) {
            items.push(one);
        }
    }
    items.sort_by_key(|item| std::cmp::Reverse(item.on));
    List { name: "procesos", dataset: portal::PROCESSES, items, cut }
}

fn published(one: &Announcement) -> Option<NaiveDate> {
    one.record.reference_date.as_deref()?.get(..10)?.parse().ok()
}

/// `un proceso de $ 47,9 millones`
fn process(one: &Announcement) -> String {
    match one.price {
        Some(price) => format!("un proceso de {}", fmt::cop_short(price)),
        None => "un proceso".into(),
    }
}

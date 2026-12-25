//! Public processes in which a company made an offer, and who won each one.

use std::collections::{BTreeMap, BTreeSet};

use chrono::NaiveDate;
use traza_cases::buyer::Observation;
use traza_kit::Result;
use traza_net::{
    Evidence, Rec, Select,
    lake::{any, one_of},
};
use traza_web::App;

use super::procurement::Account;
use crate::{
    contracts::{company, spellings},
    portal::{self, BIDS, FRESH, PROCESSES},
};

/// Latest offers that a page covers.
const LIMIT: u32 = 100;
/// A process awards several lots in as many rows.
const PROCESS_ROWS: u32 = 1_000;

traza_kit::choice! {
    pub enum Outcome {
        Won = "won" => "Ganó",
        Together = "together" => "Ganó un grupo del que hace parte",
        Lost = "lost" => "Ganó otro proveedor",
        Open = "open" => "Sin ganador todavía",
        Unknown = "unknown" => "SECOP II no dice quién ganó",
    }
}

pub struct Bid {
    pub name: String,
    pub buyer: String,
    /// Account of the buyer in SECOP II.
    pub account: Option<String>,
    pub published: Option<NaiveDate>,
    pub outcome: Outcome,
    /// Company that won, when it was another one.
    pub winner: Option<(String, String)>,
    pub url: Option<String>,
}

pub struct Bids {
    /// Surely of the company, newest first, each process once.
    pub bids: Vec<Bid>,
    /// Made from an account that another company also holds.
    pub doubtful: Vec<Bid>,
    /// Every offer is here, and not only the latest.
    pub complete: bool,
    pub evidence: Evidence,
}

impl Bids {
    pub fn count(&self, outcome: Outcome) -> u64 {
        self.bids.iter().filter(|bid| bid.outcome == outcome).count() as u64
    }
}

/// Offers of a company. `groups` are the accounts of the groups it is part of.
pub async fn bids(app: &App, nit: &str, accounts: &[Account], groups: &[String]) -> Result<Bids> {
    let numbers: Vec<i64> =
        accounts.iter().filter_map(|account| account.code.parse().ok()).collect();
    let select = Select::from(BIDS)
        .columns([
            "id_procedimiento",
            "fecha_publicaci_n",
            "nombre_procedimiento",
            "entidad_compradora",
            "codigo_entidad",
            "codigo_proveedor",
            "nit_proveedor",
        ])
        .filter(any([one_of("codigo_proveedor", numbers), one_of("nit_proveedor", spellings(nit))]))
        .desc("fecha_publicaci_n")
        .asc("id_procedimiento")
        .limit(LIMIT)
        .fresh(FRESH);
    let offers = portal::read(app, &select).await?;
    let process = |row: &Rec| row.string("id_procedimiento");
    let ids: BTreeSet<String> = offers.rows.iter().filter_map(process).collect();
    let processes = if ids.is_empty() { Vec::new() } else { processes(app, &ids).await? };
    let mut awards: BTreeMap<&str, Vec<&Rec>> = BTreeMap::new();
    for row in &processes {
        if let Some(id) = row.text("id_del_proceso") {
            awards.entry(id).or_default().push(row);
        }
    }
    let codes = |own: bool| {
        let held = accounts.iter().filter(move |account| account.own() == own);
        held.map(|account| account.code.as_str()).collect()
    };
    let bidder = Bidder { nit, own: codes(true), shared: codes(false), groups };
    let sure: BTreeSet<String> =
        offers.rows.iter().filter(|row| bidder.made(row)).filter_map(process).collect();
    let evidence = offers.evidence;
    let mut found =
        Bids { bids: Vec::new(), doubtful: Vec::new(), complete: evidence.complete, evidence };
    let mut seen = BTreeSet::new();
    for row in &offers.rows {
        let Some(id) = process(row).filter(|id| seen.insert(id.clone())) else { continue };
        let awards = awards.get(id.as_str()).map(Vec::as_slice).unwrap_or_default();
        let list = if sure.contains(&id) { &mut found.bids } else { &mut found.doubtful };
        list.extend(bidder.bid(row, awards));
    }
    Ok(found)
}

async fn processes(app: &App, ids: &BTreeSet<String>) -> Result<Vec<Rec>> {
    let select = Select::from(PROCESSES)
        .columns([
            "id_del_proceso",
            "adjudicado",
            "codigoproveedor",
            "nit_del_proveedor_adjudicado",
            "nombre_del_proveedor",
            "urlproceso",
        ])
        .filter(one_of("id_del_proceso", ids))
        .asc("id_del_proceso")
        .limit(PROCESS_ROWS)
        .fresh(FRESH);
    Ok(portal::read(app, &select).await?.rows)
}

struct Bidder<'a> {
    nit: &'a str,
    /// Accounts that are only its own.
    own: Vec<&'a str>,
    /// Accounts that other companies also hold.
    shared: Vec<&'a str>,
    groups: &'a [String],
}

impl Bidder<'_> {
    /// Whether the offer is surely of this company.
    fn made(&self, offer: &Rec) -> bool {
        let own = offer.string("codigo_proveedor").is_some_and(|code| self.own.contains(&&*code));
        own || company(offer, "nit_proveedor").as_deref() == Some(self.nit)
    }

    fn bid(&self, offer: &Rec, awards: &[&Rec]) -> Option<Bid> {
        let (outcome, winner) = self.outcome(awards);
        let official = |url: &&str| Observation::official_url(url);
        Some(Bid {
            name: offer.string("nombre_procedimiento").unwrap_or_default(),
            buyer: offer.string("entidad_compradora")?,
            account: offer.string("codigo_entidad"),
            published: offer.date("fecha_publicaci_n"),
            outcome,
            winner,
            url: awards
                .iter()
                .find_map(|row| row.text("urlproceso").filter(official))
                .map(str::to_owned),
        })
    }

    /// Who won. A process with several lots is won when one of them is.
    fn outcome(&self, awards: &[&Rec]) -> (Outcome, Option<(String, String)>) {
        let mut outcome = if awards.is_empty() { Outcome::Unknown } else { Outcome::Open };
        let mut winner = None;
        for row in awards.iter().filter(|row| row.flag("adjudicado") == Some(true)) {
            let account = row.string("codigoproveedor");
            let nit = company(row, "nit_del_proveedor_adjudicado");
            let within =
                |accounts: &[&str]| account.as_deref().is_some_and(|a| accounts.contains(&a));
            let next = if nit.as_deref() == Some(self.nit) || within(&self.own) {
                Outcome::Won
            } else if account.as_ref().is_some_and(|a| self.groups.contains(a)) {
                Outcome::Together
            } else if nit.is_none() && within(&self.shared) {
                Outcome::Unknown
            } else if account.is_some() || nit.is_some() {
                winner = winner.or_else(|| Some((row.string("nombre_del_proveedor")?, nit?)));
                Outcome::Lost
            } else {
                Outcome::Unknown
            };
            outcome = match outcome {
                Outcome::Open => next,
                known => known.min(next),
            };
        }
        (outcome, winner.filter(|_| outcome == Outcome::Lost))
    }
}

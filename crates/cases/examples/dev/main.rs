//! `cargo run -p traza-cases --example dev` and open <http://localhost:3910/cases>.
//!
//! Made-up companies, purchases, list answers and documents stand in for the slices that read
//! sources, so every kind of case can be opened and decided. `TRAZA_PORT` starts a second one
//! beside it, for trying what affects a whole workspace, such as closing it.

mod documents;
mod earlier;
mod market;

use traza_cases::{
    Cases, Found, Hook,
    citation::{DocumentText, Resolved},
    renewal::{ContractIdentity, Revalidation},
    work::{Evidence, Kind, Revision},
};
use traza_db::Tx;
use traza_kit::{Identifier, Result};
use traza_web::App;

struct Sample;

impl Hook for Sample {
    fn companies<'a>(&'a self, _: &'a App, ids: &'a [Identifier]) -> Found<'a, Vec<Evidence>> {
        Some(Box::pin(async move { market::companies(ids) }))
    }

    fn contract<'a>(&'a self, _: &'a App, one: &'a ContractIdentity) -> Found<'a, Revalidation> {
        Some(Box::pin(async move { market::contract(one) }))
    }

    fn quotes(&self, _: &Tx, work: &Revision) -> Result<Vec<(DocumentText, String)>> {
        if work.kind == Kind::Relationship { documents::quotes() } else { Ok(Vec::new()) }
    }

    fn document(&self, _: &Tx, work: &Revision, text: &DocumentText) -> Option<Result<Resolved>> {
        Some(documents::find(work, text))
    }
}

#[tokio::main]
async fn main() -> Result<()> {
    let port = std::env::var("TRAZA_PORT").ok().and_then(|port| port.parse().ok()).unwrap_or(3910);
    for company in &market::COMPANIES {
        println!(
            "{}: http://localhost:{port}/cases/nuevo?tipo=relationship&empresa={}",
            company.name,
            company.id()
        );
    }
    let routes = traza_cases::routes().merge(market::routes());
    traza_access::dev::serve(port, &[], routes, |app| {
        let cases = Cases::new().hook(Sample);
        earlier::people(&app.db).expect("the sample people are valid");
        market::saved_purchase(&app.db).expect("the sample purchase is valid");
        earlier::lapsed_approval(&app.db, &cases).expect("the sample case is valid");
        traza_cases::install(app.with(market::Answers::default()), cases)
    })
    .await
}

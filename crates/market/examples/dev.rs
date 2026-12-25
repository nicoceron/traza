//! `cargo run -p traza-market --example dev` and open <http://localhost:3911/customers>.
//!
//! Answers from the made-up tables under `sample/`. The case pages are mounted too, because
//! companies, purchases and list results continue there.

use traza_cases::Cases;
use traza_kit::Result;
use traza_market::{Hooks, SAMPLES, install, routes};

#[tokio::main]
async fn main() -> Result<()> {
    let routes = routes().merge(traza_cases::routes());
    traza_access::dev::serve(3911, SAMPLES, routes, |app| {
        install(app.with(Cases::new().hook(Hooks)))
    })
    .await
}

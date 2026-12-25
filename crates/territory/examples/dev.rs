//! `cargo run -p traza-territory --example dev` and open <http://localhost:3912/markets>.

use traza_cases::Cases;
use traza_kit::Result;
use traza_territory::{Hooks, SAMPLES, install, routes};

#[tokio::main]
async fn main() -> Result<()> {
    let routes = traza_cases::routes().merge(routes());
    // Contracts belong to the slice of buyers and suppliers, which has its own sample of them.
    let samples = [SAMPLES, &[include_str!("contracts.json")]].concat();
    traza_access::dev::serve(3912, &samples, routes, |app| {
        install(app.with(Cases::new().hook(Hooks)))
    })
    .await
}

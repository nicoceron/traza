//! `cargo run -p traza-geo --example dev` and open <http://localhost:3913/geo>.
//!
//! The layers are the invented neighbourhoods of `sample/`. Cases are served too, because a
//! reading of the map can be kept in one.

use traza_cases::Cases;
use traza_geo::Hooks;
use traza_kit::Result;

#[tokio::main]
async fn main() -> Result<()> {
    let routes = traza_geo::routes().merge(traza_cases::routes());
    traza_access::dev::serve(3913, traza_geo::SAMPLES, routes, |app| {
        traza_geo::install(app).with(Cases::new().hook(Hooks))
    })
    .await
}

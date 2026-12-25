//! `cargo run -p traza-source --example dev` and open <http://localhost:3919/source-operations>.
//!
//! Everything here is invented. The server also plays the part of the national portal, so asking
//! a source never leaves this computer, and the addresses under `/muestra` stand in for the slices
//! that download tables, read sources and spend units.

mod earlier;
mod portal;
mod work;

use std::sync::Arc;

use traza_cases::Cases;
use traza_kit::{Error, Result};
use traza_net::{Access, Lake, Net, NetConfig, lake::PORTAL};

const PORT: u16 = 3919;

#[tokio::main]
async fn main() -> Result<()> {
    let samples = [portal::companies(&portal::Edition::default()), portal::registry()];
    let samples: Vec<&str> = samples.iter().map(String::as_str).chain(portal::LAYERS).collect();
    let routes = traza_source::routes()
        .merge(traza_cases::routes())
        .merge(portal::routes())
        .merge(work::routes());
    traza_access::dev::serve(PORT, &samples, routes, |app| {
        earlier::load(&app.db).expect("the sample history is valid");
        let here = format!("http://127.0.0.1:{PORT}").parse().expect("a valid local address");
        let config = NetConfig {
            cache: app.cfg.data.join("cache"),
            access: Access::OnDemand,
            hosts: vec![PORTAL.into()],
            reroute: vec![(PORTAL.into(), here)],
        };
        let net = Arc::new(Net::new(config).map_err(Error::internal).expect("a local client"));
        let lake = Lake::new(net.clone(), app.cfg.data.join("lake"), None);
        let app = app
            .with(net)
            .with(lake)
            .with(portal::Published::default())
            .with(Cases::new().hook(work::Sample).hook(traza_source::Hooks));
        traza_source::install(app)
    })
    .await
}

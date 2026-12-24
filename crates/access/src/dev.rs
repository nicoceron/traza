//! Serves one slice on its own while its pages are being built.
//!
//! Every crate has an `examples/dev.rs` that calls [`serve`]. Data stays in a temporary folder,
//! or in `TRAZA_DATA` when it is set. Nothing leaves this computer: public sources are off and
//! readers answer from the sample tables.

use std::{sync::Arc, time::Duration};

use traza_db::{Actor, Db, Pepper};
use traza_kit::Result;
use traza_net::{Access, Lake, Net, NetConfig};
use traza_web::{
    App, Config, Mode, Routes,
    ui::{Live, LiveStatus},
};

use crate::local::{LocalGate, add_person, prepare};

/// A made-up second person, for decisions that need two. Choose them with the cookie
/// `traza-persona=usr_marta`.
const SECOND: (&str, &str) = ("usr_marta", "Marta Ríos");

/// Opens a local workspace on `port` with the sample tables, routes and services of one slice.
pub async fn serve(
    port: u16,
    samples: &[&str],
    routes: Routes,
    build: impl FnOnce(App) -> App,
) -> Result<()> {
    tracing_subscriber::fmt().with_env_filter("info,tower_http=warn").compact().init();
    let data = std::env::var_os("TRAZA_DATA")
        .map_or_else(|| std::env::temp_dir().join(format!("traza-dev-{port}")), Into::into);
    let db = Db::open(&data.join("app.sqlite"), false)?;
    prepare(&db)?;
    db.write(&Actor::system("setup"), |tx| {
        let known = "SELECT 1 FROM identity_principal WHERE principal_id = ?";
        if tx.exists(known, [SECOND.0])? {
            return Ok(());
        }
        add_person(tx, SECOND.0, SECOND.1, "platform_admin")
    })?;
    let net = Arc::new(Net::new(NetConfig {
        cache: data.join("cache"),
        access: Access::Off,
        hosts: Vec::new(),
        reroute: Vec::new(),
    })?);
    let lake = Lake::new(net.clone(), data.join("lake"), None);
    for sample in samples {
        lake.load_sample(sample)?;
    }
    let cfg = Config {
        mode: Mode::Local,
        bind: ([127, 0, 0, 1], port).into(),
        origin: format!("http://localhost:{port}").parse().expect("a valid local address"),
        release: "dev",
        data: data.clone(),
        jobs: true,
        pace: Some(Duration::from_secs(2)),
    };
    let listener = tokio::net::TcpListener::bind(cfg.bind).await?;
    let app = App::new(cfg, db, Pepper::open(&data.join("pepper"))?)
        .gate(LocalGate)
        .with(net)
        .with(lake)
        .with(LiveStatus(Box::new(|| Live { on: false, label: "Fuentes apagadas".into() })));
    tracing::info!("http://localhost:{port} with data in {}", data.display());
    let stop = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    traza_web::serve(Arc::new(build(app)), routes, listener, stop).await
}

//! Serves one slice on its own while its pages are being built.
//!
//! Every crate has an `examples/dev.rs` that calls [`serve`]. Data stays in a temporary folder,
//! or in `TRAZA_DATA` when it is set.

use std::sync::Arc;

use traza_db::{Actor, Db, Pepper};
use traza_kit::Result;
use traza_web::{
    App, Config, Mode, Routes,
    ui::{Live, LiveStatus},
};

use crate::local::{LocalGate, add_person, prepare};

/// A made-up second person, for decisions that need two. Choose them with the cookie
/// `traza-persona=usr_marta`.
const SECOND: (&str, &str) = ("usr_marta", "Marta Ríos");

/// Opens a local workspace on `port` with the routes and services of one slice.
pub async fn serve(port: u16, routes: Routes, build: impl FnOnce(App) -> App) -> Result<()> {
    tracing_subscriber::fmt().with_env_filter("info,tower_http=warn").compact().init();
    let data = std::env::var_os("TRAZA_DATA")
        .map_or_else(|| std::env::temp_dir().join(format!("traza-dev-{port}")), Into::into);
    let db = Db::open(&data.join("app.sqlite"), false)?;
    prepare(&db)?;
    db.write(&Actor::system("setup"), |tx| {
        let known =
            tx.exists("SELECT 1 FROM identity_principal WHERE principal_id = ?", [SECOND.0])?;
        if known { Ok(()) } else { add_person(tx, SECOND.0, SECOND.1, "platform_admin") }
    })?;
    let cfg = Config {
        mode: Mode::Local,
        bind: ([127, 0, 0, 1], port).into(),
        origin: format!("http://localhost:{port}").parse().expect("a valid local address"),
        release: "dev",
        data: data.clone(),
    };
    let listener = tokio::net::TcpListener::bind(cfg.bind).await?;
    let app = App::new(cfg, db, Pepper::open(&data.join("pepper"))?)
        .gate(LocalGate)
        .with(LiveStatus(Box::new(|| Live { on: false, label: "Fuentes apagadas".into() })));
    tracing::info!("http://localhost:{port} with data in {}", data.display());
    let stop = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    traza_web::serve(Arc::new(build(app)), routes, listener, stop).await
}

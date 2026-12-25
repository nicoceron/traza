//! Traza as a team or the hosted service runs it, where everyone signs in.
//!
//! `cargo run -p traza-access --example hosted` and open <http://localhost:3922>. Without more
//! configuration people enter with a one-time link, and `… --example hosted -- enlace "Name"`
//! prints one for the same data folder. `TRAZA_OIDC_…` and `TRAZA_POLAR_…` turn on the sign-in
//! provider and the payments.

use std::{env, path::PathBuf, sync::Arc};

use traza_access::{install, link, local, routes, settings};
use traza_db::{Db, Pepper};
use traza_kit::{Error, Result};
use traza_web::{App, Config, Mode};

#[tokio::main]
async fn main() -> Result<()> {
    let port: u16 = env::var("TRAZA_PORT").ok().and_then(|port| port.parse().ok()).unwrap_or(3922);
    let data = env::var_os("TRAZA_DATA")
        .map_or_else(|| env::temp_dir().join("traza-hosted"), PathBuf::from);
    let origin = env::var("TRAZA_ORIGIN").unwrap_or_else(|_| format!("http://localhost:{port}"));
    let cfg = Config {
        mode: Mode::Hosted,
        bind: ([127, 0, 0, 1], port).into(),
        origin: origin.parse().map_err(Error::internal)?,
        release: "dev",
        data: data.clone(),
        jobs: true,
        pace: None,
    };
    let db = Db::open(&data.join("app.sqlite"), false)?;
    local::prepare(&db)?;
    let mut words = env::args().skip(1);
    if words.next().as_deref() == Some("enlace") {
        println!("{}", cfg.link(&link::issue(&db, &words.next().unwrap_or_default())?));
        return Ok(());
    }
    tracing_subscriber::fmt().with_env_filter("debug,hyper=info,reqwest=info").init();
    let settings = settings(&cfg.origin)?;
    let listener = tokio::net::TcpListener::bind(cfg.bind).await?;
    tracing::info!("{} with data in {}", cfg.origin, data.display());
    let app = App::new(cfg, db, Pepper::open(&data.join("pepper"))?).with(settings);
    let stop = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    traza_web::serve(Arc::new(install(app)), routes(), listener, stop).await
}

//! Opens the folder, assembles the application and answers until someone stops it.

use std::{
    net::{IpAddr, Ipv4Addr},
    path::PathBuf,
    sync::Arc,
    time::Duration,
};

use tokio::{
    net::{TcpListener, TcpStream},
    sync::watch,
    time::{sleep, timeout},
};
use tracing_subscriber::EnvFilter;
use traza_access::{local, settings};
use traza_db::{Db, Pepper};
use traza_kit::{Error, Result, time};
use traza_net::{Access, Lake, Net, NetConfig, Partner};
use traza_web::{App, Config, Mode, Shared, ui::LiveStatus};
use url::Url;

use crate::{
    RELEASE,
    bring::{self, Bringer},
    cli::Options,
    copies, demo,
    folder::{self, CACHE, Folder, LAKE, PEPPER, Taken},
    open::open,
    pages, slices,
    supply::Supplier,
};

/// The usual port. The next ones are tried when another program has it.
pub const PORT: u16 = 3000;
const PORTS: u16 = 10;
/// How long an answer that already started may take once someone stops Traza.
const LAST: Duration = Duration::from_secs(10);

/// The folder of this command.
pub fn data(options: &Options) -> Result<PathBuf> {
    match &options.data {
        Some(path) => Ok(std::path::absolute(path)?),
        None => folder::usual(),
    }
}

pub async fn run(options: &Options, demo: bool) -> Result<()> {
    let mode = if options.origin.is_some() { Mode::Hosted } else { Mode::Local };
    let bind = network(options)?;
    logs(mode);
    let mut data = data(options)?;
    if demo {
        data.push(demo::FOLDER);
    }
    let folder = match Folder::take(data)? {
        Taken::Mine(folder) => folder,
        Taken::Busy(address) => return already(options, address.as_deref()),
    };
    let listener = listen(bind, options.port).await?;
    let address = listener.local_addr()?;
    let origin = match &options.origin {
        Some(origin) => origin.clone(),
        None => here(address.port())?,
    };
    let cfg = Config {
        mode,
        bind: address,
        origin,
        release: RELEASE,
        data: folder.path.clone(),
        jobs: !options.standby,
        pace: pace()?,
    };
    let app = Arc::new(assemble(cfg, demo)?);
    Supplier::apply(&app)?;
    if demo {
        demo::prepare(&app).await?;
    }
    let home = app.cfg.origin.as_str().trim_end_matches('/').to_owned();
    folder.announce(&home)?;
    welcome(&app, &home, demo);
    if mode == Mode::Local && !options.quiet {
        open(&home);
    }
    answer(app, listener).await
}

/// Where whoever sits at this computer opens Traza.
pub fn here(port: u16) -> Result<Url> {
    Url::parse(&format!("http://localhost:{port}")).map_err(Error::internal)
}

/// Someone wrote `traza` while it was open, which means they want to see it.
fn already(options: &Options, address: Option<&str>) -> Result<()> {
    let address = address.ok_or_else(|| {
        Error::conflict("ALREADY_STARTING", "Traza ya se está abriendo en otra ventana.")
    })?;
    println!("Traza ya está abierta en {address}");
    if options.origin.is_none() && !options.quiet {
        open(address);
    }
    Ok(())
}

/// Other computers may only reach an installation where people sign in.
fn network(options: &Options) -> Result<IpAddr> {
    if let Some(origin) = &options.origin {
        let clean = origin.path() == "/" && origin.query().is_none() && origin.host().is_some();
        if !clean || !matches!(origin.scheme(), "http" | "https") {
            return Err(Error::invalid(
                "ORIGIN_INVALID",
                "La dirección pública va completa y sin nada después del nombre, como https://traza.tuempresa.co.",
            ));
        }
    }
    let bind = options.bind.unwrap_or(IpAddr::V4(Ipv4Addr::LOCALHOST));
    if options.origin.is_none() && !bind.is_loopback() {
        return Err(Error::invalid(
            "ORIGIN_REQUIRED",
            "Para abrir Traza a otros computadores, indica con --origen la dirección que van a escribir.",
        ));
    }
    Ok(bind)
}

/// The chosen port, or the first free one.
async fn listen(ip: IpAddr, chosen: Option<u16>) -> Result<TcpListener> {
    let ports = chosen.map_or(PORT..=PORT + PORTS, |port| port..=port);
    for port in ports {
        if !taken(port).await
            && let Ok(listener) = TcpListener::bind((ip, port)).await
        {
            return Ok(listener);
        }
    }
    let message = match chosen {
        Some(port) => format!("Otro programa usa el puerto {port}. Elige otro con --puerto."),
        None => format!(
            "Otros programas usan los puertos del {PORT} al {}. Elige uno con --puerto.",
            PORT + PORTS
        ),
    };
    Err(Error::conflict("PORT_BUSY", message))
}

/// Whether another program answers at `localhost`. The system may let two programs share a
/// port on different addresses, and then the browser would open the other one.
async fn taken(port: u16) -> bool {
    for address in ["127.0.0.1", "::1"] {
        let tried = timeout(Duration::from_millis(300), TcpStream::connect((address, port))).await;
        if matches!(tried, Ok(Ok(_))) {
            return true;
        }
    }
    false
}

fn assemble(cfg: Config, demo: bool) -> Result<App> {
    let data = cfg.data.clone();
    let db = Db::open(&data.join(folder::DATABASE), !cfg.local())?;
    let mail = traza_mail::settings(&cfg.origin)?;
    let settings = settings(&cfg.origin, mail.is_some())?;
    settings.agree(&db)?;
    local::prepare(&db)?;
    let net = Arc::new(Net::new(NetConfig {
        cache: data.join(CACHE),
        access: Access::Off,
        hosts: slices::HOSTS.concat().into_iter().map(str::to_owned).collect(),
        reroute: reroute()?,
    })?);
    let lake = Lake::new(net.clone(), data.join(LAKE), written("TRAZA_SOCRATA_TOKEN"));
    let supplier = Arc::new(Supplier::new(demo));
    let bringer = Bringer::new(written("TRAZA_PAGE_ROWS").and_then(|rows| rows.parse().ok()));
    let status = supplier.clone();
    let app = App::new(cfg, db, Pepper::open(&data.join(PEPPER))?)
        .with(settings)
        .with(net)
        .with(lake)
        .with(supplier)
        .with(Arc::new(bringer))
        .with(Stop(watch::channel(false).0))
        .with(LiveStatus(Box::new(move || status.now().status())));
    let app = pages::install(slices::install(traza_mail::install(app, mail)?));
    // The demonstration has nothing that anyone would miss.
    Ok(if demo { app } else { app.job("copies", Duration::from_secs(3600), keep) })
}

async fn keep(app: Shared) -> Result<()> {
    tokio::task::spawn_blocking(move || copies::daily(&app.cfg.data, &app.db))
        .await
        .map_err(Error::internal)?
}

fn written(name: &str) -> Option<String> {
    std::env::var(name).ok().map(|value| value.trim().to_owned()).filter(|value| !value.is_empty())
}

/// Tests look at made-up data of one day, so they make Traza live in it. It only works where
/// something stands in for every source.
pub fn calendar() -> Result<()> {
    let Some(days) = written("TRAZA_DAYS_BACK") else { return Ok(()) };
    let days = days.parse().ok().filter(|_| written("TRAZA_REROUTE").is_some());
    let days = days.ok_or_else(|| {
        Error::invalid(
            "DAYS_BACK_INVALID",
            "TRAZA_DAYS_BACK es un número de días y solo sirve en pruebas, junto con TRAZA_REROUTE.",
        )
    })?;
    time::go_back(days);
    Ok(())
}

/// Tests do not wait an hour for the work that repeats. They make all of it repeat after a few
/// seconds.
fn pace() -> Result<Option<Duration>> {
    let Some(seconds) = written("TRAZA_PACE") else { return Ok(None) };
    let seconds = seconds.parse().ok().filter(|_| written("TRAZA_REROUTE").is_some());
    seconds.map(|seconds| Some(Duration::from_secs(seconds))).ok_or_else(|| {
        Error::invalid(
            "PACE_INVALID",
            "TRAZA_PACE es un número de segundos y solo sirve en pruebas, junto con TRAZA_REROUTE.",
        )
    })
}

/// Recorded sources that stand in for the real ones, as `host=http://127.0.0.1:port` or `*=` for
/// any other host, to try Traza without reaching any of them. They can only be on this computer.
fn reroute() -> Result<Vec<(String, Url)>> {
    let Some(text) = written("TRAZA_REROUTE") else { return Ok(Vec::new()) };
    text.split(',')
        .map(|pair| {
            let (host, to) = pair.split_once('=')?;
            let to = Url::parse(to).ok().filter(Partner::is_loopback)?;
            Some((host.to_owned(), to))
        })
        .collect::<Option<_>>()
        .ok_or_else(|| {
            Error::invalid(
                "REROUTE_INVALID",
                "TRAZA_REROUTE solo puede apuntar a este computador, como www.datos.gov.co=http://127.0.0.1:4000.",
            )
        })
}

/// A person at their computer reads what matters. A server writes everything, one line each,
/// for the program that collects it.
fn logs(mode: Mode) {
    let filter = |usual| EnvFilter::try_from_default_env().unwrap_or(usual);
    if mode == Mode::Local {
        tracing_subscriber::fmt()
            .with_env_filter(filter(EnvFilter::new("warn")))
            .with_writer(std::io::stderr)
            .compact()
            .init();
    } else {
        tracing_subscriber::fmt().with_env_filter(filter(EnvFilter::new("info"))).json().init();
    }
}

fn welcome(app: &App, home: &str, demo: bool) {
    if !app.cfg.local() {
        tracing::info!(origin = home, bind = %app.cfg.bind, release = RELEASE, "open");
        return;
    }
    println!("Traza está abierta en {home}");
    if demo {
        println!("Las empresas y las compras de esta demostración son inventadas.");
    } else {
        println!("Todo queda guardado en {}", app.cfg.data.display());
    }
    println!("Para cerrarla, presiona Control + C.");
}

/// Lets a page close Traza, for people who opened it without a terminal.
pub struct Stop(watch::Sender<bool>);

impl Stop {
    pub fn now(&self) {
        self.0.send_replace(true);
    }
}

async fn answer(app: Shared, listener: TcpListener) -> Result<()> {
    let stop = app.get::<Stop>().0.clone();
    let stopped = |mut heard: watch::Receiver<bool>| async move {
        let _ = heard.wait_for(|stop| *stop).await;
    };
    let (first, last) = (stopped(stop.subscribe()), stopped(stop.subscribe()));
    tokio::spawn(async move {
        signal().await;
        stop.send_replace(true);
    });
    tokio::spawn(follow(app.clone()));
    if app.cfg.jobs {
        tokio::spawn(bring::keep_up(app.clone()));
    }
    let serving =
        traza_web::serve(app.clone(), slices::routes().merge(pages::routes()), listener, first);
    tokio::select! {
        done = serving => done?,
        () = async { last.await; sleep(LAST).await } => tracing::warn!("someone was still reading"),
    }
    app.db.checkpoint()?;
    if app.cfg.local() {
        println!("\nTraza se cerró.");
    }
    Ok(())
}

/// Notices what someone chose with `traza datos` while this program is open.
async fn follow(app: Shared) {
    loop {
        sleep(Duration::from_secs(2)).await;
        if let Err(error) = Supplier::apply(&app) {
            tracing::warn!(%error, "data supply not applied");
        }
    }
}

#[cfg(unix)]
async fn signal() {
    use tokio::signal::unix::{SignalKind, signal};
    match signal(SignalKind::terminate()) {
        Ok(mut terminate) => {
            tokio::select! {
                _ = tokio::signal::ctrl_c() => {}
                _ = terminate.recv() => {}
            }
        }
        Err(_) => {
            let _ = tokio::signal::ctrl_c().await;
        }
    }
}

#[cfg(not(unix))]
async fn signal() {
    let _ = tokio::signal::ctrl_c().await;
}

//! What each command does besides opening Traza. All of them work while it is open, except
//! going back to a copy.

use std::path::{Path, PathBuf};

use traza_access::{link as entry, local};
use traza_db::{Actor, Db};
use traza_kit::{Error, Result, fmt, time};
use traza_mail::Letter;

use crate::{
    bring,
    cli::Options,
    copies::{self, Files},
    folder::{DATABASE, Folder},
    start,
    supply::{self, Supply},
};

/// The workspace of a folder that somebody already used.
fn workspace(options: &Options) -> Result<(PathBuf, Db)> {
    let folder = start::data(options)?;
    let path = folder.join(DATABASE);
    if !path.exists() {
        return Err(Error::missing(
            "WORKSPACE_MISSING",
            format!("No hay nada guardado en {}. Escribe traza para empezar.", folder.display()),
        ));
    }
    let db = Db::open(&path, true)?;
    Ok((folder, db))
}

pub fn link(options: &Options, person: &str) -> Result<()> {
    let origin = options.origin.as_ref().ok_or_else(|| {
        Error::invalid(
            "ORIGIN_REQUIRED",
            "Los enlaces son para una instalación compartida. Indica su dirección con --origen.",
        )
    })?;
    let (_, db) = workspace(options)?;
    let path = entry::issue(&db, person)?;
    println!("{}{path}", origin.as_str().trim_end_matches('/'));
    eprintln!("Sirve una vez y vence en una hora.");
    Ok(())
}

pub fn data(options: &Options, wanted: Option<Supply>, tables: &[String]) -> Result<()> {
    let (folder, db) = workspace(options)?;
    if wanted != Some(Supply::Full) && !tables.is_empty() {
        return Err(Error::invalid(
            "TABLES_WITHOUT_COPIES",
            "Las tablas se eligen solo para traerlas completas, como en traza datos completos pagos.",
        ));
    }
    if let Some(supply) = wanted {
        db.write(&Actor::system("supply").within(local::TENANT), |tx| {
            if supply == Supply::Full {
                bring::choose(tx, tables)?;
            }
            supply::choose(tx, supply)
        })?;
    }
    let supply = supply::chosen(&db)?;
    println!("{}. {}", supply.label(), supply.meaning());
    if supply == Supply::Full {
        let tables = bring::wanted(&db)?;
        let bytes = tables.iter().map(|table| table.plan.bytes).sum();
        let count = fmt::count(tables.len() as i64, "tabla", "tablas");
        let free = fmt::bytes(fs4::available_space(&folder)?);
        println!("Son {count}, cerca de {}. En el disco quedan {free} libres.", fmt::bytes(bytes));
        println!(
            "Llegan una por una mientras Traza está abierta. Para detenerlas, escribe traza datos vivo."
        );
    }
    Ok(())
}

/// Sends a letter with the configuration of this terminal and says what came of it.
pub async fn mail(options: &Options, to: &str) -> Result<()> {
    let origin = options.origin.clone().map_or_else(|| start::here(start::PORT), Ok)?;
    let settings = traza_mail::settings(&origin)?.ok_or_else(|| {
        Error::missing(
            "MAIL_CONFIGURATION_MISSING",
            "Esta terminal no tiene los datos del servicio de correo. Son TRAZA_SMTP, TRAZA_SMTP_USER, TRAZA_SMTP_PASSWORD y TRAZA_MAIL_FROM.",
        )
    })?;
    let mailer = traza_mail::alone(settings, &start::data(options)?)?;
    let to = to.trim();
    match mailer.try_out(to, &Letter::sample()).await {
        Ok(()) => {
            println!("El correo salió para {to} desde {}. Mira que haya llegado.", mailer.from());
            Ok(())
        }
        Err(trouble) => Err(Error::unavailable("MAIL_NOT_SENT", trouble.label())),
    }
}

pub fn copy(options: &Options, file: Option<PathBuf>) -> Result<()> {
    let (folder, db) = workspace(options)?;
    let file = file.unwrap_or_else(|| format!("traza-{}.zip", time::today()).into());
    if file.exists() {
        return Err(Error::conflict(
            "COPY_EXISTS",
            format!("Ya hay un archivo en {}. Escribe otro nombre.", file.display()),
        ));
    }
    copies::save(&folder, &db, &file, Files::Inside)?;
    let size = std::fs::metadata(&file)?.len();
    println!("Copia guardada en {} ({}).", std::path::absolute(&file)?.display(), fmt::bytes(size));
    println!("Lleva documentos y claves. Guárdala donde solo tú puedas abrirla.");
    Ok(())
}

pub fn restore(options: &Options, file: &Path) -> Result<()> {
    let folder = Folder::alone(start::data(options)?)?;
    let done = copies::restore(&folder, file)?;
    match done.created_at {
        Some(at) => println!("Volviste a la copia del {}.", time::moment(at)),
        None => println!("Tu espacio de la aplicación anterior ya está en Traza."),
    }
    if let Some(before) = done.before {
        println!("Lo que tenías antes quedó en {}", before.display());
    }
    if done.missing > 0 {
        let files = fmt::count(done.missing as i64, "archivo", "archivos");
        println!("La copia menciona {files} que ya no están en la carpeta.");
    }
    Ok(())
}

pub fn check(options: &Options) -> Result<()> {
    let (_, db) = workspace(options)?;
    db.check()?;
    let histories = db.check_histories()?;
    if let Some(broken) = histories.iter().find(|history| history.broken_event_id.is_some()) {
        return Err(Error::integrity(
            "HISTORY_BROKEN",
            format!(
                "Alguien cambió el historial de {} desde afuera. El primer registro que no cuadra es {}.",
                broken.tenant_id,
                broken.broken_event_id.as_deref().unwrap_or_default()
            ),
        ));
    }
    let events: u64 = histories.iter().map(|history| history.checked_count).sum();
    let events = fmt::count(events, "acción registrada", "acciones registradas");
    println!("Todo está completo. El historial tiene {events}, y ninguna cambió.");
    Ok(())
}

//! Loads a layer from its official source.
//!
//! Nothing in the application calls this. It exists for the downloader, which stays locked: the
//! network refuses these reads unless complete downloads are allowed. Every attempt leaves a
//! sealed trail, and an attempt that fails never touches the edition in use.

pub mod journal;
mod population;
mod service;

use std::{
    fs::{File, TryLockError},
    time::{Duration, Instant},
};

use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result};
use traza_net::Lake;
use traza_web::App;

use self::{
    journal::{Attempt, Phase, Reference},
    service::{MapService, Stop},
};
use crate::{
    builder::{self, Draft, Ready},
    layers::Layer,
    manifest::Manifest,
    service::{Geo, blocking},
};

/// Every host the layers are read from. The downloader has to allow them.
pub const HOSTS: [&str; 5] = [
    "app10.sire.gov.co",
    "datosabiertos.bogota.gov.co",
    "geoportal.dane.gov.co",
    "serviciosgis.catastrobogota.gov.co",
    "sig.simur.gov.co",
];

/// Longest time one layer may take. The largest one has more than a million outlines.
const LONGEST: Duration = Duration::from_secs(6 * 3600);

/// Reads the whole layer again and puts the new edition in use.
pub async fn refresh(app: &App, layer: &'static Layer) -> Result<Manifest> {
    let _alone = lock(app)?;
    settle(app, layer)?;
    builder::sweep(app.get::<Lake>(), layer)?;
    let prior = in_use(app, layer)?;
    let admitted = write(app, |tx| journal::admit(tx, layer, prior))?;
    let ready = match read(app.get::<Lake>(), layer).await {
        Ok(ready) => ready,
        Err(stop) => {
            let error = write(app, |tx| {
                Ok(match stop {
                    Stop::Failed(error) => {
                        journal::interrupt(tx, &admitted, error.code())?;
                        error
                    }
                    Stop::Changed(seen) => {
                        let observed = journal::observe(tx, &admitted, *seen)?;
                        let code = observed.code.clone().unwrap_or_default();
                        journal::interrupt(tx, &observed, &code)?;
                        structure_changed(code)
                    }
                })
            })?;
            return Err(error);
        }
    };
    let candidate = Reference::from(&ready.manifest);
    let prepared = write(app, |tx| journal::prepare(tx, &admitted, candidate))?;
    let manifest = ready.publish()?;
    write(app, |tx| journal::publish(tx, &prepared, None))?;
    Ok(manifest)
}

/// The latest attempts for a layer, newest first.
pub fn attempts(tx: &Tx, layer: &Layer) -> Result<Vec<Attempt>> {
    tx.require("geography:read")?;
    journal::latest(tx, layer)
}

fn write<T>(app: &App, work: impl FnOnce(&Tx) -> Result<T>) -> Result<T> {
    app.db.write(&Actor::system("geo-refresh"), work)
}

/// Only one refresh runs at a time, even from another process. The lock ends with the process.
fn lock(app: &App) -> Result<File> {
    let file = File::create(app.cfg.data.join("geo-refresh.lock"))?;
    match file.try_lock() {
        Ok(()) => Ok(file),
        Err(TryLockError::WouldBlock) => Err(Error::conflict(
            "GEO_REFRESH_RUNNING",
            "Ya se está cargando una capa. Espera a que termine.",
        )),
        Err(TryLockError::Error(error)) => Err(error.into()),
    }
}

/// The edition in use, named as the journal names it.
pub fn in_use(app: &App, layer: &Layer) -> Result<Option<Reference>> {
    let shelved = app.get::<Geo>().shelved(app)?;
    let edition = shelved.edition(layer, None).filter(|edition| !edition.manifest.is_sample());
    Ok(edition.map(|edition| Reference::from(&edition.manifest)))
}

/// Closes the attempts that a stopped process left open. What is in use now says how they ended.
fn settle(app: &App, layer: &Layer) -> Result<()> {
    let now = in_use(app, layer)?;
    write(app, |tx| {
        for open in journal::latest(tx, layer)?.iter().filter(|attempt| attempt.phase.is_open()) {
            if open.candidate.is_some() && open.candidate == now {
                journal::publish(tx, open, Some("GEO_REFRESH_RECONCILED"))?;
            } else if open.prior == now || open.phase != Phase::Prepared {
                let code = open.code.as_deref().unwrap_or("GEO_REFRESH_INTERRUPTED");
                journal::interrupt(tx, open, code)?;
            } else {
                return Err(Error::integrity(
                    "GEO_REFRESH_POINTER_AMBIGUOUS",
                    "La edición en uso no es la que dejó la última carga. Revísala antes de cargar otra.",
                ));
            }
        }
        Ok(())
    })
}

/// Reads the source and leaves a finished edition that nobody uses yet.
async fn read<'a>(lake: &'a Lake, layer: &'static Layer) -> Result<Ready<'a>, Stop> {
    if layer.source.terms_url.is_none() {
        return Err(Stop::Failed(Error::policy(
            "GEO_REUSE_TERMS_UNCONFIRMED",
            "La fuente de esta capa no dice bajo qué condiciones se puede reutilizar.",
        )));
    }
    let net = lake.net();
    let mut zones = match layer.table {
        Some(table) => Some(population::fetch(net, table).await?),
        None => None,
    };
    let mut service = MapService::new(net, layer, Instant::now() + LONGEST)?;
    let mut draft = Draft::begin(lake, layer, At::now())?;
    let read = service
        .read(|mut page| {
            if let Some(zones) = &mut zones {
                zones.join(&mut page)?;
            }
            draft.add(&page)
        })
        .await;
    let acquisition = match read {
        Ok(acquisition) => acquisition,
        Err(stop) => {
            draft.discard();
            return Err(stop);
        }
    };
    let join = zones.map(|zones| zones.record(layer, &acquisition)).transpose();
    match join {
        Ok(join) => Ok(blocking(|| draft.finish(acquisition, join))?),
        Err(error) => {
            draft.discard();
            Err(error.into())
        }
    }
}

fn structure_changed(code: String) -> Error {
    Error::integrity(code, "La fuente cambió su estructura. La edición en uso sigue igual.")
}

/// A rule of the source that was not met.
fn broken(code: &'static str, message: &'static str) -> Error {
    Error::integrity(code, message)
}

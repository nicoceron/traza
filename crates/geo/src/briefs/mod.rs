//! A reading of the map that a person decided to keep: one place, or two compared.
//!
//! A brief holds the exact figures and the sealed record of every edition behind them, so it can
//! be read years later without the layers. A person sees it before saving it, and saving repeats
//! the whole reading. If anything differs from what they saw, nothing is saved.

mod asked;
mod compared;
mod kept;

use traza_cases::{
    Cases, request_hash,
    work::{Evidence, EvidenceKind, Revision},
};
use traza_db::{Key, Tx};
use traza_kit::{At, Error, Result, sha256};
use traza_web::Caller;

pub use asked::{About, Chosen, Request, Save, Spot, is_layer, is_revision};
pub use compared::{Row, exact, rows};
pub use kept::{Opened, Preview, Snapshot};

use crate::service::{Geo, in_service, known};

pub const VERSION: &str = "city-brief/1";
/// Name of the source under which a case keeps a brief.
pub const SOURCE: &str = "geo:city-brief/1";

/// Most bytes of a record and of a reading.
const RECORD: usize = 65_536;
const READING: usize = 262_144;

/// What nobody should conclude from a brief. They travel with it.
const LIMITS: [&str; 5] = [
    "Resultado retenido de las selecciones explícitas; no es una estimación de demanda ni \
     recomendación de inversión.",
    "El círculo y sus filtros no cambian el periodo, universo o método de la fuente.",
    "Los valores ausentes no son cero. Las áreas pueden solaparse; sus totales no deben sumarse \
     como territorios independientes.",
    "Las proyecciones de UPZ y los censos suman unidades completas por punto interior; no estiman \
     personas dentro del círculo.",
    "Las revisiones relacionadas se fijan individualmente; no se afirma una captura atómica de \
     distintas fuentes.",
];

fn unsuitable() -> Error {
    Error::invalid("GEO_BRIEF_INVALID", "Con esa lectura no se puede armar un análisis.")
}

/// Reads every place of the request and seals the answer, without saving anything.
pub async fn preview(caller: &Caller, request: &Request) -> Result<Preview> {
    let (tenant, person) = caller.read(|tx| {
        allowed(caller, tx, request)?;
        Ok((tx.tenant()?.to_owned(), tx.principal_id()?.to_owned()))
    })?;
    let mut snapshots = Vec::new();
    for chosen in &request.selections {
        snapshots.push(keep(caller, chosen).await?);
    }
    let opened: Vec<Opened> = snapshots.iter().map(Snapshot::open).collect::<Result<_>>()?;
    let preview = Preview {
        schema_version: VERSION.into(),
        tenant_id: tenant,
        principal_id: person,
        request: request.clone(),
        snapshots,
        comparison: match &opened[..] {
            [first, second] => compared::compare(first, second)?,
            _ => Vec::new(),
        },
        limitations: LIMITS.map(str::to_owned).into(),
        sha256: String::new(),
    }
    .seal()?;
    // Somebody may have paused a layer or changed a role while the files were being read.
    caller.read(|tx| allowed(caller, tx, request))?;
    Ok(preview)
}

/// Saves the brief as a new case, if it is still the one the person saw.
pub async fn save(caller: &Caller, key: &Key, body: &Save) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    let request = request_hash("create", body);
    // A command that was already saved answers the same, even if its layers are gone by now.
    let done = caller.read(|tx| {
        tx.require("case:create")?;
        cases.operation(tx, key, &request)
    })?;
    if let Some(done) = done {
        return Ok(done);
    }
    let preview = preview(caller, &body.city_brief).await?;
    if preview.sha256 != *body.preview_sha256 {
        return Err(Error::conflict(
            "GEO_BRIEF_PREVIEW_CHANGED",
            "Los datos cambiaron desde que los revisaste. Revísalos de nuevo antes de guardar.",
        ));
    }
    let found = Evidence::with_id(
        &format!("geo-brief-{}", preview.sha256),
        EvidenceKind::Market,
        SOURCE,
        &preview.sha256,
        &preview,
        true,
        At::now(),
    )?;
    caller.write(|tx| {
        if let Some(done) = cases.operation(tx, key, &request)? {
            return Ok(done);
        }
        allowed(caller, tx, &body.city_brief)?;
        cases.create_for(tx, &body.case(), vec![found], key, &request)
    })
}

/// Whether this person may use every layer of the request now. Nothing else can change the state
/// of a layer while a write is open, so the last check before saving is final.
fn allowed(caller: &Caller, tx: &Tx, request: &Request) -> Result<()> {
    tx.require("case:create")?;
    tx.require("geography:read")?;
    for chosen in &request.selections {
        for id in std::iter::once(&chosen.layer_id).chain(chosen.related_revisions.keys()) {
            in_service(caller, known(id)?)?;
        }
    }
    Ok(())
}

async fn keep(caller: &Caller, chosen: &Chosen) -> Result<Snapshot> {
    let geo = caller.get::<Geo>();
    let layer = known(&chosen.layer_id)?;
    let wanted = chosen.wanted();
    let selection = geo.select(caller, layer, &wanted).await?;
    let edition = geo.edition(caller, layer, Some(&chosen.revision_id))?;
    let related: Vec<String> = chosen
        .related_revisions
        .iter()
        .map(|(id, revision)| Ok(geo.edition(caller, known(id)?, Some(revision))?.text.clone()))
        .collect::<Result<_>>()?;
    let reading = traza_kit::canonical(&*selection);
    let mut names: Vec<&str> = selection.totals.iter().map(|total| total.name.as_str()).collect();
    names.sort_unstable();
    let ambiguous = names.windows(2).any(|pair| pair[0] == pair[1]);
    let heavy = reading.len() > READING
        || edition.text.len() > RECORD
        || related.iter().any(|text| text.len() > RECORD);
    if ambiguous || heavy {
        return Err(unsuitable());
    }
    Ok(Snapshot {
        selector: chosen.clone(),
        manifest_json: edition.text.clone(),
        selection_sha256: sha256(&reading),
        selection_json: reading,
        related_manifest_json: related,
    })
}

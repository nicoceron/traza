//! The public tables this slice reads, and what must hold before their rows are used.

use std::{collections::BTreeMap, sync::Arc};

use traza_kit::{At, Error, Result};
use traza_net::{
    Lake,
    lake::{Evidence, Kind, LocalTable, Rows, Select},
};
use traza_source::capability;
use traza_web::{App, ui::Origin};

pub const CONTRACTS: &str = "jbjy-vk9h";
pub const PROCESSES: &str = "p6dx-8zbt";
pub const PLANS: &str = "9sue-ezhx";
pub const PROVIDERS: &str = "qmzu-gj57";
pub const CHANGES: &str = "u8cx-r425";
pub const BIDS: &str = "hgi6-6wh3";
pub const GROUPS: &str = "ceth-n4bn";
pub const LARGE: &str = "6cat-2gcs";
pub const REGISTRY: &str = "c82u-588k";
pub const SHOPS: &str = "nb3d-v3n7";
pub const PAYMENTS: &str = "uymx-8p3j";
pub const PAUSES: &str = "u99c-7mfm";
pub const GUARANTEES: &str = "gjp9-cutm";
pub const PROGRESS: &str = "mfmm-jqmq";
/// What each public body committed, owed and paid, account by account.
pub const SPENDING: &str = "4f7r-epif";
/// Contracts that carry out each public project.
pub const PROJECTS: &str = "uwns-mbwd";
/// Public bodies with the code under which they report their accounts.
pub const BODIES: &str = "5c7g-ptic";

/// Licence these tables were reviewed under. Another one stops new readings until somebody
/// looks at it again.
const LICENCE: &str = "CC_40_BY_SA";

/// Six hours, the time a search answer counts as current.
pub const FRESH: u64 = 21_600;

/// Name people read for a table.
pub fn name(dataset: &str) -> &'static str {
    match dataset {
        CONTRACTS => "SECOP II, contratos",
        PROCESSES => "SECOP II, procesos",
        PLANS => "SECOP II, planes de compra",
        PROVIDERS => "SECOP II, proveedores registrados",
        CHANGES => "SECOP II, modificaciones de contratos",
        BIDS => "SECOP II, proponentes",
        GROUPS => "SECOP II, grupos de proveedores",
        LARGE => "Supersociedades, 10.000 empresas más grandes",
        REGISTRY => "Registro mercantil, RUES",
        SHOPS => "Registro mercantil, establecimientos",
        PAYMENTS => "SECOP II, plan de pagos",
        PAUSES => "SECOP II, suspensiones de contratos",
        GUARANTEES => "SECOP II, garantías",
        PROGRESS => "SECOP II, ejecución de contratos",
        SPENDING => "Contraloría, ejecución de gastos",
        PROJECTS => "DNP, contratos de los proyectos",
        BODIES => "Contaduría, entidades públicas",
        crate::lists::SECOP2 => "SECOP II, multas y sanciones",
        _ => "Portal de datos abiertos",
    }
}

/// Who keeps a table, as a person would say it.
pub fn publisher(dataset: &str) -> &'static str {
    match dataset {
        LARGE => "Supersociedades",
        REGISTRY | SHOPS => "el registro mercantil",
        SPENDING => "la Contraloría",
        PROJECTS => "el DNP",
        BODIES => "la Contaduría",
        _ => "SECOP II",
    }
}

/// The group of sources that a table belongs to. A whole group opens and closes together.
fn group(dataset: &str) -> &'static str {
    match dataset {
        CONTRACTS | PROCESSES | PLANS | PROVIDERS | CHANGES | BIDS | GROUPS | PAYMENTS | PAUSES
        | GUARANTEES | PROGRESS => capability::BUYERS,
        LARGE | REGISTRY | SHOPS => capability::DIRECTORY,
        SPENDING | PROJECTS | BODIES => capability::SPENDING,
        _ => capability::SCREENING,
    }
}

/// Refuses a table while its group of sources is on pause.
pub fn open(app: &App, dataset: &str) -> Result<()> {
    capability::require(app, group(dataset))
}

/// The group of sources that somebody put on pause, when that is why something was not read.
pub fn paused(error: &Error) -> Option<&str> {
    error.detail("capability_id")?.as_str()
}

/// Address where a person can open a table.
pub fn page(dataset: &str) -> String {
    format!("https://{}/d/{dataset}", traza_net::lake::PORTAL)
}

/// The version of a table that a set of rows came from.
#[derive(Debug, Clone)]
pub struct Publication {
    pub dataset: String,
    /// Second in which the portal last changed the rows.
    pub revision: String,
    pub updated_at: Option<At>,
    pub columns: BTreeMap<String, String>,
    /// When this description was read.
    pub read_at: At,
    /// Its rows are made up, for a demonstration.
    pub sample: bool,
}

impl Publication {
    pub fn has(&self, column: &str) -> bool {
        self.columns.contains_key(column)
    }

    /// Whether two descriptions are of the same version of the table.
    pub fn same(&self, other: &Self) -> bool {
        self.revision == other.revision && self.columns == other.columns
    }

    /// Identifies this version of the table among all the ones Traza has read.
    pub fn version(&self) -> String {
        traza_kit::digest(&serde_json::json!({
            "source_id": format!("{}:{}", traza_net::lake::PORTAL, self.dataset),
            "rows_updated_at": self.revision,
            "columns": self.columns,
        }))
    }

    /// Address where the portal publishes this description.
    pub fn url(&self) -> String {
        format!("https://{}/api/views/{}.json", traza_net::lake::PORTAL, self.dataset)
    }
}

/// Second of a revision, as text.
fn stamp(at: Option<At>) -> String {
    at.map_or_else(|| "0".into(), |at| at.timestamp().to_string())
}

/// Describes the stored copy of a table.
pub fn described(table: &LocalTable) -> Publication {
    let manifest = &table.manifest;
    let updated_at = manifest.source_updated_at.or(manifest.finished_at);
    let columns = manifest.columns.iter();
    Publication {
        dataset: manifest.dataset.clone(),
        revision: stamp(updated_at),
        updated_at,
        columns: columns.map(|(name, kind)| (name.clone(), type_name(*kind).into())).collect(),
        read_at: manifest.finished_at.unwrap_or(manifest.started_at),
        sample: manifest.sample,
    }
}

/// Describes a table as it stands, from the stored copy or from the portal. The portal's own
/// description is at most `seconds` old.
pub async fn publication(app: &App, dataset: &str, seconds: u64) -> Result<Publication> {
    open(app, dataset)?;
    published(app.get(), dataset, seconds).await
}

async fn published(lake: &Lake, dataset: &str, seconds: u64) -> Result<Publication> {
    if let Some(table) = lake.local(dataset)? {
        return Ok(described(&table));
    }
    let schema = lake.schema_within(dataset, seconds).await?;
    if schema.licence.as_deref() != Some(LICENCE) {
        tracing::warn!(dataset, licence = ?schema.licence, "licence is not the reviewed one");
        return Err(Error::unavailable(
            "SOURCE_LICENSE_CHANGED",
            "La fuente cambió su licencia de uso. Traza no lee datos nuevos hasta revisarla.",
        )
        .with("dataset_id", dataset));
    }
    let mut columns: BTreeMap<String, String> = schema
        .columns
        .into_iter()
        .map(|(name, kind)| (name, kind.to_ascii_lowercase().replace(' ', "_")))
        .collect();
    columns.insert(":id".into(), "row_identifier".into());
    Ok(Publication {
        dataset: dataset.to_owned(),
        revision: stamp(schema.updated_at),
        updated_at: schema.updated_at,
        columns,
        read_at: schema.fetched_at,
        sample: false,
    })
}

const fn type_name(kind: Kind) -> &'static str {
    match kind {
        Kind::Text => "text",
        Kind::Number => "number",
        Kind::Date => "calendar_date",
        Kind::Flag => "checkbox",
        Kind::Json => "object",
    }
}

/// Asks a table. Every row this slice shows comes through here, so nobody forgets to check that
/// the source is not on pause and that its licence still allows new readings.
pub async fn read(app: &App, select: &Select) -> Result<Rows> {
    read_for(app, group(&select.table), select).await
}

/// The same for an operation that opens and closes on its own. A pause that arrives while the
/// source is answering also counts.
pub async fn read_for(app: &App, group: &str, select: &Select) -> Result<Rows> {
    capability::require(app, group)?;
    let lake = app.get::<Lake>();
    if lake.local(&select.table)?.is_none() {
        published(lake, &select.table, 3600).await?;
    }
    let rows = lake.select(select).await?;
    capability::require(app, group)?;
    Ok(rows)
}

/// Digest and size of what Traza keeps from an answer, written in one fixed form.
pub fn kept(body: &impl serde::Serialize) -> (String, u64) {
    let text = traza_kit::canonical(body);
    (traza_kit::sha256(&text), text.len() as u64)
}

/// Rows of a stored table that can be looked through whole while somebody waits.
pub const SMALL: u64 = 60_000;

/// A table kept here that is small enough to look through whole.
pub fn small(app: &App, dataset: &str) -> Result<Option<Arc<LocalTable>>> {
    open(app, dataset)?;
    Ok(app.get::<Lake>().local(dataset)?.filter(|table| table.manifest.rows <= SMALL))
}

/// Whether the stored copy of a table is made-up data for demonstrations.
pub fn sample(lake: &Lake, dataset: &str) -> bool {
    matches!(lake.local(dataset), Ok(Some(table)) if table.manifest.sample)
}

/// Whether this installation shows made-up data instead of what the sources say. What it read in
/// one of these two ways never answers in the other.
pub fn demonstration(lake: &Lake) -> bool {
    sample(lake, CONTRACTS)
}

/// The line under a page that says where its rows came from and when they were read.
pub fn origin(lake: &Lake, evidence: &Evidence) -> Origin {
    let dataset = &evidence.dataset;
    let origin = Origin::new(name(dataset)).href(page(dataset)).at(evidence.fetched_at);
    if sample(lake, dataset) { origin.note("Datos de ejemplo, inventados") } else { origin }
}

/// Whether an error means that this installation does not ask sources, rather than a failure.
pub fn switched_off(error: &Error) -> bool {
    error.is("LIVE_DATA_OFF") || error.is("SOURCE_NOT_ALLOWED")
}

/// Refuses a question that no source could answer, with the text of `messages/market.tsv`.
pub fn refused(code: &'static str, field: &'static str) -> Error {
    let text = traza_kit::error::explain(code).unwrap_or("Revisa lo que escribiste.");
    Error::invalid(code, text).on(field)
}

/// A whole number as text. Some tables write a decimal part made of zeros.
pub fn whole(text: &str) -> Option<&str> {
    let digits = match text.trim().split_once('.') {
        Some((whole, rest)) if !rest.is_empty() && rest.bytes().all(|b| b == b'0') => whole,
        _ => text.trim(),
    };
    digits.bytes().all(|b| b.is_ascii_digit()).then_some(digits).filter(|text| !text.is_empty())
}

/// Gives a source failure the code that callers of one operation have always received.
pub fn renamed(error: Error, disabled: &'static str, prefix: &str) -> Error {
    if switched_off(&error) {
        return Error::unavailable(disabled, error.message().to_owned());
    }
    let suffix = match error.code() {
        "SOURCE_RATE_LIMITED" => "RATE_LIMITED",
        "SOURCE_TOO_LARGE" => "TOO_LARGE",
        "SOURCE_FORMAT_CHANGED" => "FORMAT_INVALID",
        "SOURCE_BUSY" => "TIMEOUT",
        "SOURCE_UNAVAILABLE"
        | "SOURCE_RESTING"
        | "SOURCE_INTERRUPTED"
        | "SOURCE_GONE"
        | "SOURCE_DENIED"
        | "SOURCE_REJECTED_QUERY" => "UNAVAILABLE",
        "COLUMN_MISSING" => "CHANGED",
        _ => return error,
    };
    Error::unavailable(format!("{prefix}_SOURCE_{suffix}"), error.message().to_owned())
}

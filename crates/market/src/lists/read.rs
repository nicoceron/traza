//! Reads each list from its source, or from its made-up counterpart in a demonstration.

use traza_kit::{At, Error, Result};
use traza_net::{Access, Fetch, Lake, Net, Via, lake::PORTAL};
use traza_web::App;
use url::Url;

use super::{
    List, Source, bank, colombia,
    entry::Entry,
    eu,
    keep::{CURRENT, Part, made_from},
    ofac, un,
};
use crate::portal::{self, demonstration, kept};

const EU_TOKEN: &str = "TRAZA_EU_SANCTIONS_TOKEN";
const BANK_KEY: &str = "TRAZA_WORLD_BANK_KEY";

/// What a source gave for a list.
pub(super) struct Reading {
    /// The source was asked, instead of reading something this installation already had.
    pub live: bool,
    pub entries: Vec<Entry>,
    pub parts: Vec<Part>,
    pub published: Option<String>,
    pub gaps: Vec<String>,
    /// Version of the stored table it came from, when it was one.
    pub made_from: Option<String>,
    pub sample: bool,
}

/// Whether what this installation has now for a list is made up.
pub(super) fn made_up(lake: &Lake, list: &List) -> bool {
    match list.source {
        Source::Table(dataset) | Source::People(dataset) => portal::sample(lake, dataset),
        Source::Ofac | Source::Un | Source::Eu | Source::Bank => demonstration(lake),
    }
}

/// Why this installation would not ask the source of a list, when that is so.
pub fn closed(app: &App, list: &List) -> Option<Error> {
    let lake = app.get::<Lake>();
    let file = match list.source {
        Source::Ofac => Some(ofac::MAIN),
        Source::Un => Some(un::FILE),
        Source::Eu => Some(eu::FILE),
        Source::Bank => Some(bank::FILE),
        Source::Table(_) | Source::People(_) => None,
    };
    let here = match file {
        Some(url) => demonstration(lake) && sample(url).is_some(),
        None => matches!(made_from(lake, list), Ok(Some(_))),
    };
    if here {
        return None;
    }
    let url = file.and_then(|url| Url::parse(url).ok());
    let host = url.as_ref().and_then(Url::host_str).unwrap_or(PORTAL);
    let refused = (!lake.net().allows(host))
        .then(|| Error::forbidden("SOURCE_NOT_ALLOWED", "Traza no lee esta lista."));
    match list.source {
        // Nobody has confirmed yet that it may be read, whether sources are on or off.
        Source::Un if refused.is_some() => refused,
        _ if lake.net().access() == Access::Off => Some(Net::off()),
        _ if refused.is_some() => refused,
        Source::Eu => secret(EU_TOKEN).err(),
        Source::Bank => secret(BANK_KEY).err(),
        _ => None,
    }
}

pub(super) async fn read(app: &App, source: Source) -> Result<Reading> {
    match source {
        Source::Ofac => ofac(app).await,
        Source::Un => {
            let read = file(app, Fetch::new(address(un::FILE)?)).await?;
            let found = un::read(&read.body)?;
            let gaps = (found.left_out > 0).then(|| "UN_ENTITY_SCHEMA_PARTIAL".to_owned());
            let mut reading = Reading::of(app, found.entries, read);
            reading.published = found.generated;
            reading.gaps.extend(gaps);
            Ok(reading)
        }
        Source::Eu => {
            let mut url = address(eu::FILE)?;
            url.query_pairs_mut().append_pair("token", &secret(EU_TOKEN)?);
            let read = file(app, Fetch::new(url).max_bytes(eu::BYTES).timeout(90)).await?;
            let (entries, published) = eu::read(&read.body)?;
            Ok(Reading { published, ..Reading::of(app, entries, read) })
        }
        Source::Bank => {
            let mut fetch = Fetch::new(address(bank::FILE)?);
            if !demonstration(app.get::<Lake>()) {
                fetch = fetch.header("apikey", secret(BANK_KEY)?);
            }
            let read = file(app, fetch).await?;
            Ok(Reading::of(app, bank::read(&read.body)?, read))
        }
        Source::Table(dataset) => table(app, dataset).await,
        Source::People(_) => Err(Error::internal("this list is asked about one person at a time")),
    }
}

impl Reading {
    fn of(app: &App, entries: Vec<Entry>, file: File) -> Self {
        let part = Part { kept_sha256: kept(&entries).0, ..file.part };
        Self {
            live: file.live,
            entries,
            parts: vec![part],
            published: None,
            gaps: Vec::new(),
            made_from: None,
            sample: demonstration(app.get::<Lake>()),
        }
    }
}

/// The main names are needed. Without the other names the copy says that it is incomplete, and
/// without the countries it only has less to tell two companies apart.
async fn ofac(app: &App) -> Result<Reading> {
    let main = file(app, Fetch::new(address(ofac::MAIN)?)).await?;
    let mut entries = ofac::main(&main.body)?;
    let (names, places) = tokio::join!(
        file(app, Fetch::new(address(ofac::OTHER_NAMES)?)),
        file(app, Fetch::new(address(ofac::PLACES)?)),
    );
    if let Ok(countries) = places.and_then(|file| ofac::countries(&file.body)) {
        for entry in &mut entries {
            entry.country = countries.get(&entry.record).cloned();
        }
    }
    let names = names.and_then(|file| Ok((ofac::other_names(&file.body, &entries)?, file.part)));
    let mut reading = Reading::of(app, entries, main);
    match names {
        Ok((names, part)) => {
            reading.parts.push(Part { kept_sha256: kept(&names).0, ..part });
            reading.entries.extend(names);
        }
        Err(error) => reading.gaps.push(error.code().to_owned()),
    }
    Ok(reading)
}

async fn table(app: &App, dataset: &str) -> Result<Reading> {
    let published = portal::publication(app, dataset, 3600).await?;
    let (entries, rows) = colombia::read(app, dataset).await?;
    if rows.evidence.via == Via::Stale {
        return Err(Error::unavailable("SOURCE_UNAVAILABLE", "La fuente oficial no respondió."));
    }
    let local = app.get::<Lake>().local(dataset)?;
    let part = Part {
        url: portal::page(dataset),
        read_at: rows.evidence.fetched_at,
        sha256: rows.evidence.sha256.clone(),
        bytes: kept(&rows.rows).1,
        kept_sha256: kept(&entries).0,
    };
    Ok(Reading {
        live: rows.evidence.via == Via::Live,
        entries,
        parts: vec![part],
        published: published.updated_at.map(|at| at.stamp()),
        gaps: (!rows.evidence.complete).then(|| "LIST_CUT".to_owned()).into_iter().collect(),
        made_from: local.as_ref().map(|table| table.manifest.generation.clone()),
        sample: local.is_some_and(|table| table.manifest.sample),
    })
}

fn address(url: &str) -> Result<Url> {
    Url::parse(url).map_err(Error::internal)
}

/// A key the operator sets for a source that asks for one.
fn secret(name: &str) -> Result<String> {
    std::env::var(name).ok().filter(|key| !key.trim().is_empty()).ok_or_else(|| {
        Error::unavailable(
            "LIST_KEY_MISSING",
            "Esta fuente pide una clave que falta en la instalación de Traza.",
        )
    })
}

struct File {
    body: Vec<u8>,
    part: Part,
    live: bool,
}

/// One file of a list, or its made-up counterpart in a demonstration. An older one is never
/// taken for a new reading, because the copy of the list already is that.
async fn file(app: &App, fetch: Fetch) -> Result<File> {
    let lake = app.get::<Lake>();
    let mut address = fetch.url.clone();
    address.set_query(None);
    let part = |sha256: String, bytes: usize, read_at: At| Part {
        url: address.to_string(),
        read_at,
        sha256,
        bytes: bytes as u64,
        kept_sha256: String::new(),
    };
    if demonstration(lake)
        && let Some(text) = sample(address.as_str())
    {
        let part = part(traza_kit::sha256(text), text.len(), At::now());
        return Ok(File { body: text.as_bytes().to_vec(), part, live: false });
    }
    let fetch = fetch.fresh(CURRENT.num_seconds().unsigned_abs() / 2).strict();
    let reply = lake.net().get(fetch).await?;
    let part = part(reply.sha256.clone(), reply.bytes.len(), reply.fetched_at);
    Ok(File { body: reply.bytes.to_vec(), part, live: reply.via == Via::Live })
}

/// Made-up files. The list of the European Union has none on purpose, so that a demonstration
/// also shows what happens when a list cannot be read.
fn sample(url: &str) -> Option<&'static str> {
    match url {
        ofac::MAIN => Some(include_str!("../../sample/lists/ofac-sdn.csv")),
        ofac::OTHER_NAMES => Some(include_str!("../../sample/lists/ofac-alt.csv")),
        ofac::PLACES => Some(include_str!("../../sample/lists/ofac-add.csv")),
        un::FILE => Some(include_str!("../../sample/lists/onu.xml")),
        bank::FILE => Some(include_str!("../../sample/lists/banco-mundial.json")),
        _ => None,
    }
}

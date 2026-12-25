//! The public catalogue of microdata of the DANE, which says what studies exist and what each
//! one asked. It answers from the copy stored here or, when there is none, from the DANE.

use chrono::TimeDelta;
use serde::{Deserialize, de::DeserializeOwned};
use serde_json::{Map, Value};
use traza_kit::{At, Error, Result};
use traza_net::{
    Access, Fetch, Net, Reply,
    lake::{Kind, Lake, Loader, Manifest, Rec, Select, eq},
};
use traza_web::Shared;
use url::Url;

pub const HOST: &str = "microdatos.dane.gov.co";
/// Tables with the stored copy.
pub const STUDIES: &str = "dane-anda-studies";
pub const VARIABLES: &str = "dane-anda-variables";

/// What a study says about itself.
const ABOUT: [&str; 7] =
    ["id", "idno", "title", "year_start", "year_end", "data_access_type", "form_model"];
/// What a question says about itself. The DANE has used several names for some parts, and the
/// stored copy uses the first one.
const PARTS: [&[&str]; 5] = [
    &["file_id", "fid"],
    &["file_name"],
    &["variable_id", "vid", "id"],
    &["name", "var_name"],
    &["label", "labl"],
];
/// How long an answer is current, in seconds.
const DAY: u64 = 86_400;
/// The same for the answers a stored copy is made from.
const MONTH: u64 = 30 * DAY;
const PAGE: usize = 100;
const MAX_PAGES: usize = 20;

#[derive(Deserialize)]
struct Listed {
    result: ListedRows,
}

#[derive(Deserialize)]
struct ListedRows {
    rows: Vec<Map<String, Value>>,
}

#[derive(Deserialize)]
struct ListedQuestions {
    variables: Vec<Map<String, Value>>,
}

/// Every study of the catalogue and when the list was read.
pub async fn studies(lake: &Lake) -> Result<(Vec<Rec>, At)> {
    if lake.local(STUDIES)?.is_some() {
        let answer = lake.select(&Select::from(STUDIES).limit(10_000)).await?;
        return Ok((answer.rows, answer.evidence.fetched_at));
    }
    list(lake.net(), DAY).await
}

/// What a study asked, in the order of its files. `id` is its number in the catalogue and
/// `idno` the code the DANE gave it.
pub async fn questions(lake: &Lake, id: &str, idno: &str) -> Result<Vec<Rec>> {
    if lake.local(VARIABLES)?.is_some() {
        let select = Select::from(VARIABLES).filter(eq("study_id", id)).asc("position");
        let kept = lake.select(&select.limit(50_000)).await?.rows;
        if !kept.is_empty() {
            return Ok(kept);
        }
    }
    Ok(asked(lake.net(), idno, DAY).await?.0)
}

/// Module, name of the module, code of the question, short name and text.
pub fn parts(question: &Rec) -> [Option<String>; 5] {
    PARTS.map(|names| names.iter().find_map(|name| question.string(name)))
}

async fn list(net: &Net, fresh: u64) -> Result<(Vec<Rec>, At)> {
    let mut rows = Vec::new();
    let mut read_at = At::now();
    for page in 1..=MAX_PAGES {
        let address = format!("https://{HOST}/index.php/api/catalog/search?ps={PAGE}&page={page}");
        let address = Url::parse(&address).map_err(Error::internal)?;
        let (found, reply): (Listed, Reply) = json(net, address, fresh).await?;
        read_at = read_at.min(reply.fetched_at);
        let count = found.result.rows.len();
        rows.extend(found.result.rows.into_iter().map(Rec::new));
        if count < PAGE {
            break;
        }
    }
    Ok((rows, read_at))
}

async fn asked(net: &Net, idno: &str, fresh: u64) -> Result<(Vec<Rec>, Reply)> {
    let mut address =
        Url::parse(&format!("https://{HOST}/index.php/api/catalog")).map_err(Error::internal)?;
    if let Ok(mut path) = address.path_segments_mut() {
        path.push(idno).push("variables");
    }
    let (found, reply): (ListedQuestions, Reply) = json(net, address, fresh).await?;
    Ok((found.variables.into_iter().map(Rec::new).collect(), reply))
}

async fn json<T: DeserializeOwned>(net: &Net, address: Url, fresh: u64) -> Result<(T, Reply)> {
    let fetch = Fetch::new(address).header("accept", "application/json").fresh(fresh);
    let reply = net.get(fetch).await?;
    Ok((reply.json()?, reply))
}

/// Keeps a complete copy, so that people can search in what every survey asked. It only reads
/// where complete downloads are allowed, one address at a time. The answers stay stored, so a
/// copy that was interrupted goes on where it was.
pub async fn keep_copy(app: Shared) -> Result<()> {
    let lake = app.get::<Lake>();
    let recent = |table: &str| -> Result<bool> {
        let table = lake.local(table)?;
        let since = At::now() - TimeDelta::seconds(MONTH as i64);
        Ok(table.is_some_and(|table| !table.manifest.sample && table.manifest.started_at > since))
    };
    if lake.net().access() != Access::Bulk || (recent(STUDIES)? && recent(VARIABLES)?) {
        return Ok(());
    }
    let (studies, _) = list(lake.net(), MONTH).await?;
    let mut copy = lake.loader(questions_manifest())?;
    if let Err(error) = copy_questions(lake.net(), &studies, &mut copy).await {
        copy.discard();
        return Err(error);
    }
    lake.publish(copy)?;
    let mut copy = lake.loader(studies_manifest(studies.len()))?;
    let rows: Vec<Map<String, Value>> = studies.into_iter().map(Rec::into_map).collect();
    if let Err(error) = copy.append(&rows, &traza_kit::digest(&rows)) {
        copy.discard();
        return Err(error);
    }
    lake.publish(copy)?;
    Ok(())
}

async fn copy_questions(net: &Net, studies: &[Rec], copy: &mut Loader) -> Result<()> {
    for study in studies {
        let (Some(id), Some(idno)) = (study.string("id"), study.string("idno")) else { continue };
        if net.access() != Access::Bulk {
            return Err(Net::off());
        }
        let (rows, reply) = match asked(net, &idno, MONTH).await {
            Ok(found) => found,
            // One study without a readable list does not stop the others. Opening that study
            // asks the DANE again.
            Err(error) if error.is("SOURCE_FORMAT_CHANGED") || !error.retryable() => continue,
            Err(error) => return Err(error),
        };
        let row = |(position, question): (usize, &Rec)| {
            let texts = PARTS.map(|names| names[0]).into_iter().zip(parts(question));
            let texts = texts.filter_map(|(name, text)| Some((name.to_owned(), text?.into())));
            let mut row: Map<String, Value> = texts.collect();
            row.insert("study_id".into(), id.as_str().into());
            row.insert("position".into(), position.into());
            row
        };
        let rows: Vec<Map<String, Value>> = rows.iter().enumerate().map(row).collect();
        copy.append(&rows, &reply.sha256)?;
    }
    copy.index(["study_id"])
}

fn studies_manifest(expected: usize) -> Manifest {
    let columns = ABOUT.map(|name| (name.to_owned(), Kind::Text)).to_vec();
    manifest(STUDIES, "Catálogo de microdatos del DANE", columns, Some(expected as u64))
}

fn questions_manifest() -> Manifest {
    let own = [("study_id".to_owned(), Kind::Text), ("position".to_owned(), Kind::Number)];
    let parts = PARTS.map(|names| (names[0].to_owned(), Kind::Text));
    let columns = own.into_iter().chain(parts).collect();
    manifest(VARIABLES, "Preguntas de las encuestas del DANE", columns, None)
}

fn manifest(
    dataset: &str,
    name: &str,
    columns: Vec<(String, Kind)>,
    expected: Option<u64>,
) -> Manifest {
    let now = At::now();
    Manifest {
        dataset: dataset.into(),
        name: name.into(),
        generation: now.timestamp_millis().to_string(),
        started_at: now,
        finished_at: None,
        source_updated_at: None,
        columns,
        excluded: Vec::new(),
        rows: 0,
        expected,
        sha256: String::new(),
        sample: false,
    }
}

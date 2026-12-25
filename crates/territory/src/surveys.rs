//! Which surveys the DANE has and what each one asked. A study is only a lead: it answers a
//! question when it also has published figures, which are in [`crate::estimates`].

use std::collections::{BTreeMap, BTreeSet, HashSet};

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_kit::{At, Check, Error, Limit, Result, Rule, Str, choice, rule, text::words};
use traza_net::{
    Fetch, Net,
    lake::{Lake, Rec, Select, all, any, eq, has},
};
use traza_web::App;
use url::Url;

use crate::{
    data,
    estimates::{self, Published, REGISTRY, typed},
};

/// Public catalogue of the microdata the DANE publishes.
pub const HOST: &str = "microdatos.dane.gov.co";
/// Tables with a stored copy of that catalogue.
pub const STUDIES: &str = "dane-anda-studies";
pub const VARIABLES: &str = "dane-anda-variables";
const DAY: u64 = 86_400;
const PAGE: usize = 100;
const MAX_PAGES: usize = 20;

choice! {
    pub enum Kind {
        Study = "anda_study" => "Estudio del DANE",
        Publication = "official_publication" => "Publicación oficial",
    }
}

/// One survey of one period.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Study {
    pub study_id: String,
    pub idno: Option<String>,
    pub title: String,
    pub family: Option<String>,
    pub study_url: String,
    pub record_type: Kind,
    #[serde(default)]
    pub years: Option<(String, String)>,
    /// How the DANE lets people use its records.
    #[serde(default)]
    pub access: Option<String>,
}

/// The studies known now, and whether they are all of them.
pub struct Catalogue {
    pub studies: Vec<Study>,
    /// When the complete list was read. `None` when only the surveys with figures are known.
    pub listed_at: Option<At>,
    pub missing: Option<Error>,
}

#[derive(Debug, Serialize)]
pub struct Summary {
    pub study_id: String,
    pub title: String,
    pub family: Option<String>,
    pub study_url: String,
    pub variable_count: usize,
    pub record_type: Kind,
    pub indicator_count: usize,
    pub semantic_approved: bool,
    pub access_status: String,
    pub source_observed_at: Option<At>,
}

#[derive(Debug, Serialize)]
pub struct StudyPage {
    pub version: &'static str,
    pub registry_revision: &'static str,
    pub items: Vec<Summary>,
    pub total: usize,
    pub offset: usize,
    pub limit: usize,
    pub families: BTreeSet<String>,
    pub anda_study_count: usize,
}

/// One thing a survey asked.
#[derive(Debug, Clone, Serialize)]
pub struct Variable {
    pub module_id: String,
    pub module: Option<String>,
    pub definition_id: String,
    pub code: Option<String>,
    pub label: Option<String>,
    pub position: usize,
}

#[derive(Debug, Serialize)]
pub struct StudyDetail {
    pub version: &'static str,
    pub registry_revision: &'static str,
    pub study: Summary,
    pub variables: Vec<Variable>,
    pub total: usize,
    pub offset: usize,
    pub limit: usize,
}

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Search {
    #[serde(default)]
    pub query: Str<0, 120>,
    #[serde(default)]
    pub family: Str<0, 80>,
    #[serde(default)]
    pub offset: usize,
    #[serde(default)]
    pub limit: Limit<20, 100>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Within {
    #[serde(default)]
    pub query: Str<0, 120>,
    #[serde(default)]
    pub offset: usize,
    #[serde(default)]
    pub limit: Limit<100, 100>,
}

impl Check for Search {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.offset <= 100_000, "SURVEY_PAGE_INVALID", "offset");
        Ok(())
    }
}

impl Check for Within {
    fn check(&self) -> Result<(), Rule> {
        rule!(self.offset <= 100_000, "SURVEY_PAGE_INVALID", "offset");
        Ok(())
    }
}

/// Everything known about the surveys of the DANE. The complete list is optional: without it,
/// the surveys that have figures still answer.
pub async fn catalogue(app: &App) -> Catalogue {
    let mut studies: BTreeMap<String, Study> = data::json::<Vec<Study>>(data::STUDIES)
        .into_iter()
        .map(|s| (s.study_id.clone(), s))
        .collect();
    let (listed_at, missing) = match listed(app).await {
        Ok((rows, at)) => {
            for study in rows.iter().filter_map(study) {
                let known = studies.get(&study.study_id).and_then(|known| known.family.clone());
                let family = known.or(study.family);
                studies.insert(study.study_id.clone(), Study { family, ..study });
            }
            (Some(at), None)
        }
        Err(error) => (None, Some(error)),
    };
    let mut studies: Vec<Study> = studies.into_values().collect();
    studies.sort_by_cached_key(|study| {
        let number = study.study_id.parse::<i64>().unwrap_or_default();
        (std::cmp::Reverse(study.figures()), -number, study.study_id.clone())
    });
    Catalogue { studies, listed_at, missing }
}

/// The complete list, from the stored copy or from the DANE at most once a day.
async fn listed(app: &App) -> Result<(Vec<Rec>, At)> {
    let lake = app.get::<Lake>();
    if lake.local(STUDIES)?.is_some() {
        let answer = lake.select(&Select::from(STUDIES).limit(10_000)).await?;
        return Ok((answer.rows, answer.evidence.fetched_at));
    }
    let mut rows = Vec::new();
    let mut read_at = At::now();
    for page in 1..=MAX_PAGES {
        let address = format!("https://{HOST}/index.php/api/catalog/search?ps={PAGE}&page={page}");
        let (found, at): (Listed, At) = json(lake.net(), &address).await?;
        read_at = read_at.min(at);
        let count = found.result.rows.len();
        rows.extend(found.result.rows.into_iter().map(Rec::new));
        if count < PAGE {
            break;
        }
    }
    Ok((rows, read_at))
}

#[derive(Deserialize)]
struct Listed {
    result: ListedRows,
}

#[derive(Deserialize)]
struct ListedRows {
    rows: Vec<Map<String, Value>>,
}

#[derive(Deserialize)]
struct ListedVariables {
    variables: Vec<Map<String, Value>>,
}

async fn json<T: serde::de::DeserializeOwned>(net: &Net, address: &str) -> Result<(T, At)> {
    let url = Url::parse(address).map_err(Error::internal)?;
    let fetch = Fetch::new(url).header("accept", "application/json").fresh(DAY);
    let reply = net.get(fetch).await?;
    Ok((reply.json()?, reply.fetched_at))
}

fn study(row: &Rec) -> Option<Study> {
    let id = row.string("id")?;
    if id.len() > 8 || !id.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    let title = row.string("title")?;
    let years = row.string("year_start").map(|from| {
        let to = row.string("year_end").unwrap_or_else(|| from.clone());
        (from, to)
    });
    Some(Study {
        idno: row.string("idno"),
        family: acronym(&title),
        study_url: format!("https://{HOST}/index.php/catalog/{id}"),
        study_id: id,
        title,
        record_type: Kind::Study,
        years,
        access: row.string("data_access_type").or_else(|| row.string("form_model")),
    })
}

/// The initials a study carries in its title: `Gran Encuesta Integrada de Hogares - GEIH - 2026`.
fn acronym(title: &str) -> Option<String> {
    title.split(['-', '–', '(', ')']).map(str::trim).find(|part| initials(part)).map(str::to_owned)
}

/// Whether part of a title is only initials, such as `GEIH` or `ENTIC Hogares`.
fn initials(part: &str) -> bool {
    let mut words = part.split(' ');
    let capitals = |word: &str| {
        (2..=12).contains(&word.len()) && word.bytes().all(|byte| byte.is_ascii_uppercase())
    };
    words.next().is_some_and(capitals) && words.count() <= 1
}

impl Study {
    /// How many published figures are ready to use.
    pub fn figures(&self) -> usize {
        estimates::of_study(&self.study_id).count()
    }

    /// Its name and its period, from a title such as `Encuesta de Consumo Cultural - ECC - 2020`.
    pub fn named(&self) -> (String, Option<String>) {
        let title = self.title.replace('–', "-").replace(" -", "- ");
        let year =
            |word: &String| word.len() == 4 && word.bytes().all(|byte| byte.is_ascii_digit());
        let dated = |part: &str| {
            let words = words(part);
            words.len() <= 3 && words.iter().any(year)
        };
        let (mut name, mut period): (Vec<String>, Vec<String>) = Default::default();
        for part in title.split("- ") {
            let part = part.split_whitespace().collect::<Vec<_>>().join(" ");
            if name.is_empty() {
                name.push(part);
            } else if dated(&part) {
                period.push(part.to_lowercase().replace('-', " a "));
            } else if !part.is_empty() && !initials(&part) {
                name.push(part);
            }
        }
        (name.join(" - "), (!period.is_empty()).then(|| period.join(" a ")))
    }

    fn summary(&self, listed_at: Option<At>, variables: usize) -> Summary {
        Summary {
            study_id: self.study_id.clone(),
            title: self.title.replace('\n', " "),
            family: self.family.clone(),
            study_url: self.study_url.clone(),
            variable_count: variables,
            record_type: self.record_type,
            indicator_count: self.figures(),
            semantic_approved: false,
            access_status: self.access.clone().unwrap_or_else(|| "published_aggregate_only".into()),
            source_observed_at: listed_at,
        }
    }

    fn matches(&self, typed: &[String]) -> bool {
        let text = format!(
            "{} {} {}",
            self.title,
            self.idno.as_deref().unwrap_or_default(),
            self.family.as_deref().unwrap_or_default()
        );
        let own = words(&text);
        typed.iter().all(|word| own.iter().any(|known| known.starts_with(word)))
            || estimates::of_study(&self.study_id).any(|row| row.matches(typed))
    }
}

impl Catalogue {
    pub fn get(&self, id: &str) -> Option<&Study> {
        self.studies.iter().find(|study| study.study_id == id)
    }

    pub fn families(&self) -> BTreeSet<String> {
        self.studies.iter().filter_map(|study| study.family.clone()).collect()
    }
}

/// Studies whose name, figures or questions mention every word, those with figures first.
pub async fn search(app: &App, asked: &Search) -> Result<(StudyPage, Catalogue)> {
    let typed = typed(&asked.query)?;
    let catalogue = catalogue(app).await;
    let asked_about = asking(app, &typed).await?;
    let found: Vec<&Study> = catalogue
        .studies
        .iter()
        .filter(|study| {
            (asked.family.is_empty() || study.family.as_deref() == Some(&*asked.family))
                && (typed.is_empty()
                    || asked_about.contains(&study.study_id)
                    || study.matches(&typed))
        })
        .collect();
    let counts = variable_counts(app).await?;
    let summary = |study: &&Study| {
        let variables = counts.get(&study.study_id).copied().unwrap_or_default();
        study.summary(catalogue.listed_at, variables)
    };
    let page = StudyPage {
        version: "survey-discovery/1",
        registry_revision: REGISTRY,
        items: found.iter().skip(asked.offset).take(*asked.limit).map(summary).collect(),
        total: found.len(),
        offset: asked.offset,
        limit: *asked.limit,
        families: catalogue.families(),
        anda_study_count: catalogue
            .studies
            .iter()
            .filter(|study| study.record_type == Kind::Study)
            .count(),
    };
    Ok((page, catalogue))
}

/// Studies with a stored variable that mentions every word.
async fn asking(app: &App, typed: &[String]) -> Result<HashSet<String>> {
    let lake = app.get::<Lake>();
    if typed.is_empty() || lake.local(VARIABLES)?.is_none() {
        return Ok(HashSet::new());
    }
    let mention = typed.iter().map(|word| any([has("label", word), has("name", word)]));
    let select =
        Select::from(VARIABLES).columns(["study_id"]).group(["study_id"]).filter(all(mention));
    let answer = lake.select(&select.limit(10_000)).await?;
    Ok(answer.rows.iter().filter_map(|row| row.string("study_id")).collect())
}

async fn variable_counts(app: &App) -> Result<BTreeMap<String, usize>> {
    let lake = app.get::<Lake>();
    if lake.local(VARIABLES)?.is_none() {
        return Ok(BTreeMap::new());
    }
    let select =
        Select::from(VARIABLES).columns(["study_id"]).count("n").group(["study_id"]).limit(10_000);
    let answer = lake.select(&select).await?;
    let counted = answer.rows.iter().filter_map(|row| {
        Some((row.string("study_id")?, usize::try_from(row.integer("n")?).ok()?))
    });
    Ok(counted.collect())
}

fn unknown() -> Error {
    Error::missing("SURVEY_NOT_FOUND", "Esa encuesta no está en el catálogo que Traza conoce.")
}

/// A study with the questions it asked, from the stored copy or from the DANE.
pub async fn open(app: &App, id: &str, within: &Within) -> Result<(StudyDetail, Study)> {
    let typed = typed(&within.query)?;
    let catalogue = catalogue(app).await;
    let study = catalogue.get(id).ok_or_else(unknown)?.clone();
    let every = variables(app, &study).await?;
    let mentions = |variable: &&Variable| {
        let own = words(&format!(
            "{} {}",
            variable.code.as_deref().unwrap_or_default(),
            variable.label.as_deref().unwrap_or_default()
        ));
        typed.iter().all(|word| own.iter().any(|known| known.starts_with(word)))
    };
    let found: Vec<&Variable> = every.iter().filter(mentions).collect();
    let detail = StudyDetail {
        version: "survey-discovery/1",
        registry_revision: REGISTRY,
        study: study.summary(catalogue.listed_at, every.len()),
        total: found.len(),
        variables: found.into_iter().skip(within.offset).take(*within.limit).cloned().collect(),
        offset: within.offset,
        limit: *within.limit,
    };
    Ok((detail, study))
}

/// Every variable of a study in file order. Publications have none, and a study whose list
/// cannot be read now answers with none too.
async fn variables(app: &App, study: &Study) -> Result<Vec<Variable>> {
    let lake = app.get::<Lake>();
    if study.record_type == Kind::Publication {
        return Ok(Vec::new());
    }
    let rows = if lake.local(VARIABLES)?.is_some() {
        let select = Select::from(VARIABLES).filter(eq("study_id", &study.study_id));
        lake.select(&select.asc("position").limit(50_000)).await?.rows
    } else {
        let Some(idno) = &study.idno else { return Ok(Vec::new()) };
        let mut address = Url::parse(&format!("https://{HOST}/index.php/api/catalog"))
            .map_err(Error::internal)?;
        if let Ok(mut path) = address.path_segments_mut() {
            path.push(idno).push("variables");
        }
        match json::<ListedVariables>(lake.net(), address.as_str()).await {
            Ok((found, _)) => found.variables.into_iter().map(Rec::new).collect(),
            Err(error) if error.retryable() => Vec::new(),
            Err(error) => return Err(error),
        }
    };
    let first = |row: &Rec, names: [&str; 2]| names.iter().find_map(|name| row.string(name));
    let variable = |(position, row): (usize, &Rec)| {
        let module = first(row, ["file_id", "fid"]);
        Variable {
            module_id: module.clone().unwrap_or_else(|| "sin-archivo".into()),
            module: row.string("file_name").or(module),
            definition_id: first(row, ["variable_id", "vid"])
                .or_else(|| row.string("id"))
                .unwrap_or_else(|| format!("ordinal-{position:08}")),
            code: first(row, ["name", "var_name"]),
            label: first(row, ["label", "labl"]),
            position,
        }
    };
    Ok(rows.iter().enumerate().map(variable).collect())
}

/// Published figures of a study.
#[derive(Debug, Serialize)]
pub struct Figures {
    version: &'static str,
    study_id: String,
    items: Vec<&'static serde_json::value::RawValue>,
    total: usize,
    offset: usize,
    limit: usize,
    status: &'static str,
    source_revisions: Value,
    limitations: [&'static str; 2],
}

pub async fn figures(app: &App, id: &str, within: &Within) -> Result<Figures> {
    let typed = typed(&within.query)?;
    let rows: Vec<&Published> = estimates::all().iter().filter(|row| row.study_id == id).collect();
    if rows.is_empty() && catalogue(app).await.get(id).is_none() {
        return Err(unknown());
    }
    let found: Vec<&Published> = rows.iter().filter(|row| row.matches(&typed)).copied().collect();
    let page = found.iter().skip(within.offset).take(*within.limit);
    Ok(Figures {
        version: "survey-indicators/1",
        study_id: id.into(),
        items: page.map(|row| data::borrowed(row.text)).collect(),
        total: found.len(),
        offset: within.offset,
        limit: *within.limit,
        status: match (found.is_empty(), rows.is_empty()) {
            (false, _) => "published_estimates",
            (true, false) => "no_matching_estimates",
            (true, true) => "not_materialized",
        },
        source_revisions: estimates::revisions(),
        limitations: [
            "Published estimation domains only; no municipality inference.",
            "No cross-survey person linkage or sample-based population estimates.",
        ],
    })
}

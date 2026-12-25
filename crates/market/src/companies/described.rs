//! One company, by its number, as every directory describes it.

use std::{
    cmp::Reverse,
    collections::{BTreeMap, BTreeSet},
};

use futures::future::join_all;
use traza_kit::{Error, Result, text::words};
use traza_net::{Evidence, Lake};
use traza_web::App;

use super::{
    directory::{Company, Directory},
    known::{remember, remembered},
    search::by_nit,
};

/// Every description of a company, side by side and never merged.
pub struct Described {
    /// The one that says what the company is called today goes first.
    pub companies: Vec<Company>,
    /// Directories that could not be read, with the reason. Their descriptions, if there are
    /// any, come from an earlier reading.
    pub failures: Vec<(Directory, Error)>,
    /// Rows under this number that could not be used, by reason.
    pub left_out: BTreeMap<&'static str, u64>,
    pub evidence: Vec<Evidence>,
}

/// Reads every description of the company with a number.
pub async fn describe(app: &App, nit: &str) -> Result<Described> {
    let answer = by_nit(app.get::<Lake>(), nit).await;
    let mut companies: Vec<Company> = answer.matches.into_iter().map(|item| item.company).collect();
    remember(app, &companies)?;
    let mut out = Described {
        companies: Vec::new(),
        failures: Vec::new(),
        left_out: BTreeMap::new(),
        evidence: Vec::new(),
    };
    for (directory, read) in answer.readings {
        match read {
            Ok(read) => {
                for (reason, count) in read.left_out {
                    *out.left_out.entry(reason).or_default() += count;
                }
                out.evidence.push(read.evidence);
            }
            Err(error) => out.failures.push((directory, error)),
        }
    }
    if !out.failures.is_empty() {
        let kept = remembered(app, nit)?;
        companies.extend(kept.into_iter().filter(|company| out.earlier(company)));
    }
    companies.sort_by_cached_key(precedence);
    out.companies = companies;
    Ok(out)
}

/// The descriptions of several companies, by number.
pub struct Many {
    /// The main description goes first. Companies that no directory describes are missing.
    pub companies: BTreeMap<String, Vec<Company>>,
    /// Directories that could not be read. What is kept from them takes their place.
    pub failures: Vec<(Directory, Error)>,
}

/// Numbers that one question carries, so that its address stays short.
const BATCH: usize = 50;
const BATCH_ROWS: u32 = 1_000;

/// Reads the descriptions of several companies in the directories that matter to the caller.
pub async fn describe_many(app: &App, nits: &[String], directories: &[Directory]) -> Result<Many> {
    let lake = app.get::<Lake>();
    let mut companies: Vec<Company> = Vec::new();
    let mut failures: Vec<(Directory, Error)> = Vec::new();
    for batch in nits.chunks(BATCH) {
        let reads = directories.iter().map(|directory| async move {
            (*directory, directory.read(lake, directory.numbered(batch), BATCH_ROWS).await)
        });
        for (directory, read) in join_all(reads).await {
            match read {
                Ok(read) => companies.extend(read.companies),
                Err(_) if failures.iter().any(|(known, _)| *known == directory) => {}
                Err(error) => failures.push((directory, error)),
            }
        }
    }
    remember(app, &companies)?;
    if !failures.is_empty() {
        let read: BTreeSet<String> =
            companies.iter().map(|company| company.candidate_id.clone()).collect();
        let failed = |company: &Company| failures.iter().any(|(one, _)| *one == company.directory);
        for nit in nits {
            let kept = remembered(app, nit)?.into_iter();
            companies
                .extend(kept.filter(|item| failed(item) && !read.contains(&item.candidate_id)));
        }
    }
    companies.sort_by_cached_key(precedence);
    let mut out: BTreeMap<String, Vec<Company>> = BTreeMap::new();
    for company in companies {
        out.entry(company.nit.clone()).or_default().push(company);
    }
    Ok(Many { companies: out, failures })
}

/// The registry and the suppliers of SECOP II are current, and the list of largest companies
/// names each one as it was called in a past year.
pub fn precedence(company: &Company) -> (Directory, bool, Reverse<Option<i32>>, String) {
    let year = company.profile.renewed.or(company.years.last().copied());
    let idle = company.active() == Some(false);
    (company.directory, idle, Reverse(year), company.name.clone())
}

/// The name of a company today, from its descriptions with the main one first. Between two ways
/// of writing the same name, the one that is not all in capitals is easier to read.
pub fn name_of<'a>(descriptions: impl IntoIterator<Item = &'a Company>) -> Option<&'a str> {
    let mut names = descriptions.into_iter().map(|company| company.name.as_str());
    let main = names.next()?;
    let readable = |name: &&str| name.chars().any(char::is_lowercase);
    let mut same = std::iter::once(main).chain(names.filter(|name| words(name) == words(main)));
    Some(same.find(readable).unwrap_or(main))
}

/// Where a company is, from its descriptions. The one that gives a town says more than the
/// registry, which only names a chamber of commerce.
pub fn place_of<'a>(descriptions: impl IntoIterator<Item = &'a Company>) -> Option<String> {
    let places = descriptions.into_iter().map(|company| (company.profile.city.is_none(), company));
    places.min_by_key(|(vague, _)| *vague).and_then(|(_, company)| company.place())
}

impl Described {
    pub fn name(&self) -> Option<&str> {
        name_of(&self.companies)
    }

    /// Whether it is several companies that contract as one.
    pub fn group(&self) -> bool {
        self.companies.iter().any(|company| company.profile.group)
    }

    /// Whether a description was read another day, because its directory did not answer now.
    pub fn earlier(&self, company: &Company) -> bool {
        self.failures.iter().any(|(directory, _)| *directory == company.directory)
    }
}

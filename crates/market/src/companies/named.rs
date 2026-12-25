//! The companies behind several names at once, for the lists that people paste or upload.

use std::collections::HashSet;

use futures::future::join_all;
use traza_kit::{Error, Result};
use traza_net::lake::{all, any};
use traza_web::App;

use super::{
    directory::{Company, Directory},
    known::{ask, remember},
    search::Asked,
};
use crate::names::{self, Likeness, Name};

/// Names that one question to a directory carries, so that its address stays short.
const BATCH: usize = 8;
const BATCH_ROWS: u32 = 1_000;
/// Companies to choose from when a name does not tell one apart.
const CHOICES: usize = 8;

/// Companies that a name may stand for.
#[derive(Debug, Clone, Default)]
pub struct Named {
    /// One for each tax number, best first.
    pub companies: Vec<Company>,
    /// Only the first one is called that.
    pub sure: bool,
}

/// What the directories know of several names.
pub struct NamedMany {
    /// In the order the names were given.
    pub found: Vec<Named>,
    /// Directories that could not be read.
    pub failures: Vec<(Directory, Error)>,
}

/// Looks for several names, many in each question.
pub async fn named_many(app: &App, wanted: &[String], places: &[Directory]) -> Result<NamedMany> {
    let mut out = NamedMany { found: Vec::with_capacity(wanted.len()), failures: Vec::new() };
    for batch in wanted.chunks(BATCH) {
        let reads = places.iter().map(|directory| async move {
            let one = |name: &String| {
                all(names::search_words(name).iter().map(|word| directory.named(word)))
            };
            let read = directory.read(app, any(batch.iter().map(one)), BATCH_ROWS).await;
            (*directory, read)
        });
        let (mut companies, mut cut) = (Vec::new(), false);
        for (directory, read) in join_all(reads).await {
            match read {
                Ok(read) => {
                    cut |= !read.evidence.complete;
                    companies.extend(read.companies);
                }
                Err(_) if out.failures.iter().any(|(known, _)| *known == directory) => {}
                Err(error) => out.failures.push((directory, error)),
            }
        }
        for name in batch {
            let mut found = Named::among(name, &companies);
            if cut && !found.sure {
                // Too many names contain those words, so this one is asked about alone.
                let answer = ask(app, &Asked::Name(name.clone())).await?;
                found = Named::among(name, answer.matches.iter().map(|item| &item.company));
            }
            remember(app, &found.companies)?;
            out.found.push(found);
        }
    }
    Ok(out)
}

impl Named {
    /// The companies that answer a name. A name written without its legal form stands for the
    /// only company called that way, whatever its form.
    fn among<'a>(name: &str, companies: impl IntoIterator<Item = &'a Company>) -> Self {
        let mut ranked: Vec<_> = companies
            .into_iter()
            .filter_map(|company| Some((names::rank(name, &company.name, false)?.order, company)))
            .collect();
        ranked.sort_by_cached_key(|(order, company)| {
            (*order, company.directory, company.nit.clone(), company.name.clone())
        });
        let asked = Name::new(name);
        let same = |company: &Company| match asked.compare(&Name::new(&company.name)) {
            Some(Likeness::Same) => true,
            Some(Likeness::OtherForm(form, _)) => form.is_none(),
            _ => false,
        };
        let (called, others): (Vec<_>, Vec<_>) =
            ranked.into_iter().map(|(_, company)| company).partition(|company| same(company));
        let mut seen = HashSet::new();
        let mut chosen: Vec<&Company> = called;
        chosen.retain(|company| seen.insert(company.nit.as_str()));
        let sure = chosen.len() == 1;
        chosen.extend(others.into_iter().filter(|company| seen.insert(company.nit.as_str())));
        chosen.truncate(CHOICES);
        Self { companies: chosen.into_iter().cloned().collect(), sure }
    }
}

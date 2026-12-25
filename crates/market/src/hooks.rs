//! What a case asks from this slice: companies as evidence, the current state of a contract, and
//! how to show what the directories and the lists said.

use futures::future::{FutureExt, TryFutureExt, try_join_all};
use traza_cases::{
    Found, Hook,
    renewal::{ContractIdentity, Revalidation},
    search::{CompanyHit, Likeness, Matches},
    work::{Evidence, EvidenceKind, Revision},
};
use traza_db::Tx;
use traza_kit::{Error, Identifier, Result};
use traza_source::capability;
use traza_web::{App, Caller, Html};

use crate::{
    buyers,
    companies::{self, Asked, Match, known},
    ui::{self, explained},
};

pub struct Hooks;

impl Hook for Hooks {
    /// Notes the companies of a case, so that this workspace finds them again by typing.
    fn written(&self, tx: &Tx, work: &Revision) -> Result<()> {
        for item in work.evidence.iter().filter(|item| item.kind == EvidenceKind::Directory) {
            known::chosen(tx, &item.source_identity)?;
        }
        Ok(())
    }

    fn show(&self, item: &Evidence) -> Option<Html> {
        ui::evidence::show(item)
    }

    fn companies<'a>(&'a self, app: &'a App, ids: &'a [Identifier]) -> Found<'a, Vec<Evidence>> {
        Some(chosen(app, ids).map_err(explained).boxed())
    }

    fn nit<'a>(&'a self, app: &'a App, company: &'a Identifier) -> Found<'a, String> {
        Some(known::nit_of(app, company).map_err(explained).boxed())
    }

    fn contract<'a>(
        &'a self,
        app: &'a App,
        identity: &'a ContractIdentity,
    ) -> Found<'a, Revalidation> {
        Some(buyers::revalidate(app, identity).map_err(explained).boxed())
    }

    fn search_companies<'a>(
        &'a self,
        caller: &'a Caller,
        query: &'a str,
        limit: usize,
    ) -> Found<'a, Matches<CompanyHit>> {
        Some(looked_up(&caller.app, query, limit).map_err(explained).boxed())
    }
}

/// Companies of the directories that answer to some words or to a NIT.
async fn looked_up(app: &App, query: &str, limit: usize) -> Result<Matches<CompanyHit>> {
    // Two letters or a year name no company, and that is not a failure.
    let Ok(asked) = Asked::parse(query) else { return Ok(Vec::new().into()) };
    let answer = known::look(app, &asked).await?;
    let hits = answer.matches.iter().chain(&answer.suggestions).take(limit).map(described);
    Ok(Matches {
        items: hits.collect::<Result<_>>()?,
        truncated: answer.cut || answer.matches.len() > limit,
        partial: answer.failures().next().is_some(),
    })
}

fn described(found: &Match) -> Result<CompanyHit> {
    let company = &found.company;
    let likeness = match found.rank.kind {
        "exact_nit" => Likeness::Number,
        "exact_name" => Likeness::Name,
        "one_edit_suggestion" => Likeness::Typo,
        _ => Likeness::Start,
    };
    let id = Identifier::new(company.candidate_id.as_str()).map_err(Error::internal)?;
    Ok(CompanyHit::new(id, &company.name, &company.nit, [company.directory.as_str()], likeness))
}

async fn chosen(app: &App, ids: &[Identifier]) -> Result<Vec<Evidence>> {
    capability::require(app, capability::DIRECTORY)?;
    let found = try_join_all(ids.iter().map(|id| known::find(app, id))).await?;
    capability::require(app, capability::DIRECTORY)?;
    found.iter().map(companies::published::evidence).collect()
}

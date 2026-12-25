//! What a case asks from this slice: companies as evidence, the current state of a contract, and
//! how to show what the directories and the lists said.

use futures::future::{FutureExt, TryFutureExt, try_join_all};
use traza_cases::{
    Found, Hook,
    renewal::{ContractIdentity, Revalidation},
    work::{Evidence, EvidenceKind, Revision},
};
use traza_db::Tx;
use traza_kit::{Identifier, Result};
use traza_source::capability;
use traza_web::{App, Html};

use crate::{
    buyers,
    companies::{self, known},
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
}

async fn chosen(app: &App, ids: &[Identifier]) -> Result<Vec<Evidence>> {
    capability::require(app, capability::DIRECTORY)?;
    let found = try_join_all(ids.iter().map(|id| known::find(app, id))).await?;
    capability::require(app, capability::DIRECTORY)?;
    found.iter().map(companies::published::evidence).collect()
}

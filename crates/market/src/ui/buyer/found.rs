//! Everything the page of a buying unit reads, each source on its own.

use traza_kit::Result;
use traza_net::Evidence;
use traza_web::Shared;

use crate::{
    buyers::{
        announced::{self, Announced},
        offers::{Offers, offers},
        search::{Contracts, Search, history},
    },
    life::{After, after},
    payments::{Invoices, Span, of_buyer},
    ui::parts::{EXTRA, MAIN, within},
};

pub struct Found {
    pub contracts: Result<Contracts>,
    pub after: Result<After>,
    pub payments: Result<Invoices>,
    pub offers: Result<Offers>,
    /// What it has announced, only when somebody said what they sell.
    pub processes: Option<Result<Announced>>,
    pub plans: Option<Result<Announced>>,
}

impl Found {
    pub async fn read(app: &Shared, search: &Search, key: &str) -> Self {
        let (contracts, payments, offers, processes, plans) = tokio::join!(
            signed(app, search, key),
            paid(app, key),
            offered(app, key),
            open(app, search, key),
            planned(app, search, key),
        );
        let (contracts, after) = contracts;
        Self { contracts, after, payments, offers, processes, plans }
    }

    pub fn evidence(&self) -> impl Iterator<Item = &Evidence> {
        fn announced(found: &Option<Result<Announced>>) -> Option<&Evidence> {
            found.as_ref()?.as_ref().ok().map(|found| &found.evidence)
        }
        let contracts = self.contracts.iter().map(|found| &found.evidence);
        contracts
            .chain(self.payments.iter().map(|found| &found.evidence))
            .chain(self.offers.iter().map(|found| &found.evidence))
            .chain(self.after.iter().flat_map(After::evidence))
            .chain(announced(&self.processes))
            .chain(announced(&self.plans))
    }
}

/// Its contracts, and then what happened to them.
pub async fn signed(
    app: &Shared,
    search: &Search,
    key: &str,
) -> (Result<Contracts>, Result<After>) {
    let (a, s, k) = (app.clone(), search.clone(), key.to_owned());
    let contracts = within(MAIN, async move { history(&a, &s, &k).await }).await;
    let ids = contracts.iter().flat_map(|found| found.contracts.iter());
    let ids: Vec<String> = ids.map(|contract| contract.id.clone()).collect();
    if ids.is_empty() {
        return (contracts, Ok(After::default()));
    }
    let app = app.clone();
    (contracts, within(EXTRA, async move { after(&app, ids).await }).await)
}

async fn paid(app: &Shared, key: &str) -> Result<Invoices> {
    let (app, key) = (app.clone(), key.to_owned());
    within(EXTRA, async move { of_buyer(&app, &key, Some(Span::Last)).await }).await
}

async fn offered(app: &Shared, key: &str) -> Result<Offers> {
    let (app, key) = (app.clone(), key.to_owned());
    within(EXTRA, async move { offers(&app, &key).await }).await
}

async fn open(app: &Shared, search: &Search, key: &str) -> Option<Result<Announced>> {
    if search.is_empty() {
        return None;
    }
    let (app, search, key) = (app.clone(), search.clone(), key.to_owned());
    let read = async move { Ok(announced::processes(&app, &search).await?.only(&key)) };
    Some(within(EXTRA, read).await)
}

async fn planned(app: &Shared, search: &Search, key: &str) -> Option<Result<Announced>> {
    if search.is_empty() {
        return None;
    }
    let (app, search, key) = (app.clone(), search.clone(), key.to_owned());
    let read = async move { Ok(announced::plans(&app, &search).await?.only(&key)) };
    Some(within(EXTRA, read).await)
}

//! `cargo run -p traza-territory --example dev` and open <http://localhost:3912/markets>.

use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Result, unchecked};
use traza_territory::{Hooks, SAMPLES, install, routes};
use traza_web::{
    Caller, Out, Page, Query, Routes,
    ui::{self, Item, Section},
};

#[tokio::main]
async fn main() -> Result<()> {
    let routes = searchable(traza_cases::routes().merge(routes()));
    // Contracts belong to the slice of buyers and suppliers, which has its own sample of them.
    let samples = [SAMPLES, &[include_str!("contracts.json")]].concat();
    traza_access::dev::serve(3912, &samples, routes, |app| {
        install(app.with(Cases::new().hook(Hooks)))
    })
    .await
}

/// Adds a page for the search box, to find places with it, unless the slice of cases already
/// brings its own.
fn searchable(routes: Routes) -> Routes {
    let (_, served) = traza_cases::routes().into_parts();
    let own = served.iter().any(|operation| operation.id == "workspace.search");
    if own { routes } else { routes.page("/search", results) }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    #[serde(default)]
    q: String,
}
unchecked!(Asked);

async fn results(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    let hits = caller.app.find_all(&caller, &asked.q, 8)?;
    let found = hits.into_iter().map(|hit| Item::new(hit.href, hit.title).meta(hit.detail));
    Ok(Page::new("Resultados", Section::Cases).body(ui::items(found)))
}

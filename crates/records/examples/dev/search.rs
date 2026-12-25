//! Stands in for the page of the search box, which the slice of cases owns, so that finding a
//! document by its name can be tried here.

use serde::Deserialize;
use traza_kit::unchecked;
use traza_web::{
    Caller, Out, Page, Query, Routes,
    ui::{self, Item, Section},
};

/// Adds the page unless the slice of cases already brings its own.
pub fn beside(routes: Routes) -> Routes {
    if super::known("workspace.search") { routes } else { routes.page("/search", results) }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ask {
    #[serde(default)]
    q: String,
}
unchecked!(Ask);

async fn results(caller: Caller, Query(ask): Query<Ask>) -> Out<Page> {
    let hits = caller.app.find_all(&caller, &ask.q, 8)?;
    let rows = hits.into_iter().map(|hit| Item::new(hit.href, hit.title).meta(hit.detail));
    Ok(Page::new("Resultados", Section::Cases).body(ui::items(rows)))
}

//! What the Atlas adds to the search that other programs ask. The Atlas knows nothing of cases,
//! so the program joins them.

use futures::FutureExt as _;
use traza_atlas::{
    asset::Asset,
    atlas::atlas,
    browse::{self, Filters},
};
use traza_cases::{
    Found, Hook,
    search::{Matches, SourceHit},
};
use traza_kit::{Result, Str};
use traza_web::Caller;

pub struct Sources;

impl Hook for Sources {
    fn search_sources<'a>(
        &'a self,
        _: &'a Caller,
        query: &'a str,
        limit: usize,
    ) -> Found<'a, Matches<SourceHit>> {
        Some(async move { matches(query, limit) }.boxed())
    }
}

fn matches(query: &str, limit: usize) -> Result<Matches<SourceHit>> {
    let words = Some(Str::clip(query));
    let found = browse::find(&Filters { q: words, ..Filters::default() })?;
    // Sources that say only some of the words answer something else.
    if found.partial {
        return Ok(Vec::new().into());
    }
    let atlas = atlas()?;
    let items = found.entries.iter().take(limit).map(|entry| {
        let asset = Asset::of(atlas, entry);
        SourceHit {
            asset_id: Str::clip(&asset.id),
            title: Str::clip(&entry.title),
            resource_kind: Str::clip(asset.kind),
            source_system_id: Str::clip(asset.system),
            publisher_name: (!entry.publisher.is_empty()).then(|| Str::clip(&entry.publisher)),
            status: Str::clip("active"),
            access_class: Str::clip(asset.access),
        }
    });
    Ok(Matches { items: items.collect(), truncated: found.total > limit, partial: false })
}

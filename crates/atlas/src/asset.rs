//! How the published contract names each source: a system, a number in that system and an
//! identifier made of both, the same the first version of Traza gave.

use std::{collections::HashMap, sync::LazyLock};

use traza_kit::sha256;

use crate::{
    atlas::{At, Atlas, Entry, atlas},
    layer::{Form, From},
    portal::Access,
};

pub const TABLES: &str = "source-socrata-materialized";
pub const RECORDS: &str = "icde-geonetwork";
pub const SERVICES: &str = "icde-geoservices";
pub const PORTALS: &str = "priority-public-source-seeds";
pub const SYSTEMS: [&str; 4] = [RECORDS, SERVICES, PORTALS, TABLES];

/// A source as the contract describes it.
pub struct Asset {
    pub id: String,
    pub system: &'static str,
    /// Its number in its own system.
    pub number: String,
    pub url: String,
    pub kind: &'static str,
    pub access: &'static str,
}

impl Asset {
    pub fn of(atlas: &Atlas, entry: &Entry) -> Self {
        let (system, number, url, kind, access) = match entry.at {
            At::Table(at) => {
                let id = &atlas.tables[at].id;
                let url = format!("https://www.datos.gov.co/d/{id}");
                (TABLES, id.clone(), url, "dataset", "PUBLIC_METADATA")
            }
            At::Layer(at) => {
                let layer = &atlas.layers[at];
                match layer.from {
                    From::Record => {
                        let page = "https://metadatos.icde.gov.co/geonetwork/srv/api/records";
                        let url = format!("{page}/{}", layer.id);
                        (RECORDS, layer.id.clone(), url, kind(layer.kind), "PUBLIC_METADATA")
                    }
                    From::Service => {
                        let number = format!("icde-geoservice:{}", layer.id);
                        let url = layer.links.first().map(|link| link.1.clone());
                        let url = url.unwrap_or_default();
                        (SERVICES, number, url, kind(layer.kind), "PUBLIC_SERVICE")
                    }
                }
            }
            At::Portal(at) => {
                let portal = &atlas.portals[at];
                let number = format!("priority-seed:{}", portal.number);
                let access = match portal.access {
                    Access::Api | Access::Map => "PUBLIC_SERVICE",
                    Access::Closed => "RESTRICTED",
                    _ => "PUBLIC_METADATA",
                };
                (PORTALS, number, portal.page.to_owned(), "public_source_seed", access)
            }
        };
        let id = format!("ast_{}", &sha256(format!("{system}\0{number}"))[..32]);
        Self { id, system, number, url, kind, access }
    }

    /// `www.datos.gov.co:jbjy-vk9h`, `icde-geonetwork:…`.
    pub fn source(&self) -> String {
        let system = if self.system == TABLES { "www.datos.gov.co" } else { self.system };
        format!("{system}:{}", self.number)
    }
}

fn kind(form: Form) -> &'static str {
    match form {
        Form::Dataset => "geonetwork_dataset",
        Form::Feature => "geonetwork_feature",
        Form::Service => "geonetwork_service",
        Form::Model => "geonetwork_model",
        Form::Map => "geonetwork_Maps and graphics",
        Form::Wms => "geoservice_wms",
        Form::Wfs => "geoservice_wfs",
        Form::Wmts => "geoservice_wmts",
    }
}

/// Every source with its published name, in the order of its identifier.
pub static ASSETS: LazyLock<Vec<(Asset, &'static Entry)>> = LazyLock::new(|| {
    let Ok(atlas) = atlas() else { return Vec::new() };
    let mut assets: Vec<_> =
        atlas.entries.iter().map(|entry| (Asset::of(atlas, entry), entry)).collect();
    assets.sort_by(|a, b| a.0.id.cmp(&b.0.id));
    assets
});

/// The same sources by the name the ontology gives them.
pub static SOURCES: LazyLock<Vec<(String, usize)>> = LazyLock::new(|| {
    let mut names: Vec<_> =
        ASSETS.iter().enumerate().map(|(at, (asset, _))| (asset.source(), at)).collect();
    names.sort();
    names
});

/// The source with this identifier.
pub fn find(id: &str) -> Option<&'static (Asset, &'static Entry)> {
    let at = ASSETS.binary_search_by(|(asset, _)| asset.id.as_str().cmp(id)).ok()?;
    Some(&ASSETS[at])
}

/// How many sources of each kind there are.
pub fn kinds() -> HashMap<&'static str, usize> {
    let mut kinds = HashMap::new();
    for (asset, _) in ASSETS.iter() {
        *kinds.entry(asset.kind).or_default() += 1;
    }
    kinds
}

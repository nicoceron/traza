//! The layers as a service: who may be read now, and how much work happens at once.
//!
//! Operators can pause a layer at any moment. Its state is checked before a reading and again
//! after it, so an answer that was already on its way is refused too.

use std::{collections::BTreeMap, sync::Arc, time::Duration};

use tokio::sync::{Semaphore, SemaphorePermit};
use traza_kit::{Error, Result, canonical};
use traza_net::Lake;
use traza_source::capability;
use traza_web::App;

use crate::{
    drawing,
    grid::Bounds,
    hexagons::{self, Hexagons},
    layers::{self, Layer, Reading},
    names::Named,
    recent::Recent,
    selection::{self, Circle, Filters, Hazard, Selection},
    store::{Edition, Shelf, Shelved},
    tile::Tile,
};

/// Readings that may run at the same time.
const AT_ONCE: usize = 4;
/// How long a reading waits for its turn.
const PATIENCE: Duration = Duration::from_secs(20);

/// Everything the pages and the API ask about layers.
pub struct Geo {
    shelf: Shelf,
    tiles: Recent<Option<Arc<Tile>>>,
    selections: Recent<Arc<Selection>>,
    hexagons: Recent<Arc<Hexagons>>,
    pub(crate) names: Recent<Arc<Vec<Named>>>,
    turns: Semaphore,
}

/// Whether a layer can be read, and if not, why.
pub enum Standing {
    Ready(Arc<Edition>),
    /// This installation never loaded it.
    Absent,
    Down {
        code: String,
        message: String,
        /// Whether operators paused it, so its data must not appear anywhere.
        paused: bool,
    },
}

/// What to read. Without a revision it reads the edition in use.
#[derive(Debug, Clone, Default)]
pub struct Wanted {
    pub circle: Option<Circle>,
    pub filters: Filters,
    pub revision: Option<String>,
    /// Exact hazard editions to compare a census reading with. `None` takes the ones in use.
    pub related: Option<BTreeMap<String, String>>,
}

impl Default for Geo {
    fn default() -> Self {
        Self {
            shelf: Shelf::default(),
            tiles: Recent::new(96_000_000),
            selections: Recent::new(400),
            hexagons: Recent::new(120),
            names: Recent::new(8),
            turns: Semaphore::new(AT_ONCE),
        }
    }
}

/// The layer with this identity, for addresses that come from outside.
pub fn known(id: &str) -> Result<&'static Layer> {
    layers::find(id).ok_or_else(|| Error::invalid("GEO_LAYER_UNKNOWN", "Esa capa no existe."))
}

/// Refuses a layer that operators paused.
pub fn in_service(app: &App, layer: &Layer) -> Result<()> {
    capability::require(app, &capability::geo(&layer.id))
}

fn unpublished() -> Error {
    Error::missing(
        "GEO_LAYER_UNPUBLISHED",
        "Esta capa todavía no está cargada en esta instalación.",
    )
}

fn retired() -> Error {
    Error::missing(
        "GEO_REVISION_RETIRED",
        "Esa edición se preparó con una definición anterior de la capa y ya no se usa.",
    )
}

impl Geo {
    pub fn shelved(&self, app: &App) -> Result<Arc<Shelved>> {
        self.shelf.read(app.get::<Lake>())
    }

    /// Whether the layer answers now. The first time, it also proves its content.
    pub fn standing(&self, app: &App, layer: &'static Layer) -> Result<Standing> {
        if let Err(paused) = in_service(app, layer) {
            return Ok(Standing::Down {
                code: paused.code().into(),
                message: paused.message().into(),
                paused: true,
            });
        }
        let shelved = self.shelved(app)?;
        let down = |error: &Error| Standing::Down {
            code: error.code().into(),
            message: error.message().into(),
            paused: false,
        };
        let Some(edition) = shelved.edition(layer, None) else {
            let damaged = shelved.unreadable.iter().any(|lost| lost.id == layer.id);
            return Ok(if damaged { down(&crate::manifest::damaged()) } else { Standing::Absent });
        };
        if !edition.manifest.is_current(layer) {
            return Ok(down(&retired()));
        }
        Ok(match blocking(|| edition.features().map(drop)) {
            Ok(()) => Standing::Ready(edition.clone()),
            Err(error) => down(&error),
        })
    }

    /// The edition in use, or the one with this revision, if it can be read now.
    pub fn edition(
        &self,
        app: &App,
        layer: &'static Layer,
        revision: Option<&str>,
    ) -> Result<Arc<Edition>> {
        in_service(app, layer)?;
        let shelved = self.shelved(app)?;
        let Some(edition) = shelved.edition(layer, revision) else {
            return Err(if shelved.unreadable.iter().any(|lost| lost.id == layer.id) {
                crate::manifest::damaged()
            } else if revision.is_some() {
                Error::missing(
                    "GEO_REVISION_UNAVAILABLE",
                    "Esa edición de la capa ya no está guardada.",
                )
            } else {
                unpublished()
            });
        };
        if !edition.manifest.is_current(layer) {
            return Err(retired());
        }
        Ok(edition.clone())
    }

    async fn turn(&self) -> Result<SemaphorePermit<'_>> {
        match tokio::time::timeout(PATIENCE, self.turns.acquire()).await {
            Ok(Ok(turn)) => Ok(turn),
            _ => Err(Error::unavailable(
                "GEO_QUERY_BUSY",
                "Hay muchas lecturas del mapa en curso. Intenta de nuevo en unos segundos.",
            )),
        }
    }

    /// Reads what a circle, or the whole layer, contains.
    pub async fn select(
        &self,
        app: &App,
        layer: &'static Layer,
        wanted: &Wanted,
    ) -> Result<Arc<Selection>> {
        let edition = self.edition(app, layer, wanted.revision.as_deref())?;
        let hazards = self.hazards(app, layer, wanted.related.as_ref())?;
        let beside: Vec<String> = hazards
            .iter()
            .map(|hazard| match hazard {
                Hazard::Ready(edition) => edition.revision().to_owned(),
                Hazard::Unavailable(layer, why) => format!("{}:{why}", layer.id),
            })
            .collect();
        let key =
            canonical(&(&layer.id, edition.revision(), wanted.circle, &wanted.filters, beside));
        let known = self.selections.get(&key);
        let found = match known {
            Some(found) => found,
            None => {
                let _turn = self.turn().await?;
                let found = blocking(|| {
                    selection::read(&edition, wanted.circle, &wanted.filters, &hazards)
                })?;
                let found = Arc::new(found);
                self.selections.put(key, found.clone(), 1);
                found
            }
        };
        in_service(app, layer)?;
        for hazard in &hazards {
            if hazard.edition().is_some() {
                in_service(app, hazard.layer())?;
            }
        }
        Ok(found)
    }

    /// The hazards a census reading is compared with.
    fn hazards(
        &self,
        app: &App,
        layer: &'static Layer,
        related: Option<&BTreeMap<String, String>>,
    ) -> Result<Vec<Hazard>> {
        let census = layer.reading == Reading::CensusBlocks;
        if let Some(related) = related {
            let mut hazards = Vec::new();
            for (id, revision) in related {
                let hazard = layers::hazards(layer.city).find(|hazard| census && hazard.id == *id);
                let hazard = hazard.ok_or_else(|| {
                    Error::invalid(
                        "GEO_BRIEF_RELATED_INVALID",
                        "Una de las capas relacionadas no corresponde a esta lectura.",
                    )
                })?;
                hazards.push(Hazard::Ready(self.edition(app, hazard, Some(revision))?));
            }
            // Always in the order of the catalogue, whatever the order they were asked in.
            hazards.sort_by_key(|hazard| {
                layers::LAYERS.iter().position(|layer| layer.id == hazard.layer().id)
            });
            return Ok(hazards);
        }
        if !census {
            return Ok(Vec::new());
        }
        layers::hazards(layer.city)
            .filter_map(|hazard| match self.standing(app, hazard) {
                Ok(Standing::Ready(edition)) => Some(Ok(Hazard::Ready(edition))),
                Ok(Standing::Down { message, .. }) => {
                    Some(Ok(Hazard::Unavailable(hazard, message)))
                }
                Ok(Standing::Absent) => None,
                Err(error) => Some(Err(error)),
            })
            .collect()
    }

    /// Counts an area by hexagon.
    pub async fn hexagons(
        &self,
        app: &App,
        layer: &'static Layer,
        resolution: u8,
        area: Bounds,
        wanted: &Wanted,
    ) -> Result<Arc<Hexagons>> {
        let edition = self.edition(app, layer, wanted.revision.as_deref())?;
        let key = canonical(&(
            &layer.id,
            edition.revision(),
            resolution,
            area.to_array(),
            wanted.circle,
            &wanted.filters,
        ));
        let known = self.hexagons.get(&key);
        let found = match known {
            Some(found) => found,
            None => {
                let _turn = self.turn().await?;
                let found = Arc::new(blocking(|| {
                    hexagons::count(&edition, resolution, area, wanted.circle, &wanted.filters)
                })?);
                self.hexagons.put(key, found.clone(), 1);
                found
            }
        };
        in_service(app, layer)?;
        Ok(found)
    }

    /// One square of the map. `None` when the layer has nothing there.
    pub async fn tile(
        &self,
        app: &App,
        layer: &'static Layer,
        revision: &str,
        [z, x, y]: [u32; 3],
    ) -> Result<Option<Arc<Tile>>> {
        let edition = self.edition(app, layer, Some(revision))?;
        let zoom = u8::try_from(z).unwrap_or(u8::MAX);
        if !layer.zooms.contains(&zoom) || x >= 1 << z || y >= 1 << z {
            return Ok(None);
        }
        let key = format!("{}/{revision}/{z}/{x}/{y}", layer.id);
        let known = self.tiles.get(&key);
        let tile = match known {
            Some(tile) => tile,
            None => {
                let _turn = self.turn().await?;
                let tile =
                    blocking(|| drawing::draw(edition.features()?, zoom, x, y))?.map(Arc::new);
                let weight = tile.as_ref().map_or(0, |tile| tile.packed.len());
                self.tiles.put(key, tile.clone(), weight + 200);
                tile
            }
        };
        in_service(app, layer)?;
        Ok(tile)
    }

    /// Reads every edition in use again and compares it with its digest.
    pub fn prove(&self, app: &App) -> Result<()> {
        for edition in &self.shelved(app)?.editions {
            if edition.current {
                blocking(|| edition.prove());
            }
        }
        Ok(())
    }
}

/// Long reads block. Tell the async runtime so that other requests keep moving.
pub(crate) fn blocking<T>(work: impl FnOnce() -> T) -> T {
    match tokio::runtime::Handle::try_current() {
        Ok(handle) if handle.runtime_flavor() == tokio::runtime::RuntimeFlavor::MultiThread => {
            tokio::task::block_in_place(work)
        }
        _ => work(),
    }
}

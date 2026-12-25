//! Reads everything one view shows.

use std::sync::Arc;

use traza_kit::{Error, Result};
use traza_web::Caller;

use super::{
    pick::{Offer, Offers, called},
    sentences,
    view::{View, coordinates},
    words,
};
use crate::{
    layers::{Layer, Reading},
    names::{self, Named},
    selection::{Circle, Selection},
    service::{Geo, Standing, Wanted},
    store::Edition,
};

/// Places listed for a search.
pub const MATCHES: usize = 8;

/// One view and what was read for it. Every reading comes from the same edition.
pub struct Scene {
    pub view: View,
    pub edition: Arc<Edition>,
    pub found: Arc<Selection>,
    /// Zone of the city where the circle is.
    pub zone: Option<String>,
    /// First place of a comparison: what it holds and its zone.
    pub first: Option<(Arc<Selection>, Option<String>)>,
    /// Facilities of the circle with their distance to its centre.
    pub near: Vec<(Named, f64)>,
    pub around: Vec<Around>,
    pub matches: Vec<Match>,
}

/// What another layer of the city says about the same circle, and about the first one.
pub struct Around {
    pub layer: &'static Layer,
    pub here: String,
    pub first: Option<String>,
}

/// A place that answers a search.
pub struct Match {
    pub name: String,
    pub detail: String,
    pub place: [f64; 2],
}

impl Scene {
    pub async fn read(caller: &Caller, offers: &Offers, view: View) -> Result<Self> {
        let geo = caller.get::<Geo>();
        let (layer, city) = (view.layer, view.layer.city);
        let edition = geo.edition(caller, layer, None)?;
        let exact = Wanted { revision: Some(edition.revision().into()), ..view.wanted() };
        let found = geo.select(caller, layer, &exact).await?;
        let first = match view.first() {
            Some(circle) => {
                let wanted = Wanted { circle: Some(circle), ..exact };
                let found = geo.select(caller, layer, &wanted).await?;
                Some((found, names::zone(caller, city, circle.center())?))
            }
            None => None,
        };
        let (mut zone, mut near, mut around) = (None, Vec::new(), Vec::new());
        if let Some(circle) = view.circle() {
            zone = names::zone(caller, city, circle.center())?;
            if layer.reading == Reading::Sites {
                near = names::near(caller, layer, circle)?;
            }
            let others = offers.of(city).filter(|other| other.layer.id != layer.id);
            around = beside(caller, others, circle, view.first()).await;
        }
        let matches = search(caller, &view)?;
        Ok(Self { view, edition, found, zone, first, near, around, matches })
    }

    /// Whether these are invented data.
    pub fn is_sample(&self) -> bool {
        self.edition.manifest.is_sample()
    }

    /// Whether nothing was found, in either place when there are two.
    pub fn is_empty(&self) -> bool {
        self.found.count == 0 && self.first.as_ref().is_none_or(|(first, _)| first.count == 0)
    }
}

/// Reads the same circle in other layers at once, each with how it usually opens. One that does
/// not answer says so, because a missing line would read as if there were nothing.
async fn beside(
    caller: &Caller,
    offers: impl Iterator<Item = &Offer>,
    circle: Circle,
    first: Option<Circle>,
) -> Vec<Around> {
    let tasks: Vec<_> = offers
        .map(|offer| {
            let (app, layer) = (caller.app.clone(), offer.layer);
            let silent = match &offer.standing {
                Standing::Down(why) => Some(called(why)[0]),
                _ => None,
            };
            let work = async move {
                if let Some(why) = silent {
                    return Ok((why.to_owned(), first.map(|_| why.to_owned())));
                }
                if circle.radius_m > f64::from(layer.max_radius_m) {
                    let most = words::distance(f64::from(layer.max_radius_m));
                    return Ok((format!("Se lee hasta {most} de radio"), None));
                }
                let filters = View::open(layer).filters;
                let read = async |circle: Circle| {
                    let wanted = Wanted {
                        circle: Some(circle),
                        filters: filters.clone(),
                        ..Wanted::default()
                    };
                    let found = app.get::<Geo>().select(&app, layer, &wanted).await?;
                    Ok::<_, Error>(sentences::gist(layer, &found))
                };
                let here = read(circle).await?;
                Ok::<_, Error>((
                    here,
                    match first {
                        Some(circle) => Some(read(circle).await?),
                        None => None,
                    },
                ))
            };
            (layer, tokio::spawn(work))
        })
        .collect();
    let mut around = Vec::new();
    for (layer, task) in tasks {
        let read = task.await.ok().and_then(Result::ok);
        let (here, first) = read.unwrap_or_else(|| ("No se pudo leer ahora".into(), None));
        around.push(Around { layer, here, first });
    }
    around
}

/// Places for what the person typed: a name, or the coordinates of a point.
fn search(caller: &Caller, view: &View) -> Result<Vec<Match>> {
    if let Some(place) = coordinates(&view.search) {
        let detail = "Coordenadas que escribiste".into();
        return Ok(vec![Match { name: words::coordinates(place), detail, place }]);
    }
    // One more than the ones shown, to know whether there are others.
    let found = names::find(caller, Some(view.layer.city), &view.search, MATCHES + 1)?;
    let found = found.into_iter();
    Ok(found
        .map(|named| Match { name: named.name, detail: named.kind, place: named.place })
        .collect())
}

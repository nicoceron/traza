//! Which city and which layer: what this installation has, and the controls to choose.

use traza_kit::{Result, time};
use traza_web::{App, Html, html, ui};

use super::view::{Asked, Tab, View};
use crate::{
    layers::{self, CITIES, City, LAYERS, Layer, Reading, Theme},
    manifest::Manifest,
    service::{Geo, Refusal, Standing},
};

/// A layer that was loaded here, and whether it can be read now.
pub struct Offer {
    pub layer: &'static Layer,
    pub standing: Standing,
}

/// Every layer that was ever loaded here, in the order of the page.
pub struct Offers(Vec<Offer>);

/// Why the page cannot show the layer that was asked for.
pub enum Nothing {
    /// Nothing was ever loaded.
    Empty,
    NoCity(&'static City),
    NoLayer,
    Absent(&'static Layer),
}

impl Nothing {
    pub fn city(&self) -> Option<&'static City> {
        match self {
            Self::NoCity(city) => Some(city),
            Self::Absent(layer) => Some(layer.city),
            Self::Empty | Self::NoLayer => None,
        }
    }
}

impl Offers {
    pub fn read(app: &App) -> Result<Self> {
        let geo = app.get::<Geo>();
        let mut offers = Vec::new();
        for layer in LAYERS.iter() {
            let standing = geo.standing(app, layer)?;
            if !matches!(standing, Standing::Absent) {
                offers.push(Offer { layer, standing });
            }
        }
        Ok(Self(offers))
    }

    pub fn of(&self, city: &City) -> impl Iterator<Item = &Offer> {
        self.0.iter().filter(move |offer| offer.layer.city.id == city.id)
    }

    /// The layers of a city that can be read now.
    pub fn ready(&self, city: &City) -> impl Iterator<Item = &'static Layer> {
        self.of(city).filter(|offer| offer.is_ready()).map(|offer| offer.layer)
    }

    pub fn standing(&self, layer: &Layer) -> Option<&Standing> {
        self.0.iter().find(|offer| offer.layer.id == layer.id).map(|offer| &offer.standing)
    }

    pub fn cities(&self) -> impl Iterator<Item = &'static City> {
        CITIES.iter().filter(|city| self.of(city).next().is_some())
    }

    /// The layer the address asks for. One that is paused is never changed for another in
    /// silence: it is returned as it is, and the page says why it has no data.
    pub fn choose(&self, asked: &Asked) -> std::result::Result<&Offer, Nothing> {
        if let Some(id) = asked.one("layer") {
            let layer = layers::find(id).ok_or(Nothing::NoLayer)?;
            let offer = self.0.iter().find(|offer| offer.layer.id == layer.id);
            return offer.ok_or(Nothing::Absent(layer));
        }
        let city = match asked.one("city") {
            Some(id) => CITIES.iter().find(|city| city.id == id).ok_or(Nothing::NoLayer)?,
            None => self.cities().next().ok_or(Nothing::Empty)?,
        };
        // People first. It is the layer that says the most about any corner.
        let rank =
            |offer: &&Offer| (!offer.is_ready(), offer.layer.reading != Reading::CensusBlocks);
        self.of(city).min_by_key(rank).ok_or(Nothing::NoCity(city))
    }
}

impl Offer {
    pub fn is_ready(&self) -> bool {
        matches!(self.standing, Standing::Ready(_))
    }
}

/// The date the content of an edition speaks about, in a few words.
pub fn period(manifest: &Manifest) -> String {
    manifest.source.content_date.map_or_else(
        || format!("leída el {}", time::date(manifest.acquisition.retrieved_to.local_date())),
        |day| format!("datos de {}", day.format("%Y")),
    )
}

/// Address of a layer, or of a tab, around the place of a view.
pub fn addresses(view: &View, offers: &Offers) -> Vec<(String, String)> {
    let layers = offers.of(view.layer.city).map(|offer| offer.layer);
    let layers = layers.map(|layer| (layer.id.clone(), view.on(layer).address()));
    let tabs = [Tab::Map, Tab::Table];
    let tabs = tabs.map(|tab| (tab.to_string(), view.shown_as(tab).address()));
    layers.chain(tabs).collect()
}

/// The three ways to look at a city. The script keeps the links around the place of the circle.
pub fn tabs(city: &City, view: Option<&View>, current: Tab) -> Html {
    let href = |tab: Tab| match view {
        Some(view) if tab != Tab::Layers => view.shown_as(tab).address(),
        _ if tab == Tab::Map => format!("/geo?city={}", city.id),
        _ => format!("/geo?tab={tab}&city={}", city.id),
    };
    html! {
        nav.tabs aria-label="Formas de leer la ciudad" {
            @for tab in Tab::ALL {
                a href=(href(*tab)) data-place=(tab)
                    aria-current=[(*tab == current).then_some("page")] { (tab.label()) }
            }
        }
    }
}

/// Chooses the city and the layer. The links keep the place, so a person can go around the same
/// corner layer by layer.
pub fn controls(offers: &Offers, city: &City, view: Option<&View>, tab: Tab) -> Html {
    html! {
        @if offers.cities().next().is_some() { (cities(offers, city, tab)) }
        @if offers.of(city).next().is_some() { (menu(offers, city, view, tab)) }
    }
}

fn cities(offers: &Offers, city: &City, tab: Tab) -> Html {
    let suffix = if tab == Tab::Map { String::new() } else { format!("&tab={tab}") };
    html! {
        ul.chips aria-label="Ciudad" {
            @for other in offers.cities() {
                li {
                    a.chip href={ "/geo?city=" (other.id) (suffix) }
                        aria-current=[(other.id == city.id).then_some("true")] { (other.name) }
                }
            }
        }
    }
}

fn menu(offers: &Offers, city: &City, view: Option<&View>, tab: Tab) -> Html {
    let href = |layer: &'static Layer| {
        let view = view.map_or_else(|| View::open(layer).shown_as(tab), |view| view.on(layer));
        view.address()
    };
    let current = view.map(|view| view.layer);
    html! {
        details.menu.geo-layers {
            summary.btn {
                span.sr { "Capa del mapa " }
                span { (current.map_or("Elige una capa", |layer| layer.name.as_str())) }
            }
            div {
                @for theme in Theme::ALL {
                    @let group: Vec<&Offer> =
                        offers.of(city).filter(|offer| offer.layer.theme == *theme).collect();
                    @if !group.is_empty() {
                        p { (theme.label()) }
                        @for offer in group { (option(offer, current, &href(offer.layer))) }
                    }
                }
            }
        }
    }
}

fn option(offer: &Offer, current: Option<&Layer>, href: &str) -> Html {
    let here = current.is_some_and(|layer| layer.id == offer.layer.id);
    html! {
        a href=(href) data-place=(offer.layer.id) aria-current=[here.then_some("true")] {
            span { (offer.layer.name) }
            small {
                @match &offer.standing {
                    Standing::Ready(edition) => (period(&edition.manifest)),
                    Standing::Down(why) => (called(why)[0].to_lowercase()),
                    Standing::Absent => "sin cargar",
                }
            }
        }
    }
}

/// What to say when there is no layer to show, and where to go from there.
pub fn nothing(why: &Nothing) -> Html {
    let catalogue = ui::btn("/geo?tab=review", "Ver las capas");
    match why {
        Nothing::Empty => ui::empty(
            "Todavía no hay capas cargadas",
            "El mapa se dibuja con las capas que tenga esta instalación, y no tiene ninguna. \
             En la lista ves cuáles existen, de dónde salen y qué dicen.",
            html! { (catalogue) (ui::link_btn("/sources", "Abrir el atlas de fuentes")) },
        ),
        Nothing::NoCity(city) => ui::empty(
            &format!("Todavía no hay capas de {}", city.name),
            "Ninguna de las capas de esta ciudad está cargada en esta instalación.",
            html! { (ui::btn("/geo", "Ver otra ciudad")) (catalogue) },
        ),
        Nothing::Absent(layer) => ui::empty(
            &format!("«{}» no está cargada", layer.name),
            format!("Esta capa de {} existe, pero esta instalación no la tiene.", layer.city.name),
            html! { (ui::btn(&format!("/geo?city={}", layer.city.id), "Ver otra capa")) (catalogue) },
        ),
        Nothing::NoLayer => ui::empty(
            "Esa capa no existe",
            "La dirección nombra una capa o una ciudad que el mapa no conoce.",
            html! { (ui::btn("/geo", "Abrir el mapa")) (catalogue) },
        ),
    }
}

/// What people read about a layer that does not answer, in a list and as a title.
pub fn called(why: &Refusal) -> [&'static str; 2] {
    match why.code.as_str() {
        "CAPABILITY_QUARANTINED" => ["En pausa", "Esta capa está en pausa"],
        "CAPABILITY_WITHDRAWN" => ["Retirada", "Esta capa fue retirada"],
        "CAPABILITY_MEANING_BLOCKED" => ["En revisión", "Esta capa está en revisión"],
        _ => ["No se puede leer", "Esta capa no se puede leer ahora"],
    }
}

/// Why a loaded layer shows nothing now.
pub fn down(why: &Refusal, about: Option<&Layer>) -> Html {
    ui::note(
        ui::Tone::Warn,
        called(why)[1],
        html! {
            p { (why.message) }
            @if why.closed { p { "Por eso no se muestra ningún dato suyo." } }
            @if let Some(layer) = about {
                p { a href={ "/geo?tab=review&layer=" (layer.id) } { "Ver de dónde sale esta capa" } }
            }
        },
    )
}

/// The name a place gets in titles: its zone if the city has zones, or the city.
pub fn whereabouts(city: &City, zone: Option<&str>) -> String {
    zone.map_or_else(|| city.name.to_owned(), |zone| format!("{zone}, {}", city.name))
}

//! Choosing places: a search line, its results and the places opened lately. Nobody gets a
//! default, and two places with the same name are told apart by their department.

use http::{HeaderMap, HeaderValue, header};
use traza_web::{Html, Response, cookie, html, ui};

use crate::places::{self, Place};

/// Cookie with the codes of the last places a person opened.
const RECENT: &str = "traza-lugares";
const RECENT_MAX: usize = 5;
const RESULTS: usize = 8;

/// A search line for places.
pub struct Picker<'a> {
    pub action: &'a str,
    /// What is asked for.
    pub label: &'a str,
    pub typed: &'a str,
    /// Places the address already has.
    pub chosen: &'a [&'static Place],
    pub recent: Vec<&'static Place>,
    /// Whether a place can be chosen now.
    pub fits: &'a dyn Fn(&Place) -> bool,
    /// Where choosing a place leads.
    pub link: &'a dyn Fn(&Place) -> String,
}

impl Picker<'_> {
    pub fn draw(&self) -> Html {
        let fitting = places::find(self.typed, RESULTS * 4);
        let fitting = fitting.into_iter().filter(|place| (self.fits)(place));
        let found: Vec<_> = without_repeats(fitting).take(RESULTS).collect();
        let recent: Vec<_> = self.recent.iter().filter(|place| (self.fits)(place)).collect();
        html! {
            div.stack.tight {
                form.stack.tight method="get" action=(self.action) data-swap="#lugares" data-live
                    role="search" aria-label="Buscar un lugar" {
                    label.strong for="lugar" { (self.label) }
                    @for place in self.chosen { (ui::hidden("lugar", place.code)) }
                    div.search {
                        input id="lugar" type="search" name="q" value=(self.typed) maxlength="120"
                            placeholder="Medellín, Boyacá, 76001" autocomplete="off";
                        button.btn.main type="submit" { "Buscar" }
                    }
                }
                div id="lugares" {
                    @if !found.is_empty() {
                        ul.items aria-label="Lugares encontrados" { @for place in &found { (self.result(place)) } }
                    } @else if !self.typed.trim().is_empty() {
                        p.muted {
                            "Ningún lugar se llama así o no se puede agregar. Prueba con otra parte del nombre "
                            "o con el código del DANE."
                        }
                    } @else if !recent.is_empty() {
                        p.row {
                            span.muted { "Lo último que miraste" }
                            @for place in recent { a href=((self.link)(place)) { (place.full()) } }
                        }
                    }
                }
            }
        }
    }

    fn result(&self, place: &Place) -> Html {
        let kind = if place.is_bogota() { "Departamento y municipio" } else { place.level.label() };
        html! {
            li {
                div {
                    a.strong href=((self.link)(place)) { (place.full()) }
                    div.meta { (kind) ", código " (place.code) }
                }
            }
        }
    }
}

/// Bogotá is in the official list twice, as a department and as a municipality, and nobody
/// should have to choose between them.
pub fn without_repeats(
    places: impl Iterator<Item = &'static Place>,
) -> impl Iterator<Item = &'static Place> {
    let mut seen = false;
    places.filter(move |place| !place.is_bogota() || !std::mem::replace(&mut seen, true))
}

/// Places opened lately, newest first.
pub fn recent(headers: &HeaderMap) -> Vec<&'static Place> {
    let codes = cookie(headers, RECENT).unwrap_or_default().split('.');
    codes.filter_map(places::get).take(RECENT_MAX).collect()
}

/// Remembers in the browser that a person opened a place.
pub fn remember(mut page: Response, headers: &HeaderMap, place: &Place) -> Response {
    let others = recent(headers).into_iter().map(|other| other.code);
    let codes: Vec<&str> = std::iter::once(place.code)
        .chain(others.filter(|code| *code != place.code))
        .take(RECENT_MAX)
        .collect();
    let codes = codes.join(".");
    let value =
        format!("{RECENT}={codes}; Path=/markets; Max-Age=15552000; HttpOnly; SameSite=Lax");
    if let Ok(value) = HeaderValue::from_str(&value) {
        page.headers_mut().append(header::SET_COOKIE, value);
    }
    page
}

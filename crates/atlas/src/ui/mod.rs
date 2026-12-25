//! The pages of the Atlas: a finder of sources, one page for each, and what they share.

mod class;
mod layer;
mod list;
mod method;
mod portal;
mod table;
mod trace;

use traza_kit::{At as Instant, Error, Identifier, Result, Str};
use traza_web::{
    Caller, Finder, Hit, Html, Out, Path, Response, Routes,
    axum::response::IntoResponse,
    html,
    ui::{self, Line, Origin},
};

use crate::{
    atlas::{At, atlas},
    browse::{self, Filters},
    column::Sure,
    source::{LAYERS_SEEN, TABLES_SEEN},
};

pub const ASSETS: &[(&str, &[u8])] = &[("atlas.css", include_bytes!("../../assets/atlas.css"))];

pub fn routes() -> Routes {
    Routes::new()
        .page("/sources", list::list)
        .page("/sources/rastro", trace::trace)
        .page("/sources/clase/{class}", class::class)
        .page("/sources/{id}", open)
        .page("/metodo", method::method)
}

async fn open(caller: Caller, Path(id): Path<Identifier>) -> Out<Response> {
    let atlas = atlas()?;
    let missing = || Error::missing("SOURCE_NOT_FOUND", "Esa fuente no está en el Atlas.");
    let entry = atlas.entry(&id).ok_or_else(missing)?;
    Ok(match entry.at {
        At::Table(at) => table::page(&caller, atlas, entry, at)?.into_response(),
        At::Layer(at) => layer::page(atlas, entry, at).into_response(),
        At::Portal(at) => portal::page(atlas, entry, at).into_response(),
    })
}

/// How sure Traza is of what something means, as a map line.
fn line(sure: Sure) -> Line {
    match sure {
        Sure::Checked => Line::Verified,
        Sure::Rule => Line::Rule,
        Sure::Likely => Line::Inferred,
        Sure::Literal => Line::Literal,
    }
}

fn certainty(sure: Sure) -> Html {
    ui::line(line(sure))
}

/// Where what this page says comes from.
fn catalogue(name: &str, href: &str, seen: &str) -> Origin {
    let origin = Origin::new(name).href(href);
    match Instant::parse(&format!("{seen}T12:00:00-05:00")) {
        Some(at) => origin.note(format!(
            "Traza leyó este catálogo el {}. No se ha descargado ningún dato",
            traza_kit::time::date(at.local_date())
        )),
        None => origin,
    }
}

fn tables_origin() -> Origin {
    catalogue("Catálogo de datos.gov.co", "https://www.datos.gov.co", TABLES_SEEN)
}

fn layers_origin() -> Origin {
    catalogue(
        "Catálogo nacional de metadatos geográficos, ICDE",
        "https://metadatos.icde.gov.co",
        LAYERS_SEEN,
    )
}

/// A link that leaves Traza.
fn outside(href: &str, text: &str, class: &str) -> Html {
    html! { a class=[(!class.is_empty()).then_some(class)] href=(href) target="_blank" rel="noopener noreferrer" { (text) } }
}

/// A label inside a sentence.
fn lower(label: &str) -> String {
    let mut letters = label.chars();
    let first = letters.next().map(|first| first.to_lowercase().collect::<String>());
    first.unwrap_or_default() + letters.as_str()
}

/// Text written by a publisher: its paragraphs, with the end folded when it is long.
fn told(text: &str) -> Html {
    let parts: Vec<&str> =
        text.split(['\n', '\r']).map(str::trim).filter(|part| !part.is_empty()).collect();
    let mut shown = 0;
    let mut length = 0;
    for part in &parts {
        if shown > 0 && length + part.len() > 1_400 {
            break;
        }
        length += part.len();
        shown += 1;
    }
    html! {
        div.stack.tight.told {
            @for part in &parts[..shown] { p { (part) } }
        }
        @if shown < parts.len() {
            (ui::more("Leer el resto", html! {
                div.stack.tight.told { @for part in &parts[shown..] { p { (part) } } }
            }))
        }
    }
}

/// The sources in the search box of the whole application.
pub struct Sources;

impl Finder for Sources {
    fn find(&self, _: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        let Ok(words) = Str::new(query) else { return Ok(Vec::new()) };
        let found = browse::find(&Filters { q: Some(words), ..Filters::default() })?;
        // Half an answer about sources would push better answers down.
        if found.partial {
            return Ok(Vec::new());
        }
        let hits = found.entries.into_iter().take(limit).map(|entry| Hit {
            group: "Fuentes",
            title: entry.title.clone(),
            detail: entry.publisher.clone(),
            href: entry.href(),
        });
        Ok(hits.collect())
    }
}

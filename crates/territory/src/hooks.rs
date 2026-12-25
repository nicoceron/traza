//! What this slice adds to the rest of Traza: survey figures for a new market case, the drawing of
//! everything a case keeps from here, and places in the search box.

use traza_cases::{
    Found, Hook,
    work::{Evidence, EvidenceKind},
};
use traza_kit::{At, Result, digest};
use traza_source::capability;
use traza_web::{App, Caller, Finder, Hit, Html, viewer};

use crate::{
    brief::{
        digital,
        published::{self, Request},
    },
    estimates::typed,
    places::{self, Level, Place},
    questions, ui,
};

/// Questions and figures that a new case starts with. The rest are one link away.
const QUESTIONS: usize = 4;
const FIGURES: usize = 20;

pub struct Hooks;

impl Hook for Hooks {
    fn show(&self, evidence: &Evidence) -> Option<Html> {
        ui::saved::draw(evidence)
    }

    fn market<'a>(&'a self, app: &'a App, query: &'a str, family: &'a str) -> Found<'a, Evidence> {
        Some(Box::pin(async move { market(app, query, family) }))
    }
}

/// What published surveys say about a product or service. The reviewed context about internet and
/// artificial intelligence goes first. For anything else it looks for figures about every word,
/// and when there are none the case keeps that answer too.
fn market(app: &App, query: &str, family: &str) -> Result<Evidence> {
    capability::require(app, capability::SURVEYS)?;
    let context = digital::around(query, family)?;
    if context.items.is_empty()
        && let Some(figures) = figures(query, family)?
    {
        return Ok(figures);
    }
    let identity = digest(&[query, family]);
    let revision = digest(&context);
    Evidence::new(EvidenceKind::Survey, &identity, &revision, &context, false, At::now())
}

fn figures(query: &str, family: &str) -> Result<Option<Evidence>> {
    let found = questions::about(&typed(query)?, Some(family).filter(|name| !name.is_empty()));
    let rows = found.figures(QUESTIONS, FIGURES);
    let Some(viewer) = viewer().filter(|_| found.whole && !rows.is_empty()) else {
        return Ok(None);
    };
    let title = format!("Encuestas sobre {query}");
    let question = format!("Qué publica el DANE sobre {query}");
    let brief = published::build(&viewer, &Request::new(&title, &question, &rows)?)?;
    Ok(Some(brief.ready()?.evidence))
}

/// Departments and municipalities by name or code.
pub struct Places;

impl Finder for Places {
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>> {
        if !caller.can("geography:read") {
            return Ok(Vec::new());
        }
        let found = places::find(query, limit).into_iter();
        Ok(ui::without_repeats(found).map(hit).collect())
    }
}

fn hit(place: &'static Place) -> Hit {
    let detail = match place.level {
        _ if place.is_bogota() => "Departamento y municipio".to_owned(),
        Level::Department => "Departamento".to_owned(),
        _ => format!("Municipio de {}", place.department().name),
    };
    let title = place.name.clone();
    Hit { group: "Municipios y departamentos", title, detail, href: place.href() }
}

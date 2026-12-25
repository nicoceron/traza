//! Up to twenty published survey figures kept side by side, each with its own question,
//! population, place and year. They are never added or compared with each other.

use std::collections::{BTreeMap, HashSet};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::work::EvidenceKind;
use traza_kit::{Check, Digest, Error, List, Result, Rule, Str, Text, choice, digest, rule};
use traza_source::capability;
use traza_web::Viewer;

use super::{Brief, Ready, Terms, api::tenant, save_body, seal};
use crate::estimates::{self, CATALOGUE, Published, Selection, typed};

pub const SCHEMA: &str = "published-consumer-brief/1";
const IDENTITY: &str = "dane:published-consumer-brief/1";
/// What a case with these figures says about its place.
pub const PLACE: &str = "Dominios publicados de cada celda; no se combinan poblaciones";
const MAX_PAGE: usize = 25;

/// Limits of every brief of this kind. Their text is part of its digest.
const LIMITS: [&str; 4] = [
    "Cada celda conserva su pregunta, población, dominio, periodo y denominador publicados. \
     La selección no establece comparabilidad, diferencias significativas ni un total combinado.",
    "No se infiere demanda, clientes, disposición a pagar ni valores para otras geografías. \
     No se enlazan personas, hogares ni empresas.",
    "La cobertura se limita a las tablas materializadas y verificadas. Una búsqueda de \
     metadatos o un resultado vacío no produce una estimación.",
    "Los intervalos, márgenes y niveles no publicados o no verificados permanecen desconocidos. \
     Se conservan las limitaciones de cada fuente y los valores originales.",
];

pub const TERMS: Terms = Terms {
    capability: capability::SURVEYS,
    permission: "entity:read",
    changed: "CONSUMER_BRIEF_PREVIEW_CHANGED",
    misplaced: "PUBLISHED_WORK_SCOPE_INVALID",
};

choice! {
    /// The surveys with figures ready to use, with what each one is about.
    pub enum Family {
        Culture = "ECC" => "Cine, conciertos, libros y otros consumos culturales",
        Time = "ENUT" => "En qué usa el tiempo la gente",
        Reading = "ENLEC" => "Hábitos de lectura",
        Spending = "ENPH" => "Gasto de los hogares por categoría",
        Digital = "ENTIC Hogares" => "Uso de inteligencia artificial",
        Living = "ECV" => "Internet y vivienda en los hogares",
        Travel = "EGIT" => "Viajes y excursiones dentro del país",
        SmallBusiness = "EMICRON" => "Micronegocios",
        BogotaRegion = "Multipurpose" => "Mascotas e internet en Bogotá y municipios cercanos",
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CatalogQuery {
    pub family: Family,
    #[serde(default)]
    pub query: Str<0, 120>,
    #[serde(default)]
    pub question_id: Option<Digest>,
    #[serde(default)]
    pub period: Option<Str<1, 100>>,
    #[serde(default)]
    pub domain_id: Option<Digest>,
    #[serde(default)]
    pub cohort_id: Option<Digest>,
    #[serde(default)]
    pub offset: usize,
    #[serde(default = "full_page")]
    pub limit: usize,
}

fn full_page() -> usize {
    MAX_PAGE
}

impl Check for CatalogQuery {
    fn check(&self) -> Result<(), Rule> {
        rule!((1..=MAX_PAGE).contains(&self.limit), "PUBLISHED_PAGE_INVALID", "limit");
        rule!(self.offset <= 100_000, "PUBLISHED_PAGE_INVALID", "offset");
        Ok(())
    }
}

/// Something that narrows the figures, with how many it leaves.
#[derive(Debug, Serialize)]
pub struct Facet {
    pub id: String,
    pub label: String,
    pub count: usize,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Cell {
    pub row_json: String,
    pub selection: Selection,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub title: Str<1, 200>,
    pub question: Text,
    pub registry_revision: Digest,
    pub cells: List<Selection, 20>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Snapshot {
    pub registry_revision: String,
    pub source_revisions: BTreeMap<String, String>,
    pub cells: Vec<Cell>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PublishedBrief {
    pub schema_version: String,
    pub tenant_id: String,
    pub principal_id: String,
    pub request: Request,
    pub snapshot: Snapshot,
    pub limitations: Vec<String>,
    pub sha256: Digest,
}

save_body!(
    /// Body of `published_consumer_briefs.save`.
    SavePublished { published_brief: Request },
    "PUBLISHED_WORK_SCOPE_INVALID"
);

impl Brief for Request {
    fn title(&self) -> &str {
        &self.title
    }
    fn question(&self) -> &str {
        &self.question
    }
}

impl Check for Request {
    fn check(&self) -> Result<(), Rule> {
        rule!(!self.cells.is_empty(), "PUBLISHED_CELL_REQUIRED", "cells");
        let distinct: HashSet<&str> = self.cells.iter().map(|cell| &*cell.indicator_id).collect();
        rule!(distinct.len() == self.cells.len(), "PUBLISHED_SELECTION_INVALID", "cells");
        Ok(())
    }
}

fn sources() -> Value {
    let mut sources = estimates::revisions();
    sources["survey-discovery"] = CATALOGUE.into();
    sources
}

/// Names the exact set of figures on offer. A new release of any survey changes it.
pub fn revision() -> &'static str {
    static REVISION: std::sync::LazyLock<String> = std::sync::LazyLock::new(|| {
        let ordered: BTreeMap<&str, &Selection> = estimates::all()
            .iter()
            .filter_map(|row| Some((&*row.indicator_id, row.selection.as_ref()?)))
            .collect();
        digest(&json!({
            "version": "published-questions/1",
            "sources": sources(),
            "selections": ordered.into_values().collect::<Vec<_>>(),
        }))
    });
    &REVISION
}

/// Figures of one survey, narrowed by question, period, place and group in that order.
pub fn catalog(query: &CatalogQuery) -> Result<Value> {
    let words = typed(&query.query)?;
    let family: Vec<Chosen> = estimates::all()
        .iter()
        .filter(|row| row.family == query.family.as_str())
        .filter_map(|row| Some((row, row.selection.as_ref()?)))
        .collect();
    let any = !family.is_empty();
    let mut found: Vec<Chosen> =
        family.into_iter().filter(|(row, _)| row.matches(&words)).collect();
    let mut narrow =
        |id: fn(&Selection) -> &str, label: fn(&Published) -> String, want: Option<&str>| {
            let facets = facets(&found, id, label);
            if let Some(want) = want {
                found.retain(|(_, selection)| id(selection) == want);
            }
            facets
        };
    let questions = narrow(|s| &s.question_id, question_label, query.question_id.as_deref());
    let periods = narrow(|s| &s.period, |row| row.period.to_string(), query.period.as_deref());
    let domains = narrow(|s| &s.domain_id, domain_label, query.domain_id.as_deref());
    let cohorts = narrow(|s| &s.cohort_id, cohort_label, query.cohort_id.as_deref());
    let items: Vec<Cell> = found.iter().skip(query.offset).take(query.limit).map(cell).collect();
    let mut body = json!({
        "schema_version": "published-consumer-catalog/1",
        "request": query,
        "registry_revision": revision(),
        "source_revisions": sources(),
        "families": Family::ALL.iter().map(|family| json!({
            "family": family,
            "count": estimates::all().iter().filter(|row| row.family == family.as_str()).count(),
        })).collect::<Vec<_>>(),
        "questions": questions,
        "periods": periods,
        "domains": domains,
        "cohorts": cohorts,
        "items": items,
        "total": found.len(),
        "status": match (found.is_empty(), any) {
            (false, _) => "published_estimates",
            (true, true) => "no_matching_estimates",
            (true, false) => "not_materialized",
        },
        "limitations": LIMITS,
    });
    body["sha256"] = digest(&body).into();
    Ok(body)
}

type Chosen = (&'static Published, &'static Selection);

fn cell((row, selection): &Chosen) -> Cell {
    Cell { row_json: row.text.into(), selection: (*selection).clone() }
}

fn facets(
    found: &[Chosen],
    id: fn(&Selection) -> &str,
    label: fn(&Published) -> String,
) -> Vec<Facet> {
    let mut values: BTreeMap<&str, (String, usize)> = BTreeMap::new();
    for (row, selection) in found {
        values.entry(id(selection)).or_insert_with(|| (label(row), 0)).1 += 1;
    }
    let mut facets: Vec<Facet> = values
        .into_iter()
        .map(|(id, (label, count))| Facet { id: id.into(), label, count })
        .collect();
    facets.sort_by(|a, b| (&a.label, &a.id).cmp(&(&b.label, &b.id)));
    facets
}

fn question_label(row: &Published) -> String {
    format!("{} · {} · {}", row.question(), row.file(), row.sheet())
}

fn domain_label(row: &Published) -> String {
    match &row.geographic_scope {
        Some(scope) => format!("{} · {scope}", row.geography.label),
        None => row.geography.label.to_string(),
    }
}

fn cohort_label(row: &Published) -> String {
    format!("{} · {} · {}", row.population, row.group().join(" / "), row.unit)
}

impl Request {
    /// Asks for some figures as they are published now.
    pub fn new(title: &str, question: &str, rows: &[&Published]) -> Result<Self> {
        let cells = rows.iter().filter_map(|row| row.selection.clone()).collect();
        Ok(Self {
            title: Str::clip(title),
            question: Text::clip(question),
            registry_revision: Digest::new(revision()).map_err(Error::internal)?,
            cells: List::new(cells).map_err(Error::internal)?,
        })
    }
}

/// Reads the chosen figures again and refuses any that is not exactly the one chosen.
pub fn build(viewer: &Viewer, request: &Request) -> Result<PublishedBrief> {
    if *request.registry_revision != *revision() {
        return Err(Error::invalid(
            "PUBLISHED_REGISTRY_CHANGED",
            "Las encuestas publicadas cambiaron. Vuelve a elegir las cifras.",
        ));
    }
    let mut cells = Vec::new();
    for wanted in &request.cells {
        let row = estimates::get(&wanted.indicator_id);
        let chosen = row.and_then(|row| Some((row, row.selection.as_ref()?)));
        let chosen = chosen.filter(|(_, current)| *current == wanted).ok_or_else(|| {
            Error::invalid(
                "PUBLISHED_CELLS_INVALID",
                "Una de las cifras elegidas ya no es la misma. Vuelve a elegirla.",
            )
        })?;
        cells.push(cell(&chosen));
    }
    let (sealed, _) = seal(
        json!({
            "schema_version": SCHEMA,
            "tenant_id": tenant(viewer)?,
            "principal_id": viewer.principal,
            "request": request,
            "snapshot": {
                "registry_revision": revision(),
                "source_revisions": sources(),
                "cells": cells,
            },
            "limitations": LIMITS,
        }),
        || Error::too_large("PUBLISHED_BRIEF_TOO_LARGE", "Son demasiadas cifras. Quita algunas."),
    )?;
    Ok(serde_json::from_value(sealed)?)
}

impl PublishedBrief {
    pub fn ready(&self) -> Result<Ready> {
        let ready =
            Ready::new("published-brief", EvidenceKind::Survey, IDENTITY, self, &self.sha256)?;
        Ok(ready.about(PLACE.into()))
    }
}

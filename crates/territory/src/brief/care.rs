//! How many people care for small children at home and how long it takes them, from one reviewed
//! table of the 2024–2025 time use survey. Two annexes publish it, and they are never mixed.

use std::collections::HashSet;

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_cases::work::EvidenceKind;
use traza_kit::{Check, Digest, Error, List, Result, Rule, Str, Text, choice, digest, rule};
use traza_source::capability;
use traza_web::Caller;

use super::{Brief, Ready, Terms, api::tenant, save_body, seal};
use crate::estimates::{self, Published, REGISTRY, SURVEYS};

pub const SCHEMA: &str = "consumer-care-brief/1";
const IDENTITY: &str = "dane:consumer-care-brief/1";
pub const STUDY: &str = "910";
const SHEET: &str = "Cuadro_11";

/// Limits of every brief of this kind. Their text is part of its digest.
const LIMITS: [&str; 5] = [
    "Celdas publicadas de ENUT 2024–2025, para personas de 10 años y más. \
     El total nacional pertenece exclusivamente al anexo seleccionado; \
     no se aplica ningún filtro municipal ni se mezclan los dos anexos.",
    "Participación es un porcentaje de la población indicada. El tiempo diario \
     es un promedio condicionado a participar; no es un promedio de toda la población.",
    "La población se publica en miles de personas. El número de participantes \
     en las celdas de tiempo no está publicado y no se calcula a partir del porcentaje.",
    "Esta definición de cuidado incluye jugar, leer o contar cuentos y llevar al parque \
     a menores de cinco años del hogar; no equivale a todas las actividades de cuidado.",
    "No estima demanda, clientes, disposición a pagar, tendencias entre anexos ni \
     diferencias estadísticamente significativas. Los intervalos publicados se conservan.",
];

pub const TERMS: Terms = Terms {
    capability: capability::SURVEYS,
    permission: "entity:read",
    changed: "CONSUMER_BRIEF_PREVIEW_CHANGED",
    misplaced: "CONSUMER_BRIEF_WORK_SCOPE_INVALID",
};

choice! {
    pub enum Topic {
        SmallChildren = "household-child-under-five-care"
            => "Cuidado de menores de 5 años en el hogar",
    }
}

choice! {
    /// The two annexes that publish the table.
    pub enum Annex {
        Comparable = "comparable_previous_waves_2024_2025"
            => "Comparable con mediciones anteriores",
        EightRegions = "eight_regions_2024_2025" => "Con las ocho regiones",
    }
}

choice! {
    pub enum Area {
        National = "national" => "Total nacional",
    }
}

choice! {
    pub enum Period {
        Latest = "2024-2025" => "2024–2025",
    }
}

choice! {
    pub enum Cohort {
        Everyone = "Total" => "Total",
        Men = "Hombre" => "Hombres",
        Women = "Mujer" => "Mujeres",
    }
}

impl Annex {
    /// The one that covers the whole country, so pages and new cases begin with it. The other
    /// leaves out Orinoquía and Amazonía, which earlier surveys did not visit.
    pub const COMPLETE: Self = Self::EightRegions;

    /// What a case with this annex says about its place.
    pub fn place(self) -> &'static str {
        match self {
            Self::Comparable => "Anexo comparable con ondas anteriores · total nacional publicado",
            Self::EightRegions => "Anexo de ocho regiones · total nacional publicado",
        }
    }
}

impl Cohort {
    /// Cells with the share of people who take part and with their minutes a day.
    const fn cells(self) -> [&'static str; 2] {
        match self {
            Self::Everyone => ["E13", "Q13"],
            Self::Men => ["I13", "U13"],
            Self::Women => ["M13", "Y13"],
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub topic: Topic,
    pub annex: Annex,
    pub geography: Area,
    pub period: Period,
    pub cohorts: List<Cohort, 3>,
    pub title: Str<1, 200>,
    pub question: Text,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Snapshot {
    pub registry_revision: String,
    pub indicator_revision: String,
    pub cells_json: Vec<String>,
    pub cells_sha256: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CareBrief {
    pub schema_version: String,
    pub tenant_id: String,
    pub principal_id: String,
    pub request: Request,
    pub snapshot: Snapshot,
    pub annex_label: String,
    pub limitations: Vec<String>,
    pub sha256: Digest,
}

save_body!(
    /// Body of `consumer_briefs.save`.
    SaveCare { consumer_brief: Request },
    "CONSUMER_BRIEF_WORK_SCOPE_INVALID"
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
        rule!(!self.cohorts.is_empty(), "CONSUMER_BRIEF_COHORT_REQUIRED", "cohorts");
        let distinct: HashSet<&str> = self.cohorts.iter().map(|cohort| cohort.as_str()).collect();
        rule!(distinct.len() == self.cohorts.len(), "CONSUMER_BRIEF_SCOPE_INVALID", "cohorts");
        Ok(())
    }
}

/// The published cells of the request: first who takes part, then for how long.
fn cells(request: &Request) -> Result<Vec<&'static Published>> {
    let place = |cell: &str| {
        estimates::of_study(STUDY).find(|row| {
            row.geographic_scope.as_deref() == Some(request.annex.as_str())
                && row.sheet() == SHEET
                && row.cell() == cell
        })
    };
    let wanted = [0, 1]
        .into_iter()
        .flat_map(|measure| request.cohorts.iter().map(move |cohort| cohort.cells()[measure]));
    wanted.map(place).collect::<Option<_>>().ok_or_else(|| {
        Error::invalid(
            "CONSUMER_BRIEF_CELLS_UNAVAILABLE",
            "Esas cifras de la encuesta no están disponibles.",
        )
    })
}

pub fn build(caller: &Caller, request: &Request) -> Result<CareBrief> {
    let cells: Vec<String> = cells(request)?.iter().map(|row| row.text.to_owned()).collect();
    let (sealed, _) = seal(
        json!({
            "schema_version": SCHEMA,
            "tenant_id": tenant(&caller.viewer)?,
            "principal_id": caller.viewer.principal,
            "request": request,
            "snapshot": {
                "registry_revision": REGISTRY,
                "indicator_revision": SURVEYS,
                "cells_sha256": digest(&cells),
                "cells_json": cells,
            },
            "annex_label": request.annex.place(),
            "limitations": LIMITS,
        }),
        || Error::too_large("CONSUMER_BRIEF_TOO_LARGE", "Son demasiadas cifras. Quita algunas."),
    )?;
    Ok(serde_json::from_value(sealed)?)
}

impl CareBrief {
    pub fn ready(&self) -> Result<Ready> {
        let ready =
            Ready::new("consumer-brief", EvidenceKind::Survey, IDENTITY, self, &self.sha256)?;
        Ok(ready.about(self.annex_label.clone()))
    }
}

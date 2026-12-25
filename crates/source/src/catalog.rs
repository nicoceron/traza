//! What each group of sources gives and where people meet it.

use std::sync::LazyLock;

use serde::Serialize;
use traza_cases::work::EvidenceKind;

use crate::capability::{
    BUYERS, DECISIONS, DIRECTORY, LOOKUP, PROFILES, SCREENING, SPENDING, SURVEYS, geo,
};

/// Sources that open and close together.
#[derive(Debug, Clone, Serialize)]
pub struct Binding {
    pub capability_id: String,
    pub label: &'static str,
    pub description: &'static str,
    pub operations: &'static [&'static str],
    /// Kinds of evidence a case can hold from it.
    pub evidence_kinds: &'static [EvidenceKind],
    /// Where people meet it, with the names of the menu.
    pub surfaces: &'static [&'static str],
    /// Whether watched cases ask it again on their own.
    pub watches_depend: bool,
}

/// Reviewed city layers, with the names people read.
pub const LAYERS: [(&str, &str); 16] = [
    ("bogota-population-upz-2026", "Bogotá, población proyectada por UPZ en 2026"),
    ("bogota-census-2018", "Bogotá, censo de población y vivienda de 2018"),
    ("bogota-buildings", "Bogotá, construcciones catastrales"),
    ("bogota-crashes", "Bogotá, siniestros viales"),
    ("bogota-land-value-2026", "Bogotá, valor de referencia del suelo en 2026"),
    ("bogota-land-use-2026", "Bogotá, uso económico del suelo en 2026"),
    ("bogota-stratification", "Bogotá, estratificación socioeconómica"),
    ("bogota-hazard-flood", "Bogotá, amenaza por inundación"),
    ("bogota-hazard-ponding", "Bogotá, amenaza por encharcamiento"),
    ("bogota-hazard-landslide", "Bogotá, amenaza por movimientos en masa"),
    ("bogota-hazard-torrential", "Bogotá, amenaza por avenidas torrenciales"),
    ("bogota-facilities-2025", "Bogotá, equipamientos en 2025"),
    ("medellin-census-2018", "Medellín, censo de población y vivienda de 2018"),
    ("cali-census-2018", "Cali, censo de población y vivienda de 2018"),
    ("barranquilla-census-2018", "Barranquilla, censo de población y vivienda de 2018"),
    ("bucaramanga-census-2018", "Bucaramanga, censo de población y vivienda de 2018"),
];

/// Every group, in the order operators see them.
pub static ALL: LazyLock<Vec<Binding>> =
    LazyLock::new(|| national().into_iter().chain(LAYERS.into_iter().map(layer)).collect());

pub fn find(id: &str) -> Option<&'static Binding> {
    ALL.iter().find(|binding| binding.capability_id == id)
}

/// The city layer behind a group.
pub fn layer_of(id: &str) -> Option<&str> {
    id.strip_prefix("geo:")
}

fn layer((id, label): (&str, &'static str)) -> Binding {
    Binding {
        capability_id: geo(id),
        label,
        description: "Capa del mapa de ciudades, con la edición y el alcance que declara su ficha.",
        operations: &[
            "geo.catalog",
            "geo.tile",
            "geo.selection",
            "geo.hexbins",
            "geo_briefs.preview",
            "geo_briefs.save",
        ],
        evidence_kinds: &[EvidenceKind::Market],
        surfaces: &["Mapa", "Casos", "Informes de casos"],
        watches_depend: false,
    }
}

fn national() -> [Binding; 8] {
    [
        Binding {
            capability_id: LOOKUP.into(),
            label: "Consulta de sociedades por NIT o nombre",
            description: "Lo que publica el registro de sociedades de Supersociedades.",
            operations: &["organizations.lookup", "organizations.candidate.lookup"],
            evidence_kinds: &[],
            surfaces: &["Integraciones"],
            watches_depend: false,
        },
        Binding {
            capability_id: SCREENING.into(),
            label: "Listas oficiales de sanciones y multas",
            description: "Coincidencias de una empresa en cada lista. Una ausencia nunca es una \
                          autorización.",
            operations: &[
                "organizations.screening",
                "workflows.screening",
                "batches.execute",
                "watches.execute",
            ],
            evidence_kinds: &[EvidenceKind::Screening],
            surfaces: &["Verificar", "Casos", "Seguimiento", "Informes de casos"],
            watches_depend: true,
        },
        Binding {
            capability_id: DIRECTORY.into(),
            label: "Directorio de empresas",
            description: "Empresas que publican Supersociedades y el RUES, cada una con su \
                          fuente.",
            operations: &[
                "organizations.discover",
                "organizations.candidate.lookup",
                "organizations.candidate.procurement",
                "workflows.create",
                "workflows.directory",
            ],
            evidence_kinds: &[EvidenceKind::Directory],
            surfaces: &["Proveedores", "Verificar", "Casos", "Informes de casos"],
            watches_depend: false,
        },
        Binding {
            capability_id: BUYERS.into(),
            label: "Compras públicas en SECOP II",
            description: "Planes, procesos y contratos publicados, consultados por separado.",
            operations: &[
                "buyers.discover",
                "cases.opportunity.create",
                "organizations.candidate.procurement",
                "workflows.renewal_preview",
                "workflows.review_renewal",
            ],
            evidence_kinds: &[EvidenceKind::Procurement],
            surfaces: &["Compradores", "Proveedores", "Casos", "Informes de casos"],
            watches_depend: false,
        },
        Binding {
            capability_id: SPENDING.into(),
            label: "Dinero público de municipios y departamentos",
            description: "Lo que cada uno comprometió y pagó según la Contraloría, con los \
                          contratos de sus proyectos.",
            operations: &[],
            evidence_kinds: &[],
            surfaces: &["Territorio", "Compradores"],
            watches_depend: false,
        },
        Binding {
            capability_id: DECISIONS.into(),
            label: "Comparaciones de departamentos",
            description: "Cultivos, turismo y contratos sumados por departamento y año.",
            operations: &[
                "decisions.list",
                "decisions.read",
                "territory_briefs.preview",
                "territory_briefs.save",
            ],
            evidence_kinds: &[EvidenceKind::Market],
            surfaces: &["Territorio", "Casos", "Informes de casos"],
            watches_depend: false,
        },
        Binding {
            capability_id: SURVEYS.into(),
            label: "Encuestas publicadas por el DANE",
            description: "Resultados publicados y verificados. Traza no estima nada desde \
                          microdatos.",
            operations: &[
                "surveys.search",
                "surveys.get",
                "surveys.indicators",
                "surveys.brief",
                "consumer_briefs.preview",
                "consumer_briefs.save",
                "published_consumer.catalog",
                "published_consumer.preview",
                "published_consumer.save",
                "workflows.create",
            ],
            evidence_kinds: &[EvidenceKind::Survey],
            surfaces: &["Territorio", "Casos", "Informes de casos"],
            watches_depend: false,
        },
        Binding {
            capability_id: PROFILES.into(),
            label: "Perfiles económicos del DANE",
            description: "Trece series agregadas que esta instalación guarda. No comprueban lo \
                          que el DANE publica hoy.",
            operations: &[
                "geographies.profile",
                "profile_briefs.catalog",
                "profile_briefs.preview",
                "profile_briefs.save",
            ],
            evidence_kinds: &[EvidenceKind::Market],
            surfaces: &["Territorio", "Casos", "Informes de casos"],
            watches_depend: false,
        },
    ]
}

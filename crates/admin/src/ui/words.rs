//! How failures and states are said to people who do not know addresses or codes.

use traza_source::{
    catalog,
    usage::{self, Outcome, Workflow},
};
use traza_web::{
    Html,
    ui::{self, Mark},
};

use crate::{
    failure::Failed,
    feedback,
    status::{Component, Health},
    suggestion, support,
};

/// Parts of Traza by the first word of their address, as they read after a verb.
const AREAS: [(&str, &str); 31] = [
    ("", "Inicio"),
    ("ajustes", "Ajustes"),
    ("cases", "Casos"),
    ("changes", "un cambio de Trabajo recurrente"),
    ("customers", "Compradores"),
    ("datos", "el Atlas de fuentes"),
    ("drafts", "los borradores"),
    ("empezar", "los primeros pasos"),
    ("geo", "el Mapa"),
    ("identity", "la comparación de registros"),
    ("integrations", "las claves de acceso"),
    ("investigations", "Investigaciones"),
    ("kyb-templates", "los formularios para empresas"),
    ("lifecycle", "la conservación de los casos"),
    ("lists", "Listas propias"),
    ("markets", "Territorio"),
    ("meaning-review", "el significado de los datos"),
    ("policies", "las políticas"),
    ("review-queue", "Por revisar"),
    ("scenarios", "Escenarios"),
    ("screening", "Verificar"),
    ("search", "la búsqueda"),
    ("source-operations", "las fuentes"),
    ("sources", "el Atlas de fuentes"),
    ("sugerencias", "las sugerencias"),
    ("suppliers", "Proveedores"),
    ("support", "Ayuda"),
    ("suscripcion", "la suscripción"),
    ("team", "el equipo"),
    ("usage", "Consumo"),
    ("work", "Trabajo recurrente"),
];

/// Parts of a case, by the word that follows its identifier.
const PARTS: [(&str, &str); 12] = [
    ("decision", "la decisión de un caso"),
    ("documentos", "los documentos de un caso"),
    ("escaladas", "las verificaciones de un caso"),
    ("evidencia", "la evidencia de un caso"),
    ("historial", "el historial de un caso"),
    ("informes", "los informes de un caso"),
    ("listas", "las listas de un caso"),
    ("problemas", "los problemas reportados de un caso"),
    ("opportunity", "la oportunidad de un caso"),
    ("shortlist", "los proveedores de un caso"),
    ("tareas", "las tareas de un caso"),
    ("verificaciones", "las verificaciones de un caso"),
];

fn named(table: &[(&str, &'static str)], word: &str) -> Option<&'static str> {
    table.iter().find(|(known, _)| *known == word).map(|(_, name)| *name)
}

/// The part of Traza behind an address or the template of one.
pub(super) fn area(path: &str) -> Option<&'static str> {
    let path = path.split('?').next().unwrap_or_default();
    let mut words = path.trim_start_matches('/').split('/');
    let area = named(&AREAS, words.next().unwrap_or_default());
    let part = words.nth(1).and_then(|part| named(&PARTS, part));
    part.filter(|_| area == Some("Casos")).or(area)
}

/// `No se pudo abrir el Mapa`
pub(super) fn failed(failed: &Failed) -> String {
    if let Some(work) = Workflow::parse(&failed.operation) {
        let how = match failed.outcome {
            Some(Outcome::Partial) => "quedó sin terminar",
            Some(Outcome::Cancelled) => "se canceló",
            Some(Outcome::Refused) => "no empezó",
            _ => "falló",
        };
        let work = match work {
            Workflow::Batch => "La consulta de un lote",
            Workflow::Watch => "La consulta de un seguimiento",
            Workflow::Interactive => "La consulta de las listas de un caso",
        };
        return format!("{work} {how}");
    }
    let (method, route) = failed.operation.split_once(' ').unwrap_or_default();
    if route.starts_with("/v1/") {
        return "Otro programa no recibió respuesta".into();
    }
    let place = area(route).unwrap_or("una página");
    let verb = if method == "GET" { "abrir" } else { "guardar en" };
    format!("No se pudo {verb} {place}")
}

/// Why it failed, for someone who does not know its codes.
pub(super) fn reason(failed: &Failed) -> &'static str {
    let known = failed.error_code.as_deref().and_then(usage::why);
    known.unwrap_or(match failed.status_code {
        Some(429) => "Había muchas solicitudes al mismo tiempo",
        Some(503) => "No estaba disponible en ese momento",
        _ => "Traza tuvo un error",
    })
}

/// How a part of Traza is. A source is never turned off, it has nothing to answer with.
pub(super) fn health(part: &Component) -> Html {
    let mark = match part.status {
        Health::Working => Mark::Full,
        Health::Limited => Mark::Half,
        Health::Off if catalog::find(&part.key).is_some() => {
            return ui::mark(Mark::Open, "Sin datos aquí");
        }
        Health::Off => Mark::Open,
        Health::Down => Mark::Due,
    };
    ui::mark(mark, part.status.label())
}

pub(super) fn request(value: support::State) -> Html {
    let mark = match value {
        support::State::Open => Mark::Open,
        support::State::Working => Mark::Half,
        support::State::Waiting => Mark::Due,
        support::State::Resolved => Mark::Full,
        support::State::Closed => Mark::Stop,
    };
    ui::mark(mark, value.label())
}

pub(super) fn idea(value: suggestion::State) -> Html {
    let mark = match value {
        suggestion::State::Received => Mark::Open,
        suggestion::State::Studying => Mark::Half,
        suggestion::State::Done => Mark::Full,
        suggestion::State::Declined => Mark::Stop,
    };
    ui::mark(mark, value.label())
}

pub(super) fn report(value: feedback::State) -> Html {
    let mark = match value {
        feedback::State::Open => Mark::Open,
        feedback::State::Reviewing => Mark::Half,
        feedback::State::Resolved => Mark::Full,
        feedback::State::Declined => Mark::Stop,
    };
    ui::mark(mark, value.label())
}

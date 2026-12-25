//! The words of the steps of a plan: a name for each one, and the question it answers.

use traza_cases::buyer::Phase;

use crate::capability::Want;

/// A number is written as people write it.
pub fn shown(subject: &str) -> String {
    if traza_market::contracts::is_company(subject) {
        traza_kit::nit::display(subject)
    } else {
        subject.to_owned()
    }
}

pub fn sector_title(want: Want, place: &str) -> String {
    match want {
        Want::Methods => format!("Cómo contratan las entidades de {place}"),
        Want::Sectors => format!("Qué sectores del Estado contratan en {place}"),
        Want::Contracts => format!("Tipos de contrato en {place}"),
        Want::Crops => format!("Cosechas de {place}"),
        _ => format!("Turismo en {place}"),
    }
}

pub fn sector_question(want: Want, place: &str, year: i32) -> String {
    match want {
        Want::Methods => {
            format!("¿De qué forma contrataron las entidades de {place} en {year}?")
        }
        Want::Sectors => {
            format!("¿De qué sector son las entidades que contrataron en {place} en {year}?")
        }
        Want::Contracts => {
            format!("¿Qué tipos de contrato firmaron las entidades de {place} en {year}?")
        }
        Want::Crops => format!("¿Cuánto se cosechó en {place} en {year}?"),
        _ => format!("¿Qué prestadores de turismo se registraron en {place} en {year}?"),
    }
}

/// `at` is empty or says the place, as in ` en Meta`.
pub fn purchases(stage: Phase, term: &str, year: i32, at: &str) -> (String, String) {
    match stage {
        Phase::Plans => (
            format!("Planes de compra de {year} con «{term}»"),
            format!("¿Quién planea comprar «{term}» en {year}?"),
        ),
        Phase::Processes => (
            format!("Procesos de compra de {year} con «{term}»{at}"),
            format!("¿Qué procesos publicados en {year}{at} mencionan «{term}»?"),
        ),
        Phase::Contracts => (
            format!("Contratos de {year} con «{term}»{at}"),
            format!("¿Qué contratos firmados en {year}{at} mencionan «{term}»?"),
        ),
    }
}

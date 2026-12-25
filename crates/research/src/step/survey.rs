//! What the surveys of DANE say about internet at home and about people who use artificial
//! intelligence. The figures come with the program, so this step asks nobody.

use rust_decimal::Decimal;
use serde::Deserialize;
use traza_kit::{At, Result, text::capital};
use traza_territory::digital::{self, Status};

use super::{Claim, size};
use crate::{
    observe::{Draft, Fact, Kind, Locator},
    run::turn::Outcome,
};

/// Three figures that one sentence tells.
pub struct Topic {
    pub figures: [&'static str; 3],
    /// The sentence, with its year and each figure in the order above.
    pub said: fn(i64, &str, &str, &str) -> String,
}

pub static TOPICS: [Topic; 2] = [
    Topic {
        figures: [
            "dane-ecv-2025-internet-bv16",
            "dane-ecv-2025-internet-bv17",
            "dane-ecv-2025-internet-bv18",
        ],
        said: |year, all, towns, country| {
            format!(
                "En {year} tenía internet {all} de los hogares del país. En las cabeceras municipales eran {towns} y en las zonas rurales {country}."
            )
        },
    },
    Topic {
        figures: [
            "dane-entic-2024-ai-activity-j16",
            "dane-entic-2024-ai-activity-p16",
            "dane-entic-2024-ai-activity-v16",
        ],
        said: |year, talk, work, media| {
            format!(
                "De las personas que usaron inteligencia artificial en {year}, {talk} lo hizo para comunicarse o hacer consultas, {work} para tareas de estudio o trabajo y {media} para crear imágenes, audios o videos."
            )
        },
    },
];

#[derive(Deserialize)]
struct Figure {
    indicator_id: String,
    label: String,
    value: Option<Decimal>,
    population: String,
    geography: Domain,
    period: String,
    study_id: String,
    source_url: String,
    source_sha256: String,
    source_locator: Cell,
    confidence_interval: Option<Interval>,
}

#[derive(Deserialize)]
struct Domain {
    label: String,
}

#[derive(Deserialize)]
struct Cell {
    worksheet: String,
    cell: String,
}

#[derive(Deserialize)]
struct Interval {
    lower: Option<Decimal>,
    upper: Option<Decimal>,
}

pub fn read(claim: &Claim) -> Result<Outcome> {
    let brief = digital::build("", "", claim.room().min(20))?;
    let at = At::now();
    let revision: String = brief.registry_revision.chars().take(48).collect();
    let mut locator =
        Locator::new("dane-survey-briefs", &format!("registry:{revision}"), at, &brief.brief_id);
    locator.content_sha256 = Some(brief.result_hash.clone());
    let first = Draft::new(
        Kind::Survey,
        "Internet en los hogares y uso de inteligencia artificial, DANE",
        locator,
    )
    .facts([
        Fact::text("status", "Estado", Some(brief.status.as_str())),
        Fact::number("indicator_count", "Cifras publicadas", Some(brief.total), ""),
        Fact::flag("truncated", "Había más", brief.truncated),
    ])
    .limits([
        "Los hogares con internet son de 2025. El uso de inteligencia artificial es de 2024.",
        "Las actividades no se suman, porque una persona puede hacer varias.",
        "No dice cuánta gente compraría algo ni cómo es en un departamento.",
    ]);
    let mut drafts = vec![first];
    for item in brief.items.iter().take(claim.room()) {
        drafts.push(figure(serde_json::from_value(item.clone())?, at));
    }
    let partial = brief.status != Status::Published;
    let gap = partial.then_some("PUBLISHED_CONTEXT_PARTIAL");
    Ok(Outcome::found(drafts, gap).read(0, brief.total, size(&brief)))
}

/// The annexes are written in capitals.
fn calm(text: &str) -> String {
    let shouted = !text.chars().any(char::is_lowercase);
    let text = if shouted { capital(&text.to_lowercase()) } else { text.to_owned() };
    text.replace("inteligencia artificial a través de internet", "inteligencia artificial")
        .replace("Total personas", "Personas")
        .replace("Total nacional", "Todo el país")
}

fn figure(item: Figure, at: At) -> Draft {
    let place = calm(&item.geography.label);
    let sha = item.source_sha256;
    let cell = format!("{}!{}", item.source_locator.worksheet, item.source_locator.cell);
    let source = format!("dane:{}", item.study_id);
    let mut locator =
        Locator::new(source, &format!("sha256:{sha}"), at, &cell).url(item.source_url);
    locator.content_sha256 = Some(sha);
    let range = item.confidence_interval;
    let end = |pick: fn(&Interval) -> Option<Decimal>| range.as_ref().and_then(pick);
    // The same figure is published for more than one place, which keeps them apart.
    let label = format!("{}, {}", calm(&item.label), place.to_lowercase());
    let mut draft = Draft::new(Kind::Indicator, &label, locator)
        .facts([
            Fact::number("value", "Porcentaje", item.value, "%"),
            Fact::number("year", "Año", item.period.parse::<i32>().ok(), ""),
            Fact::text("population", "De quiénes", Some(calm(&item.population))),
            Fact::text("geography", "Dónde", Some(&place)),
            Fact::number("lower", "Al menos", end(|range| range.lower), "%"),
            Fact::number("upper", "Como mucho", end(|range| range.upper), "%"),
            Fact::text("indicator_id", "Código de la cifra", Some(&item.indicator_id)),
        ])
        .limits(["Es una estimación de una encuesta, no un conteo."]);
    draft.period = Some(item.period);
    draft
}

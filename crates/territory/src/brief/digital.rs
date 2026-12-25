//! What published surveys say about internet at home and about people who already use artificial
//! intelligence. Twelve reviewed figures; the text someone typed only decides whether this
//! context is offered, never what is estimated.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;
use traza_kit::{Error, Result, canon, choice, text::words};

use crate::estimates::{self, REGISTRY};

pub const VERSION: &str = "survey-briefs/1";
const MAX_ITEMS: usize = 20;
/// Words that call for this context.
const TERMS: [&str; 10] = [
    "digital",
    "internet",
    "conectividad",
    "connectivity",
    "acceso",
    "access",
    "inteligencia",
    "artificial",
    "ai",
    "ia",
];

const VAGUE: [&str; 2] = ["acceso", "access"];

/// Limits and open questions of the brief. Their text is part of its digest.
const LIMITS: [&str; 7] = [
    "Fixed published context, not an answer to arbitrary discovery text.",
    "ECV 2025 households and ENTIC 2024 AI users have different years and denominators.",
    "No cross-survey subtraction, ratio, trend, population join or geographic crosswalk.",
    "Within-section domains are displayed separately, not summed or significance-tested.",
    "AI activities are not an exclusive partition; their percentages must not be added.",
    "No demand, willingness-to-pay, causal effect, lead score or individual inference.",
    "Only these selected published cells are covered, not entire studies or sources.",
];
const UNANSWERED: [&str; 4] = [
    "What share of all people or all internet users uses AI?",
    "How many prospective customers or paying customers are there?",
    "What is the estimate for a specific department, municipality or company?",
    "Did access or AI use grow between 2024 and 2025?",
];

choice! {
    /// How much of the reviewed context the installation has.
    pub enum Status {
        NoMatch = "no_matching_brief" => "Ninguna encuesta revisada habla de eso",
        Published = "published_context" => "Cifras publicadas",
        Partial = "partial_context" => "Faltan algunas cifras",
        Absent = "not_materialized" => "Cifras no disponibles",
    }
}

struct Topic {
    id: &'static str,
    question: &'static str,
    study: &'static str,
    family: &'static str,
    period: &'static str,
    population: &'static str,
    prefix: &'static str,
    cells: &'static [&'static str],
}

const TOPICS: [Topic; 2] = [
    Topic {
        id: "household-internet-access",
        question: "¿Qué porcentaje de hogares tenía acceso a internet en 2025?",
        study: "905",
        family: "ECV",
        period: "2025",
        population: "Hogares",
        prefix: "dane-ecv-2025-internet-",
        cells: &["bv16", "bv17", "bv18"],
    },
    Topic {
        id: "activities-among-ai-users",
        question: "Entre las personas de 5 años y más que usaron IA por internet en 2024, \
                   ¿qué actividades realizaron?",
        study: "909",
        family: "ENTIC Hogares",
        period: "2024",
        population: "TOTAL PERSONAS DE 5 Y MÁS AÑOS QUE USARON HERRAMIENTAS DE INTELIGENCIA \
                     ARTIFICIAL A TRAVÉS DE INTERNET",
        prefix: "dane-entic-2024-ai-activity-",
        cells: &["j16", "p16", "v16", "j19", "p19", "v19", "j22", "p22", "v22"],
    },
];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DigitalBrief {
    pub version: String,
    pub brief_id: String,
    pub title: String,
    pub question: String,
    /// What the person typed. It finds the context and changes nothing in it.
    pub query: String,
    pub query_role: String,
    pub family: String,
    pub status: Status,
    /// The published rows, complete.
    pub items: Vec<Value>,
    pub total: usize,
    pub truncated: bool,
    pub limit: usize,
    pub sections: Vec<Section>,
    pub comparisons: Vec<Value>,
    pub limitations: Vec<String>,
    pub unanswered_questions: Vec<String>,
    pub registry_revision: String,
    pub source_revisions: BTreeMap<String, String>,
    pub result_hash: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Section {
    pub section_id: String,
    pub question: String,
    pub study_id: String,
    pub family: String,
    pub period: String,
    pub population: String,
    pub unit: String,
    pub expected_count: usize,
    pub available_count: usize,
    pub missing_indicator_ids: Vec<String>,
    pub indicator_ids: Vec<String>,
}

/// The words typed, when they fit.
fn typed(query: &str, family: &str, limit: usize) -> Result<Vec<String>> {
    let typed = words(query);
    let long = query.chars().count() > 120 || family.chars().count() > 80 || typed.len() > 16;
    if long || !(1..=MAX_ITEMS).contains(&limit) {
        return Err(Error::invalid(
            "SURVEY_BRIEF_BOUNDS",
            "Escribe hasta 16 palabras y pide hasta 20 cifras.",
        ));
    }
    Ok(typed)
}

/// The context for any search. A search for nothing gets it too.
pub fn build(query: &str, family: &str, limit: usize) -> Result<DigitalBrief> {
    let typed = typed(query, family, limit)?;
    let called = query.trim().is_empty() || typed.iter().any(|word| TERMS.contains(&&**word));
    compose(query, family, limit, called)
}

/// The context for the product or service of a case. `acceso` is not enough here, because access
/// control has nothing to do with internet at home.
pub fn around(query: &str, family: &str) -> Result<DigitalBrief> {
    let typed = typed(query, family, MAX_ITEMS)?;
    let called = typed.iter().any(|word| TERMS.contains(&&**word) && !VAGUE.contains(&&**word));
    compose(query, family, MAX_ITEMS, called)
}

fn compose(query: &str, family: &str, limit: usize, called: bool) -> Result<DigitalBrief> {
    let topics =
        TOPICS.iter().filter(|topic| called && (family.is_empty() || family == topic.family));
    let mut items = Vec::new();
    let mut sections = Vec::new();
    for topic in topics {
        let mut section = topic.section();
        for cell in topic.cells {
            let id = format!("{}{cell}", topic.prefix);
            match estimates::get(&id) {
                Some(row) => {
                    if items.len() < limit {
                        section.indicator_ids.push(id);
                    }
                    items.push(serde_json::from_str(row.text)?);
                    section.available_count += 1;
                }
                None => section.missing_indicator_ids.push(id),
            }
        }
        sections.push(section);
    }
    let total = items.len();
    let status = match () {
        () if sections.is_empty() => Status::NoMatch,
        () if items.is_empty() => Status::Absent,
        () if sections.iter().any(|section| !section.missing_indicator_ids.is_empty()) => {
            Status::Partial
        }
        () => Status::Published,
    };
    items.truncate(limit);
    let owned = |texts: &[&str]| texts.iter().map(ToString::to_string).collect();
    let brief = DigitalBrief {
        version: VERSION.into(),
        brief_id: "digital-access-ai-use/1".into(),
        title: "Acceso digital y actividades entre usuarios de IA".into(),
        question: "¿Qué contexto publicado tenemos sobre acceso de hogares a internet y, \
                   por separado, actividades de quienes ya usan IA?"
            .into(),
        query: query.into(),
        query_role: "discovery_only".into(),
        family: family.into(),
        status,
        truncated: total > limit,
        total,
        limit,
        items,
        comparisons: Vec::new(),
        limitations: owned(&LIMITS),
        unanswered_questions: owned(&UNANSWERED),
        registry_revision: REGISTRY.into(),
        source_revisions: if sections.is_empty() {
            BTreeMap::new()
        } else {
            serde_json::from_value(estimates::revisions())?
        },
        sections,
        result_hash: String::new(),
    };
    let (sealed, _) = canon::seal(serde_json::to_value(brief)?, "result_hash");
    Ok(serde_json::from_value(sealed)?)
}

impl Topic {
    fn section(&self) -> Section {
        Section {
            section_id: self.id.into(),
            question: self.question.into(),
            study_id: self.study.into(),
            family: self.family.into(),
            period: self.period.into(),
            population: self.population.into(),
            unit: "percent".into(),
            expected_count: self.cells.len(),
            available_count: 0,
            missing_indicator_ids: Vec::new(),
            indicator_ids: Vec::new(),
        }
    }
}

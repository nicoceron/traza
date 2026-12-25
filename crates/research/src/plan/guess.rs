//! What a question seems to name. It only fills in the form of the plan, where a person sees it,
//! changes it and approves it.

use std::sync::LazyLock;

use regex::Regex;
use traza_cases::buyer::Phase;
use traza_kit::text::fold;
use traza_territory::places;

use super::{input::YEARS, named};

#[derive(Debug, Default, PartialEq)]
pub struct Guess {
    /// Name or number of a company.
    pub company: Option<String>,
    /// Codes of up to two departments, in the order of the question.
    pub departments: Vec<&'static str>,
    pub year: Option<i32>,
    pub term: Option<String>,
    pub stages: Vec<Phase>,
}

pub(super) fn rule(pattern: &str) -> Regex {
    Regex::new(pattern).expect("a reviewed pattern")
}

static QUOTED: LazyLock<Regex> = LazyLock::new(|| rule("[«\"“]([^«»\"“”]{3,80})[»\"”]"));
static YEAR: LazyLock<Regex> = LazyLock::new(|| rule(r"\b20\d{2}\b"));
/// The thing that is bought: what follows a verb or a noun of buying.
static BOUGHT: LazyLock<Regex> = LazyLock::new(|| {
    rule(
        r"\b(?:compr(?:a|an|o|aron|ar|ara|aran|ado)|contrat(?:a|an|aron|ar)|(?:compras?|contratos?|licitaciones|licitacion|procesos?|planes)(?: publicas?| publicos?| de compra)? (?:de|para))(?: (?:de|la|el|los|las|mas|servicios? de|suministro de))* ([a-z0-9ñ ]+)",
    )
});

/// Words that end a phrase, or that never are a product.
const STOPS: [&str; 41] = [
    "en",
    "por",
    "para",
    "que",
    "con",
    "entre",
    "y",
    "o",
    "a",
    "al",
    "del",
    "desde",
    "hasta",
    "durante",
    "se",
    "su",
    "sus",
    "mas",
    "menos",
    "este",
    "esta",
    "hay",
    "han",
    "ha",
    "es",
    "son",
    "fue",
    "publicas",
    "publicos",
    "publica",
    "publico",
    "estado",
    "entidades",
    "entidad",
    "empresa",
    "empresas",
    "obra",
    "gobierno",
    "alcaldias",
    "colombia",
    "cuanto",
];
pub fn from(question: &str) -> Guess {
    let company = named::company(question);
    // The words of the company are not a product nor a place.
    let rest =
        company.as_deref().map_or_else(|| question.to_owned(), |name| question.replace(name, " "));
    let plain = traza_kit::text::words(&rest).join(" ");
    let quoted = QUOTED.captures(&rest).map(|found| found[1].trim().to_owned());
    Guess {
        departments: departments(&plain),
        year: YEAR
            .find_iter(&plain)
            .filter_map(|found| found.as_str().parse().ok())
            .find(|year| YEARS.contains(year)),
        term: quoted.or_else(|| bought(&rest, &plain)),
        stages: stages(&plain),
        company,
    }
}

fn departments(plain: &str) -> Vec<&'static str> {
    let padded = format!(" {plain} ");
    let mut found: Vec<(usize, &'static str)> = places::departments()
        .filter_map(|place| {
            let name = match place.code {
                "11" => "bogota".to_owned(),
                "76" => "valle".to_owned(),
                "88" => "san andres".to_owned(),
                "54" => "norte de santander".to_owned(),
                _ => traza_kit::text::words(&place.name).join(" "),
            };
            Some((padded.find(&format!(" {name} "))?, place.code))
        })
        .collect();
    // «Norte de Santander» also contains the name of another department.
    if found.iter().any(|(_, code)| *code == "54") {
        let twice = padded.matches(" santander ").count() > 1;
        found.retain(|(_, code)| *code != "68" || twice);
    }
    found.sort_unstable();
    found.into_iter().map(|(_, code)| code).take(2).collect()
}

/// The product as it was written, with its accents.
fn bought(question: &str, plain: &str) -> Option<String> {
    let phrase = BOUGHT.captures(plain)?.get(1)?.as_str();
    let words: Vec<&str> = phrase
        .split(' ')
        .take_while(|word| !STOPS.contains(word) && !word.chars().all(|c| c.is_ascii_digit()))
        .take(4)
        .collect();
    let mut words = words.as_slice();
    while let [rest @ .., "de" | "la" | "el" | "los" | "las"] = words {
        words = rest;
    }
    let first = words.first()?;
    if words.join(" ").chars().count() < 3 || places::departments().any(|p| fold(&p.name) == *first)
    {
        return None;
    }
    let written: Vec<&str> =
        question.split(|c: char| !c.is_alphanumeric()).filter(|word| !word.is_empty()).collect();
    let at = written
        .windows(words.len())
        .find(|window| window.iter().zip(words).all(|(written, plain)| fold(written) == *plain));
    at.map(|window| window.join(" "))
}

/// The phases it names. Without one, all of them are worth a look.
fn stages(plain: &str) -> Vec<Phase> {
    let named = |words: &[&str]| words.iter().any(|word| plain.contains(word));
    let found: Vec<Phase> = [
        (Phase::Plans, named(&["plan de compra", "planes de compra", "plan anual", "planea"])),
        (Phase::Processes, named(&["proceso", "licitac", "convocatoria"])),
        (Phase::Contracts, named(&["contrato"])),
    ]
    .into_iter()
    .filter_map(|(phase, named)| named.then_some(phase))
    .collect();
    if found.is_empty() { Phase::ALL.to_vec() } else { found }
}

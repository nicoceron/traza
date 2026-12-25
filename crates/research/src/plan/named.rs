//! The company that a question names: by its number, with its legal form, or by a name that
//! stands out in a question about one company.

use std::sync::LazyLock;

use regex::Regex;
use traza_kit::{
    nit,
    text::{fold, words},
};
use traza_market::contracts::is_company;
use traza_territory::places;

use super::guess::rule;

static NUMBER: LazyLock<Regex> =
    LazyLock::new(|| rule(r"\b[89]\d{2}[. ]?\d{3}[. ]?\d{3}(?:[ -]?\d)?\b"));
static FORM: LazyLock<Regex> = LazyLock::new(|| {
    rule(
        r"(?i)(?:\bS\.?\s?A\.?\s?S\b\.?|\bLTDA\b\.?|\bS\.\s?A\.|\bS\.?C\.?A\b\.?|\bE\.?S\.?P\b\.?|\bE\.U\.)",
    )
});
/// A question about one company, which may name it without its legal form.
static ABOUT_ONE: LazyLock<Regex> = LazyLock::new(|| {
    rule(
        r"\b(empresa|compania|proveedor|contraparte|sociedad|sancion|multa|inhabilit|lista|confia|quien es|vend\w+ (algo )?al (estado|gobierno)|le (compr|vend|contrat)\w+)",
    )
});
/// Names of the State and of its lists, which a question gives next to the company.
static PUBLIC: LazyLock<Regex> = LazyLock::new(|| {
    rule(
        r"^(alcaldia|banco mundial|clinton|colombia|contraloria|dian|estado|estados unidos|europa|gobernacion|gobierno|hospital|icbf|instituto|ministerio|nit|ofac|onu|policia|procuraduria|rues|rut|secop|secretaria|sena|superintendencia)\b",
    )
});
/// Words that begin a question and are not a name.
static OPENING: LazyLock<Regex> = LazyLock::new(|| {
    rule(
        r"^(al?|aparece|busca|como|con|cual(es)?|cuando|cuantos?|de|dime|donde|en|es|esta|existe|ha|hay|le|para|podemos|puedo|que|quien(es)?|quiero|revisa|se|si|son|tiene|verifica)$",
    )
});
/// Words that come before the name of a company, or that stand for many of them.
static ARTICLE: LazyLock<Regex> = LazyLock::new(|| {
    rule(
        "^(la|el|las|los|empresas?|companias?|sociedad(es)?|proveedor(es)?|contrapartes?|contratistas?|cooperativas?|entidad(es)?)$",
    )
});
/// Verbs right after the name, in a question written without capitals.
static VERB: LazyLock<Regex> = LazyLock::new(|| rule("^(esta|aparece|figura|tiene|es|fue|ha)$"));
/// Words inside a name that are not capitalized.
static JOIN: LazyLock<Regex> = LazyLock::new(|| rule("^(de|del|la|las|los|el|y|e|&)$"));

pub fn company(question: &str) -> Option<String> {
    let number = NUMBER
        .find_iter(question)
        .find(|found| nit::parse(found.as_str()).is_some_and(|nit| is_company(&nit.base)));
    if let Some(number) = number {
        return Some(number.as_str().to_owned());
    }
    if let Some(form) = FORM.find(question) {
        return with_form(question, form.start(), form.end());
    }
    if !ABOUT_ONE.is_match(&words(question).join(" ")) {
        return None;
    }
    let mixed = question.contains(char::is_lowercase);
    capitalized(question).filter(|_| mixed).or_else(|| before_verb(question))
}

fn with_form(question: &str, from: usize, to: usize) -> Option<String> {
    let before: Vec<(usize, &str)> = question[..from]
        .split_whitespace()
        .map(|word| (word.as_ptr() as usize - question.as_ptr() as usize, word))
        .collect();
    let mut start = from;
    for (at, word) in before.iter().rev().take(8) {
        let first = word.trim_start_matches(['(', '«', '"', '¿']).chars().next()?;
        if first.is_uppercase() || first.is_ascii_digit() {
            start = *at;
        } else if !JOIN.is_match(&word.to_lowercase()) {
            break;
        }
    }
    let name = question[start..to].trim_matches(['(', '«', '"', '¿', ' ']);
    (name.split_whitespace().count() > 1 && name.chars().count() <= 120).then(|| name.to_owned())
}

/// The longest run of words with capitals.
fn capitalized(question: &str) -> Option<String> {
    let mut names: Vec<Vec<&str>> = vec![Vec::new()];
    let all: Vec<&str> = question.split_whitespace().collect();
    // Every question begins with a capital. Its first word is a name when something follows it
    // that goes on with one, or a verb.
    let begins = all.get(1).map(|word| bare(word)).is_some_and(|next| {
        let plain = fold(next);
        next.starts_with(char::is_uppercase) || JOIN.is_match(&plain) || VERB.is_match(&plain)
    });
    for (at, word) in all.into_iter().enumerate() {
        let clean = bare(word);
        let plain = fold(clean);
        let opens =
            at < 2 && (OPENING.is_match(&plain) || ARTICLE.is_match(&plain)) || at == 0 && !begins;
        let going = names.last().is_some_and(|name| !name.is_empty());
        let capital = clean.starts_with(char::is_uppercase) && !opens;
        if capital || (going && JOIN.is_match(&plain)) {
            names.last_mut()?.push(clean);
        } else {
            names.push(Vec::new());
        }
        if word.ends_with([',', ';', '?', ':', ')']) {
            names.push(Vec::new());
        }
    }
    let whole = |mut name: Vec<&str>| {
        while name.last().is_some_and(|last| JOIN.is_match(&fold(last))) {
            name.pop();
        }
        name.join(" ")
    };
    let names = names.into_iter().map(whole).filter(|name| may_be(name));
    names.max_by_key(|name| name.split(' ').count())
}

/// The first words of a question that says what the company is or has.
fn before_verb(question: &str) -> Option<String> {
    let all: Vec<&str> = question.split_whitespace().map(bare).collect();
    let verb = all.iter().position(|word| VERB.is_match(&fold(word)))?;
    let from = all[..verb].iter().position(|word| !ARTICLE.is_match(&fold(word)))?;
    let name = &all[from..verb];
    let named = name.len() <= 8 && !OPENING.is_match(&fold(name.first()?));
    Some(name.join(" ")).filter(|name| named && may_be(name))
}

fn bare(word: &str) -> &str {
    word.trim_matches(|letter: char| !letter.is_alphanumeric() && letter != '&')
}

/// Whether some words may be the name of a company, and not a place nor part of the State.
fn may_be(name: &str) -> bool {
    let plain = words(name).join(" ");
    let is = |place: &&places::Place| words(&place.name).join(" ").starts_with(&plain);
    let place = places::find(name, 1).iter().any(is);
    (3..=120).contains(&name.chars().count()) && !PUBLIC.is_match(&plain) && !place
}

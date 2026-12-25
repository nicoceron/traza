//! Nothing in an answer goes beyond the records that it cites. Every sentence is compared with
//! them before anybody reads it: its figures, its dates, its names and what it dares to say.

use std::{collections::HashSet, sync::LazyLock};

use regex::Regex;
use rust_decimal::Decimal;
use traza_kit::text::{fold, words};

use super::{
    Kind,
    desk::{Desk, Record},
    say::Sentence,
};
use crate::{
    observe::{self, Draft},
    verify::{Said, number, rule},
    words::source,
};

/// Letters of the longest sentence.
const LONGEST: usize = 700;

static QUOTED: LazyLock<Regex> = LazyLock::new(|| rule("«([^«»]+)»"));
static ADDRESS: LazyLock<Regex> = LazyLock::new(|| rule(r"(?i)https?://|www\.|[<>]|\[[^\]]*\]\("));
/// `900.123.456-8`, `900123456-8` and any other long number, which names somebody or something.
static NUMBER_OF: LazyLock<Regex> = LazyLock::new(|| {
    rule(r"\b\d{1,3}(?:\.\d{3}){2,3}-\d\b|\b[89]\d\d(?:\.\d{3}){2}\b|\b\d{8,}(?:-\d)?\b")
});
/// Letters and figures together, such as `CO1.PCCNTR.99010018`.
static CODE: LazyLock<Regex> =
    LazyLock::new(|| rule(r"(?i)[a-z\d][a-z\d._/-]*(?:[a-z][._/-]?\d|\d[._/-]?[a-z])[a-z\d._/-]*"));
static ISO: LazyLock<Regex> = LazyLock::new(|| rule(r"\b(\d{4})-(\d{2})-(\d{2})\b"));
const MONTH: &str = "(ene|feb|mar|abr|may|jun|jul|ago|sep|set|oct|nov|dic)[a-z]*";
static DAY: LazyLock<Regex> = LazyLock::new(|| {
    rule(&format!(
        r"(?i)\b(\d{{1,2}})(?:\.?º)?\s+(?:de\s+)?{MONTH}\.?(?:\s+(?:de\s+|del\s+)?(\d{{4}}))?\b"
    ))
});
static MONTH_OF: LazyLock<Regex> =
    LazyLock::new(|| rule(&format!(r"(?i)\b{MONTH}\.?\s+(?:de\s+|del\s+)?(\d{{4}})\b")));
static YEAR: LazyLock<Regex> = LazyLock::new(|| rule(r"\b(19[5-9]\d|20\d{2})\b"));
static FIGURE: LazyLock<Regex> = LazyLock::new(|| {
    rule(r"(?i)(-?\d[\d.,]*)(?:\s*(mil\s+millones|millones|millón|billones|billón|mil)\b)?")
});
/// Words that decide what only a judge or an authority decides.
static VERDICT: LazyLock<Regex> = LazyLock::new(|| {
    rule(
        r"\b(culpab\w*|culpable\w*|delit\w*|delinc\w*|corrup\w*|fraud\w*|soborn\w*|ilegal\w*|ilicit\w*|lavado de activos|testaferr\w*|estaf\w*|crimin\w*)\b",
    )
});
/// Words that decide for whoever asks.
static ADVICE: LazyLock<Regex> =
    LazyLock::new(|| rule(r"\b(recomiend\w*|recomendam\w*|conviene|aconsej\w*)\b"));
/// Words that say that something may not be so.
static HEDGE: LazyLock<Regex> = LazyLock::new(|| {
    rule(
        r"\b(podri\w+|puede|pueden|parec\w+|posibl\w+|probabl\w+|coincid\w+|quiza\w*|tal vez|sugier\w+|por revisar|se parec\w+|hay que revisar|falta revisar|no se sabe)\b",
    )
});
/// Numbers in words. «Un» and «una» are left out, because they also mean something else.
const COUNTED: [(&str, u32); 27] = [
    ("dos", 2),
    ("tres", 3),
    ("cuatro", 4),
    ("cinco", 5),
    ("seis", 6),
    ("siete", 7),
    ("ocho", 8),
    ("nueve", 9),
    ("diez", 10),
    ("once", 11),
    ("doce", 12),
    ("trece", 13),
    ("catorce", 14),
    ("quince", 15),
    ("dieciseis", 16),
    ("diecisiete", 17),
    ("dieciocho", 18),
    ("diecinueve", 19),
    ("veinte", 20),
    ("treinta", 30),
    ("cuarenta", 40),
    ("cincuenta", 50),
    ("sesenta", 60),
    ("setenta", 70),
    ("ochenta", 80),
    ("noventa", 90),
    ("cien", 100),
];
/// Names that any answer about the State may use.
const COMMON: &str = "Colombia Estado SECOP II DANE NIT Traza Bogotá D.C. DIAN RUES \
    Supersociedades Superintendencia Sociedades OFAC ONU Unión Europea Banco Mundial BID EE.UU. \
    Estados Unidos Clinton UNSPSC CIIU PIB IVA COP USD SAS S.A.S. SA LTDA ESE ESP DIVIPOLA \
    Contraloría Procuraduría Encuesta Nacional Calidad Vida Registro Único Tributario \
    enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre";
static ALWAYS: LazyLock<HashSet<String>> = LazyLock::new(|| words(COMMON).into_iter().collect());

/// What an answer may say without a record: what the person already said.
pub struct Asked {
    words: HashSet<String>,
    years: HashSet<String>,
    /// Long numbers, without dots or dashes.
    numbers: HashSet<String>,
    text: String,
}

fn digits(text: &str) -> String {
    text.chars().filter(char::is_ascii_digit).collect()
}

/// A number that names somebody, without its check digit.
fn base(written: &str) -> String {
    digits(written.split('-').next().unwrap_or(written))
}

impl Asked {
    pub fn new(question: &str) -> Self {
        let all = |pattern: &Regex, clean: fn(&str) -> String| {
            pattern.find_iter(question).map(|found| clean(found.as_str())).collect()
        };
        Self {
            words: words(question).into_iter().collect(),
            years: all(&YEAR, str::to_owned),
            numbers: all(&NUMBER_OF, base),
            text: fold(question),
        }
    }
}

/// Everything that some records say, in the forms in which a sentence may repeat it.
struct Known<'a> {
    said: Said<'a>,
    /// The words of every text.
    words: HashSet<String>,
    /// Every text, without accents or capitals.
    text: String,
    /// `2025-03-14`
    dates: HashSet<String>,
    years: HashSet<String>,
    numbers: HashSet<String>,
    count: usize,
}

impl<'a> Known<'a> {
    fn of(records: &[&'a Record]) -> Self {
        let drafts = records.iter().map(|record| &record.found.draft);
        let mut said = Said::of(drafts.clone());
        let mut text = String::new();
        for draft in drafts.clone() {
            text.push_str(&spelled(draft));
        }
        let mut dates = said.dates.clone();
        dates.extend(dates_of(&text).into_iter().filter(|date| date.len() == 10));
        for found in FIGURE.captures_iter(&text) {
            said.numbers.extend(number(&found[1]).map(|(value, _)| value * scale(found.get(2))));
        }
        said.numbers.extend(drafts.flat_map(|draft| {
            draft.facts.iter().filter_map(|fact| fact.value.as_ref()?.parse::<Decimal>().ok())
        }));
        let mut years: HashSet<String> =
            YEAR.find_iter(&text).map(|found| found.as_str().to_owned()).collect();
        years.extend(dates.iter().map(|date| date[..4].to_owned()));
        years.extend(said.numbers.iter().map(|number| number.normalize().to_string()));
        Self {
            words: words(&text).into_iter().collect(),
            numbers: NUMBER_OF.find_iter(&text).map(|found| base(found.as_str())).collect(),
            text: fold(&text),
            count: records.len(),
            said,
            dates,
            years,
        }
    }

    fn names(&self, word: &str, asked: &Asked) -> bool {
        let has = |all: &HashSet<String>| all.contains(word);
        has(&self.words) || has(&asked.words) || has(&ALWAYS)
    }
}

/// Every text of a record and the name of its source, one after another.
fn spelled(draft: &Draft) -> String {
    let mut texts = vec![draft.label.clone(), draft.kind.label().into()];
    texts.push(source(&draft.locator.source_id).0);
    texts.extend(draft.period.clone());
    texts.extend(draft.geography.iter().map(|place| place.name.clone()));
    texts.extend(draft.entity.iter().flat_map(|entity| {
        [Some(entity.label.clone()), entity.identifier.clone()].into_iter().flatten()
    }));
    for fact in &draft.facts {
        texts.push(fact.label.clone());
        let written = crate::words::value(fact);
        if fact.kind != observe::FactKind::Number {
            texts.extend(fact.value.clone());
        }
        texts.extend(written);
    }
    texts.extend(draft.limitations.iter().cloned());
    texts.join(" \n") + " \n"
}

fn month(name: &str) -> Option<u32> {
    let start: String = fold(name).chars().take(3).collect();
    let all = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
    let at = all.iter().position(|one| *one == if start == "set" { "sep" } else { &start })?;
    Some(at as u32 + 1)
}

/// Dates of a text, as much of each as it says: `2025-03-14`, `2025-03` or `-03-14`.
fn dates_of(text: &str) -> Vec<String> {
    let mut found: Vec<String> = ISO.find_iter(text).map(|date| date.as_str().to_owned()).collect();
    for date in DAY.captures_iter(text) {
        let (Some(month), Ok(day)) = (month(&date[2]), date[1].parse::<u32>()) else { continue };
        let year = date.get(3).map_or("", |year| year.as_str());
        found.push(format!("{year}-{month:02}-{day:02}"));
    }
    let rest = DAY.replace_all(text, " ");
    for date in MONTH_OF.captures_iter(&rest) {
        found.extend(month(&date[1]).map(|month| format!("{}-{month:02}", &date[2])));
    }
    found
}

fn scale(word: Option<regex::Match>) -> Decimal {
    let Some(word) = word else { return Decimal::ONE };
    let word = fold(word.as_str());
    Decimal::from(if word.starts_with("mil ") {
        1_000_000_000_i64
    } else if word.starts_with("millon") {
        1_000_000
    } else if word.starts_with("billon") {
        1_000_000_000_000
    } else {
        1_000
    })
}

/// Why a sentence cannot stay, in words that help to correct it.
type Fault = String;

/// Whether the records that a sentence cites say everything that it says.
pub fn sentence(desk: &Desk, asked: &Asked, sentence: &Sentence) -> Result<(), Fault> {
    let text = sentence.texto.trim();
    let mut cited = Vec::new();
    for id in &sentence.registros {
        cited.push(desk.get(id).ok_or_else(|| format!("no existe el registro {id}"))?);
    }
    let kind = sentence.clase.kind();
    if cited.is_empty() && kind != Kind::Limit {
        return Err("no cita ningún registro".into());
    }
    if text.chars().count() > LONGEST {
        return Err("es demasiado larga".into());
    }
    if ADDRESS.is_match(text) {
        return Err("tiene una dirección o código".into());
    }
    let known = Known::of(&cited);
    let own = quoted(text, &known)?;
    if let Some(word) = VERDICT.find(&fold(&own)) {
        return Err(format!("«{}» es algo que solo decide una autoridad", word.as_str()));
    }
    if let Some(word) = ADVICE.find(&fold(&own)) {
        return Err(format!("«{}» decide por la persona que pregunta", word.as_str()));
    }
    let matches = cited.iter().any(|record| record.kind == observe::Kind::ListRecord);
    if (kind == Kind::Inference || matches) && !HEDGE.is_match(&fold(&own)) {
        return Err(if matches {
            "un registro de una lista es solo una coincidencia por revisar, y la frase lo da por \
             cierto"
                .into()
        } else {
            "es una interpretación y la frase la da por cierta".into()
        });
    }
    figures(&own, &known, asked)?;
    names(&own, &known, asked)
}

/// The words of a sentence that are its own. What it quotes has to be in a record as it is.
fn quoted(text: &str, known: &Known) -> Result<String, Fault> {
    let flat = |text: &str| words(text).join(" ");
    let all = flat(&known.text);
    for found in QUOTED.captures_iter(text) {
        let inside = flat(&found[1]);
        if inside.is_empty() || !all.contains(&inside) {
            return Err(format!("ningún registro citado dice «{}»", &found[1]));
        }
    }
    Ok(QUOTED.replace_all(text, " «» ").into_owned())
}

/// Takes out of a text what a pattern finds, after looking at each thing.
fn take(
    text: &mut String,
    pattern: &Regex,
    mut look: impl FnMut(&str) -> Result<(), Fault>,
) -> Result<(), Fault> {
    for found in pattern.find_iter(text) {
        look(found.as_str())?;
    }
    *text = pattern.replace_all(text, " ").into_owned();
    Ok(())
}

fn figures(own: &str, known: &Known, asked: &Asked) -> Result<(), Fault> {
    let mut rest = own.to_owned();
    let unknown = |what: &str| Err(format!("ningún registro citado dice {what}"));
    take(&mut rest, &NUMBER_OF, |written| {
        let base = base(written);
        // Pesos are written with the same dots as a NIT.
        let amount = number(written).is_some_and(|value| known.said.has(value, Decimal::ONE));
        let named = known.numbers.contains(&base) || asked.numbers.contains(&base);
        if amount || named { Ok(()) } else { unknown(written) }
    })?;
    take(&mut rest, &CODE, |code| {
        let code = fold(code.trim_end_matches(['.', '-', '/']));
        if known.text.contains(&code) || asked.text.contains(&code) {
            Ok(())
        } else {
            unknown(&code)
        }
    })?;
    for date in dates_of(&rest) {
        let same = |known: &String| known.starts_with(&date) || known.ends_with(&date);
        if !known.dates.iter().any(same) {
            return unknown(&format!("la fecha {}", date.trim_start_matches('-')));
        }
    }
    for pattern in [&*ISO, &*DAY, &*MONTH_OF] {
        rest = pattern.replace_all(&rest, " ").into_owned();
    }
    take(&mut rest, &YEAR, |year| {
        let said = known.years.contains(year) || asked.years.contains(year);
        if said { Ok(()) } else { unknown(year) }
    })?;
    for found in FIGURE.captures_iter(&rest) {
        let value = number(&found[1]).ok_or_else(|| format!("«{}» no es un número", &found[1]))?;
        let counted = found.get(2).is_none() && value.0 == Decimal::from(known.count);
        if !counted && !known.said.has(value, scale(found.get(2))) {
            return unknown(found[0].trim());
        }
    }
    for word in words(&rest) {
        let Some((_, value)) = COUNTED.iter().find(|(name, _)| *name == word) else { continue };
        let said = known.words.contains(&word) || *value as usize == known.count;
        if !said && !known.said.has((Decimal::from(*value), 0), Decimal::ONE) {
            return unknown(&format!("«{word}»"));
        }
    }
    Ok(())
}

/// A word with a capital that does not begin a sentence is the name of something.
fn names(own: &str, known: &Known, asked: &Asked) -> Result<(), Fault> {
    let mut begins = true;
    for word in own.split_whitespace() {
        let bare = word.trim_matches(|c: char| !c.is_alphanumeric());
        if bare.is_empty() {
            begins |= word.contains(['«', '(']);
            continue;
        }
        let named = bare.starts_with(char::is_uppercase) && !begins;
        let unknown = words(bare).into_iter().find(|part| !known.names(part, asked));
        if named && unknown.is_some() {
            return Err(format!("ningún registro citado nombra «{bare}»"));
        }
        begins = word.ends_with(['.', ':', '?', '!']) && bare.chars().count() > 3;
    }
    Ok(())
}

/// What may be said without a cite: only what the records that were read, or the question,
/// support.
pub fn loose(desk: &Desk, asked: &Asked, texts: Vec<String>) -> Vec<String> {
    let all: Vec<&Record> = desk.all().iter().collect();
    let known = Known { count: usize::MAX, ..Known::of(&all) };
    let holds = |text: &str| {
        let own = quoted(text, &known)?;
        figures(&own, &known, asked)?;
        names(&own, &known, asked)
    };
    let kept = texts.into_iter().map(|text| text.trim().to_owned()).filter(|text| {
        let short = (1..=LONGEST).contains(&text.chars().count());
        let own = fold(text);
        let plain = !ADDRESS.is_match(text) && !VERDICT.is_match(&own) && !ADVICE.is_match(&own);
        short && plain && holds(text).is_ok()
    });
    kept.collect()
}

//! Decides what one row of a table is.
//!
//! A title is read the way a person reads it: the subject comes first, then how it is broken down
//! ("por departamento") and where it happens ("en el municipio de Cota"). Those last two say
//! little about what a row is.

use traza_kit::text::fold;

use crate::{
    column::{Meaning, Sure},
    model::{Cue, Model, Record, Role, Topic, Weight},
    source::Table,
    words::{Word, is_joiner},
};

/// What a source says about itself before anyone looks inside.
pub struct Cover<'a> {
    pub id: &'a str,
    pub name: &'a str,
    pub about: &'a str,
    pub publisher: &'a str,
    pub category: &'a str,
    pub tags: &'a [String],
}

impl<'a> From<&'a Table> for Cover<'a> {
    fn from(table: &'a Table) -> Self {
        Self {
            id: &table.id,
            name: &table.name,
            about: &table.about,
            publisher: &table.publisher,
            category: table.category.as_deref().unwrap_or_default(),
            tags: &table.tags,
        }
    }
}

/// Words that open a title without saying what the table is about.
const OPENING: &[&str] = &[
    "registro",
    "listado",
    "lista",
    "relacion",
    "base",
    "dato",
    "consolidado",
    "informacion",
    "reporte",
    "informe",
    "numero",
    "cantidad",
    "total",
    "resultado",
    "historico",
    "cuadro",
    "tabla",
    "matriz",
    "consulta",
    "detalle",
    "dataset",
    "conjunto",
    "seguimiento",
    "anual",
    "mensual",
    "nuevo",
    "general",
    "microdato",
    "actualizado",
];

/// What follows says how the table is broken down.
const BROKEN_DOWN: &[&str] = &[
    "por",
    "segun",
    "discriminado",
    "discriminada",
    "discriminados",
    "discriminadas",
    "desagregado",
    "desagregada",
    "desagregados",
    "desagregadas",
    "clasificado",
    "clasificados",
    "clasificadas",
    "agrupado",
    "agrupados",
];

/// What follows says where or by which office, until something else begins.
const PLACED: &[&[&str]] = &[
    &["municipio", "de"],
    &["municipio", "del"],
    &["municipios", "de"],
    &["municipios", "del"],
    &["alcaldia"],
    &["gobernacion"],
    &["departamento", "de"],
    &["departamento", "del"],
    &["depto"],
    &["ciudad", "de"],
    &["distrito"],
    &["jurisdiccion"],
    &["en", "el", "municipio"],
    &["en", "el", "departamento"],
    &["en", "la", "ciudad"],
    &["en", "colombia"],
    &["de", "colombia"],
    &["camara", "de", "comercio"],
    &["provincia", "de"],
    &["del", "municipio"],
    &["del", "departamento"],
    &["municipal", "de"],
    &["territorio", "nacional"],
    &["por", "municipio"],
    &["por", "departamento"],
    &["por", "municipios"],
    &["por", "departamentos"],
    &["empresas", "publicas"],
    &["ese", "hospital"],
    &["hospital"],
    &["universidad"],
    &["secretaria", "de"],
    &["ministerio"],
    &["superintendencia"],
    &["personeria"],
    &["contraloria"],
    &["corporacion", "autonoma"],
    &["gerencia"],
    &["direccion", "de"],
    &["colegio", "mayor"],
    &["notaria"],
    &["agencia", "nacional"],
    &["instituto", "de"],
    &["escuela", "superior"],
    &["escuela", "municipal"],
    &["casa", "de", "la", "cultura"],
];

/// These end the name of a place.
const RESUMED: &[&str] = &[
    "por", "segun", "para", "con", "vigencia", "ano", "anos", "periodo", "entre", "desde", "corte",
    "que",
];

/// The words of a title with how much each part says about what a row is.
struct Title {
    parts: Vec<Part>,
}

struct Part {
    words: Vec<Word>,
    weight: f64,
    /// Words of substance before this part.
    before: usize,
}

struct Token {
    text: String,
    plain: String,
    /// Something separates it from the previous one: a dash, a comma, a bracket.
    apart: bool,
}

fn tokens(title: &str) -> Vec<Token> {
    let mut list = Vec::new();
    let (mut text, mut apart, mut next_apart) = (String::new(), false, false);
    let mut chars = title.chars().chain([' ']).peekable();
    let mut last = ' ';
    while let Some(c) = chars.next() {
        // Some accents come as a character of their own.
        if c.is_alphanumeric() || ('\u{300}'..='\u{36f}').contains(&c) {
            if text.is_empty() {
                apart = next_apart;
                next_apart = false;
            }
            text.push(c);
        } else {
            if !text.is_empty() {
                let text = std::mem::take(&mut text);
                list.push(Token { plain: fold(&text), text, apart });
            }
            // "INDICE-DE-INFORMACION" uses dashes as spaces.
            let glued = c == '-'
                && !last.is_whitespace()
                && chars.peek().is_some_and(|c| c.is_alphanumeric());
            next_apart |=
                !glued && matches!(c, '-' | '–' | '—' | ',' | '.' | ':' | ';' | '(' | ')' | '|');
        }
        last = c;
    }
    list
}

#[derive(Clone, Copy, PartialEq)]
enum Says {
    Subject,
    Breakdown,
    Place,
}

impl Says {
    fn weight(self) -> f64 {
        match self {
            Self::Subject => 1.0,
            Self::Breakdown => 0.3,
            Self::Place => 0.15,
        }
    }
}

impl Title {
    fn read(model: &Model, title: &str, publisher: &str) -> Self {
        let tokens = tokens(title);
        let publisher = self::tokens(publisher);
        let mut parts: Vec<(Says, String)> = Vec::new();
        let mut says = Says::Subject;
        let mut at = 0;
        while at < tokens.len() {
            let here = &tokens[at];
            let named = named(&tokens[at..], &publisher);
            let before = says;
            if named > 0 {
                parts.push((Says::Place, text(&tokens[at..at + named])));
                at += named;
                says = Says::Subject;
                continue;
            }
            if here.apart
                || says == Says::Place
                    && (RESUMED.contains(&here.plain.as_str()) || year(&here.plain))
            {
                says = Says::Subject;
            }
            let started = parts.iter().any(|(_, text)| !text.is_empty());
            let placed = PLACED.iter().any(|mark| {
                tokens.len() >= at + mark.len()
                    && mark.iter().zip(&tokens[at..]).all(|(a, b)| *a == b.plain)
            });
            if placed && (started || here.plain == "alcaldia" || here.plain == "gobernacion") {
                says = Says::Place;
            } else if started && BROKEN_DOWN.contains(&here.plain.as_str()) {
                says = Says::Breakdown;
            }
            match parts.last_mut() {
                Some((last, text)) if *last == says && before == says && !here.apart => {
                    text.push(' ');
                    text.push_str(&here.text);
                }
                _ => parts.push((says, here.text.clone())),
            }
            at += 1;
        }
        let mut before = 0;
        let mut list: Vec<Part> = Vec::new();
        for (says, text) in parts {
            let words = model.vocabulary.read(&text);
            let substance = words.iter().filter(|word| substance(word)).count();
            list.push(Part { words, weight: says.weight(), before });
            before += substance;
        }
        // A title that is only the name of an office still has to say something.
        if !list.iter().any(|part| part.weight == 1.0 && part.words.iter().any(substance)) {
            list.iter_mut().for_each(|part| part.weight = 1.0);
        }
        Self { parts: list }
    }

    /// The best use of a cue in the title.
    fn find(&self, cue: &Cue) -> Option<f64> {
        let mut best: Option<f64> = None;
        for part in &self.parts {
            for at in places(&part.words, &cue.words) {
                let before =
                    part.before + part.words[..at].iter().filter(|word| substance(word)).count();
                // A common word still says something when the title opens with it.
                let first = if before == 0 && cue.weight == Weight::Weak { 1.5 } else { 1.0 };
                let value = first * part.weight * (1.0 - 0.07 * before as f64).max(0.55);
                best = Some(best.map_or(value, |other| other.max(value)));
            }
        }
        best
    }
}

fn text(tokens: &[Token]) -> String {
    tokens.iter().map(|token| token.text.as_str()).collect::<Vec<_>>().join(" ")
}

/// How many words from here repeat the name of the office that publishes the table.
fn named(tokens: &[Token], publisher: &[Token]) -> usize {
    let mut best = 0;
    for start in 0..publisher.len() {
        let same =
            tokens.iter().zip(&publisher[start..]).take_while(|(a, b)| a.plain == b.plain).count();
        let solid = tokens[..same].iter().filter(|token| !is_joiner(&token.plain)).count();
        if same > best && solid >= 2 && start + same == publisher.len() {
            best = same;
        }
    }
    best
}

fn substance(word: &Word) -> bool {
    !OPENING.contains(&word.text.as_str()) && !word.text.chars().all(|c| c.is_ascii_digit())
}

fn year(word: &str) -> bool {
    word.len() == 4 && word.chars().all(|c| c.is_ascii_digit())
}

fn places<'a>(words: &'a [Word], cue: &'a [String]) -> impl Iterator<Item = usize> + 'a {
    let size = cue.len().max(1);
    words
        .windows(size)
        .enumerate()
        .filter(move |(_, window)| {
            !cue.is_empty() && window.iter().zip(cue).all(|(word, wanted)| word.text == *wanted)
        })
        .map(|(at, _)| at)
}

/// The class that best explains the title, the tags, the description, the publisher and the
/// columns, and the score of every other one for those who want to look closer.
pub fn classify<'a>(
    model: &'static Model,
    cover: impl Into<Cover<'a>>,
    meanings: &[Meaning],
) -> (Option<&'static Record>, Sure) {
    let cover = cover.into();
    if let Some(record) = model.reviewed(cover.id) {
        return (Some(record), Sure::Checked);
    }
    let scores = scores(model, cover, meanings);
    let Some((best, rest)) = scores.split_first() else { return (None, Sure::Literal) };
    if best.total < 2.6 {
        return (None, Sure::Literal);
    }
    let ahead = best.total - rest.first().map_or(0.0, |other| other.total);
    let sure = if best.total >= 5.5 && ahead >= 1.0 || best.title > 0.0 && best.share >= 0.5 {
        Sure::Rule
    } else {
        Sure::Likely
    };
    (Some(best.record), sure)
}

/// How well one class explains a table.
#[derive(Debug)]
pub struct Score {
    pub record: &'static Record,
    pub total: f64,
    pub title: f64,
    pub share: f64,
}

/// Every class with something in its favour, best first.
pub fn scores<'a>(
    model: &'static Model,
    cover: impl Into<Cover<'a>>,
    meanings: &[Meaning],
) -> Vec<Score> {
    let cover = cover.into();
    let title = Title::read(model, cover.name, cover.publisher);
    let tags = mentions(model, &cover.tags.join(" , "));
    let start: String = cover.about.chars().take(240).collect();
    let about = mentions(model, &start);
    let office = model.vocabulary.read(cover.publisher);
    let category = fold(cover.category);
    let mut list: Vec<Score> = model
        .records
        .iter()
        .enumerate()
        .map(|(at, record)| {
            let share = share(record, meanings);
            let title = in_title(&title, record);
            let total = title
                + tags[at].min(2.0) * 0.7
                + about[at].min(2.0) * 0.5
                + background(record.topic, &category, &office)
                + 7.5 * share;
            Score { record, total, title, share }
        })
        .filter(|score| score.total > 0.0)
        .collect();
    // The order of the file decides between two equal scores.
    list.sort_by(|a, b| b.total.total_cmp(&a.total));
    list
}

fn in_title(title: &Title, record: &Record) -> f64 {
    let mut found: Vec<f64> =
        record.titles.iter().filter_map(|cue| Some(title.find(cue)? * strength(cue))).collect();
    found.sort_by(|a, b| b.total_cmp(a));
    found.first().copied().unwrap_or(0.0) + found.iter().skip(1).take(3).sum::<f64>() * 0.12
}

fn strength(cue: &Cue) -> f64 {
    let words = cue.words.len() as f64;
    match cue.weight {
        Weight::Weak => 0.6 + 0.9 * words,
        Weight::Plain => 2.0 + 2.0 * words,
        Weight::Certain => 9.0,
    }
}

/// How much a text speaks about each class, in the order of the model.
fn mentions(model: &Model, text: &str) -> Vec<f64> {
    let mut said = vec![0.0; model.records.len()];
    for (class, cue) in model.cues(&model.vocabulary.read(text)) {
        said[class] += if cue.weight == Weight::Weak { 0.3 } else { 1.0 };
    }
    said
}

/// What the portal's category and the publisher suggest. It only breaks ties.
fn background(topic: &Topic, category: &str, office: &[Word]) -> f64 {
    let filed = topic.categories.iter().any(|other| category == *other);
    let owner = topic.offices.iter().any(|cue| places(office, cue).next().is_some());
    0.7 * f64::from(u8::from(filed)) + 0.9 * f64::from(u8::from(owner))
}

/// How much of the table speaks about what the class expects. Dates and places say nothing about
/// a class that does not ask for them.
fn share(record: &Record, meanings: &[Meaning]) -> f64 {
    let expected = |meaning: &Meaning| {
        let fits = |wanted: &str| {
            let (wanted, detail) =
                wanted.split_once('@').map_or((wanted, None), |(w, d)| (w, Some(d)));
            let (thing, says) =
                wanted.split_once('.').map_or((wanted, None), |(t, s)| (t, Some(s)));
            meaning.thing.is_some_and(|other| other.id == thing)
                && says.is_none_or(|says| meaning.says.is_some_and(|other| other.id == says))
                && detail.is_none_or(|detail| meaning.detail.starts_with(detail))
                || thing == "tecnico" && meaning.says.is_some_and(|other| other.id == "tecnico")
        };
        // `~` marks what other classes expect with better reason.
        let worth = |wanted: &&&str| if wanted.starts_with('~') { 0.7 } else { 1.0 };
        record
            .columns
            .iter()
            .filter(|wanted| fits(wanted.trim_start_matches('~')))
            .map(|wanted| worth(&wanted))
            .fold(0.0, f64::max)
    };
    let useful = |meaning: &Meaning| {
        meaning.says.is_some_and(|says| {
            !matches!(says.role, Role::Tech | Role::Time | Role::Place | Role::Shape)
        }) && meaning.thing.is_none_or(|thing| {
            !matches!(thing.id, "pais" | "departamento" | "municipio" | "region" | "subregion")
        })
    };
    let (mut found, mut all) = (0.0, 0.0);
    for meaning in meanings {
        let expected = expected(meaning);
        found += expected;
        all += f64::from(u8::from(expected > 0.0 || useful(meaning)));
    }
    // One lucky column in a table of two is not much evidence.
    if all == 0.0 { 0.0 } else { found / f64::max(all, 3.0) }
}

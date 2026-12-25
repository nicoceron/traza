//! Estimates the DANE published from its surveys, each one with the exact row that proves it.
//! Nothing here is computed: a figure, its population and its margin are what the annex says.

use std::{borrow::Cow, collections::HashMap, sync::LazyLock};

use serde::{Deserialize, Serialize};
use serde_json::{Map, Number, Value, json};
use traza_kit::{Digest, Error, Identifier, Result, Str, digest, sha256, text::words};

use crate::data;

/// Digests that name the retained catalogue and estimates. Saved evidence carries them.
pub const CATALOGUE: &str = "451aa867adc83f71038a8b68d082d27f1ec3b9dc0ad47f1c7622b773c3e65dfa";
pub const SURVEYS: &str = "e16ea4f76867fff90063dfde597538953ff8a4e5b15dbd3d71edf20a8f7c9443";
const HOUSEHOLDS: &str = "a1914256ba769bb58503bf5a3c6bc8c2530e70e4052adc702b362c6a96d2840c";
pub const REGISTRY: &str = "f0b77645c32bed2dd66725550690a08ebb8427b94f5a8ce831b975b976999fae";

/// Families whose question and answer are two columns of the annex.
const TWO_PART: [&str; 3] = ["ECC", "ENUT", "ENLEC"];
/// Relative error above which the DANE asks to look at the interval, in percent.
const FRAGILE: f64 = 15.0;

type Words<'a> = Cow<'a, str>;

/// One published figure.
#[derive(Debug, Deserialize)]
pub struct Estimate<'a> {
    /// The row as it is kept in evidence.
    #[serde(skip)]
    pub text: &'a str,
    #[serde(skip)]
    pub selection: Option<Selection>,
    /// Words that a search looks at, without accents or capitals. The question of the annex goes
    /// last, because it may name things that this figure does not count.
    #[serde(skip)]
    folded: String,
    /// Where the question starts in those words.
    #[serde(skip)]
    own: usize,
    #[serde(borrow)]
    pub indicator_id: Words<'a>,
    #[serde(borrow)]
    pub study_id: Words<'a>,
    #[serde(borrow)]
    pub family: Words<'a>,
    #[serde(borrow)]
    pub label: Words<'a>,
    question: Option<Words<'a>>,
    topic: Option<Words<'a>>,
    #[serde(borrow)]
    pub population: Words<'a>,
    #[serde(borrow)]
    pub period: Words<'a>,
    pub reference_period: Option<Words<'a>>,
    #[serde(borrow)]
    pub unit: Words<'a>,
    value: Number,
    #[serde(borrow)]
    pub geography: Domain<'a>,
    pub geographic_scope: Option<Words<'a>>,
    pub cohort: Option<Map<String, Value>>,
    confidence_interval: Option<Interval>,
    uncertainty: Option<Uncertainty>,
    coefficient_of_variation_percent: Option<f64>,
    pub denominator: Option<Denominator>,
    #[serde(borrow)]
    pub source_url: Words<'a>,
    #[serde(borrow)]
    pub source_sha256: Words<'a>,
    source_locator: Locator,
}

/// The part of the country, or the cities, the figure describes. It never has a code, because
/// the survey was not designed to describe a municipality.
#[derive(Debug, Deserialize, Serialize)]
pub struct Domain<'a> {
    pub code: Option<String>,
    #[serde(borrow)]
    pub label: Words<'a>,
    #[serde(borrow)]
    pub level: Words<'a>,
}

#[derive(Debug, Clone, Copy, Deserialize)]
struct Interval {
    #[serde(default)]
    half_width: Option<f64>,
    level: Option<f64>,
    lower: Option<f64>,
    upper: Option<f64>,
}

#[derive(Debug, Deserialize)]
struct Uncertainty {
    coefficient_of_variation_as_published: Option<Value>,
    level: Option<f64>,
    margin: Option<f64>,
}

/// Whom a percentage or an average is computed over.
#[derive(Debug, Deserialize, Serialize)]
pub struct Denominator {
    pub kind: String,
    pub label: String,
    #[serde(skip_serializing)]
    pub published_value: Option<f64>,
    pub unit: Option<String>,
}

#[derive(Debug, Deserialize)]
struct Locator {
    #[serde(alias = "worksheet")]
    sheet: String,
    cell: String,
}

/// What names one published figure so that nothing else can take its place.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    pub indicator_id: Identifier,
    pub row_sha256: Digest,
    pub question_id: Digest,
    pub period: Str<1, 100>,
    pub domain_id: Digest,
    pub cohort_id: Digest,
}

/// Where the published margin puts the figure.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Range {
    pub low: f64,
    pub high: f64,
    /// Whether the DANE says how sure it is, which is always 95 % when it does.
    pub stated: bool,
}

pub type Published = Estimate<'static>;

static TEXT: LazyLock<String> = LazyLock::new(|| data::text(data::ESTIMATES));
static ALL: LazyLock<Vec<Published>> = LazyLock::new(|| {
    let rows = TEXT.lines().map(|line| {
        let mut row: Published = data::borrowed(line);
        row.text = line;
        row.folded = folded(&[
            &row.label,
            &row.population,
            &row.geography.label,
            &row.period,
            row.topic.as_deref().unwrap_or_default(),
        ]);
        row.own = row.folded.len();
        row.folded += &folded(&[row.question.as_deref().unwrap_or_default()]);
        row.selection = row.select();
        row
    });
    rows.collect()
});
static BY_ID: LazyLock<HashMap<&'static str, usize>> = LazyLock::new(|| {
    ALL.iter().enumerate().map(|(position, row)| (&*row.indicator_id, position)).collect()
});

pub fn all() -> &'static [Published] {
    &ALL
}

pub fn get(indicator_id: &str) -> Option<&'static Published> {
    BY_ID.get(indicator_id).map(|position| &ALL[*position])
}

pub fn of_study(study_id: &str) -> impl Iterator<Item = &'static Published> + use<'_> {
    ALL.iter().filter(move |row| row.study_id == study_id)
}

/// Digests of the two releases the estimates come from.
pub fn revisions() -> Value {
    json!({"survey-indicators": SURVEYS, "household-indicators": HOUSEHOLDS})
}

/// The words of a search over surveys. A search for nothing finds everything.
pub fn typed(query: &str) -> Result<Vec<String>> {
    let typed = words(query);
    if typed.len() > 16 || (typed.is_empty() && !query.trim().is_empty()) {
        return Err(Error::invalid(
            "SURVEY_QUERY_INVALID",
            "Escribe hasta 16 palabras, sin solo signos.",
        ));
    }
    Ok(typed)
}

/// The words of a search box while someone types in it. A lone sign such as `¿` is not a word
/// yet, and what comes after the first sixteen does not count.
pub fn typing(text: &str) -> Vec<String> {
    let mut typed = words(text);
    typed.truncate(16);
    typed
}

/// Words of some texts, each one after a space, to look for how one starts.
pub fn folded(texts: &[&str]) -> String {
    words(&texts.join(" ")).iter().map(|word| format!(" {word}")).collect()
}

impl Estimate<'_> {
    /// Whether some word of the figure, its population, its place or its topic starts like this.
    pub fn mentions(&self, start: &str) -> bool {
        self.folded[..self.own].contains(&format!(" {start}"))
    }

    /// Whether every word typed starts some word of the figure or of its question.
    pub fn matches(&self, typed: &[String]) -> bool {
        typed.iter().all(|word| self.folded.contains(&format!(" {word}")))
    }

    /// Whether what it counts is about every word, whatever its question and its topic say.
    pub fn counts(&self, starts: &[String]) -> bool {
        let own = folded(&[&self.label, &self.population, &self.geography.label]);
        starts.iter().all(|start| own.contains(&format!(" {start}")))
    }

    fn two_part(&self) -> bool {
        TWO_PART.contains(&&*self.family)
    }

    /// The question of the annex.
    pub fn question(&self) -> &str {
        self.question.as_deref().filter(|_| self.two_part()).unwrap_or(&self.label)
    }

    /// The figure as published.
    pub fn value(&self) -> f64 {
        self.value.as_f64().unwrap_or_default()
    }

    pub fn sheet(&self) -> &str {
        &self.source_locator.sheet
    }

    pub fn cell(&self) -> &str {
        &self.source_locator.cell
    }

    pub fn file(&self) -> &str {
        self.source_url.rsplit('/').next().unwrap_or_default()
    }

    /// The interval the annex gives, or the one its margin draws. `None` when it gives neither.
    pub fn range(&self) -> Option<Range> {
        let value = self.value();
        if let Some(interval) = &self.confidence_interval {
            let stated = interval.level.is_some();
            if let (Some(low), Some(high)) = (interval.lower, interval.upper) {
                return Some(Range { low, high, stated });
            }
            if let Some(half) = interval.half_width {
                return Some(Range { low: value - half, high: value + half, stated });
            }
        }
        let uncertainty = self.uncertainty.as_ref()?;
        let margin = uncertainty.margin?;
        let stated = uncertainty.level.is_some();
        Some(Range { low: value - margin, high: value + margin, stated })
    }

    /// Relative error in percent, when the annex gives it.
    pub fn relative_error(&self) -> Option<f64> {
        self.coefficient_of_variation_percent.or_else(|| {
            match self.uncertainty.as_ref()?.coefficient_of_variation_as_published.as_ref()? {
                Value::Number(number) => number.as_f64(),
                // `°17,8` marks a figure to be careful with and `0.5%` carries its unit.
                Value::String(text) => {
                    let number = text.trim_matches(|c: char| !c.is_ascii_digit());
                    number.replace(',', ".").parse().ok()
                }
                _ => None,
            }
        })
    }

    /// Whether the DANE asks to be careful with a figure like this one.
    pub fn fragile(&self) -> bool {
        self.relative_error().is_some_and(|error| error > FRAGILE)
    }

    /// Names of the group within its population, such as `Mujer`.
    pub fn group(&self) -> Vec<&str> {
        let parts = self.cohort.iter().flat_map(Map::values).filter_map(Value::as_str);
        parts.collect()
    }

    fn select(&self) -> Option<Selection> {
        let domain = json!({
            "geography": self.geography,
            "geographic_scope": self.geographic_scope,
        });
        let cohort = json!({
            "cohort": self.cohort,
            "population": self.population,
            "denominator": self.denominator,
            "unit": self.unit,
        });
        let question =
            [&*self.family, &self.source_url, &self.source_sha256, self.sheet(), self.question()];
        Some(Selection {
            indicator_id: Identifier::new(&*self.indicator_id).ok()?,
            row_sha256: Digest::new(sha256(self.text)).ok()?,
            question_id: Digest::new(digest(&question)).ok()?,
            period: Str::new(&*self.period).ok()?,
            domain_id: Digest::new(digest(&domain)).ok()?,
            cohort_id: Digest::new(digest(&cohort)).ok()?,
        })
    }
}

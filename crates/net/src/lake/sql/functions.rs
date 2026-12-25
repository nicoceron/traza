//! What a question may compute: the functions of SQLite that only look at what they are given,
//! and a few that these tables need.

use std::{fmt, sync::Arc};

use regex::{Regex, RegexBuilder};
use rusqlite::{
    Connection, Error, Result,
    functions::{Aggregate, Context, FunctionFlags},
    types::ValueRef,
};
use traza_kit::{nit, text::fold};

/// Of SQLite, those whose answer depends only on what they are given.
const PLAIN: &[&str] = &[
    "->",
    "->>",
    "abs",
    "avg",
    "coalesce",
    "concat",
    "concat_ws",
    "count",
    "cume_dist",
    "current_date",
    "current_time",
    "current_timestamp",
    "date",
    "datetime",
    "dense_rank",
    "first_value",
    "format",
    "glob",
    "group_concat",
    "if",
    "ifnull",
    "iif",
    "instr",
    "json_array_length",
    "json_extract",
    "json_type",
    "json_valid",
    "julianday",
    "lag",
    "last_value",
    "lead",
    "length",
    "like",
    "lower",
    "ltrim",
    "max",
    "min",
    "nth_value",
    "ntile",
    "nullif",
    "percent_rank",
    "printf",
    "rank",
    "replace",
    "round",
    "row_number",
    "rtrim",
    "sign",
    "strftime",
    "string_agg",
    "substr",
    "substring",
    "sum",
    "time",
    "timediff",
    "total",
    "trim",
    "typeof",
    "unixepoch",
    "upper",
];
type Out = Option<rusqlite::types::Value>;
type Answer = fn(&mut Context<'_>) -> Result<Out>;

/// Whether a number is of a company: 1 when it is, 0 when it is of somebody else, and nothing
/// when there is no number.
pub(super) const COMPANY: &str = "company";

/// Ours that look at one row, with the number of things they are given.
const OURS: &[(&str, i32, Answer)] = &[
    ("ceil", 1, |context| rounded(context, f64::ceil)),
    (COMPANY, 1, |context| Ok(company(context))),
    ("contains", 2, |context| contains(context)),
    ("floor", 1, |context| rounded(context, f64::floor)),
    ("fold", 1, |context| written(context, |text| Some(fold(text)))),
    ("nit", 1, |context| written(context, |text| nit::parse(text).map(|nit| nit.base))),
    ("regexp", 2, |context| matches(context)),
];
/// Ours that put many rows together.
const GROUPED: &[&str] = &["median", "percentile", "stddev", "variance"];
/// Largest pattern that is worth compiling.
const PATTERN_BYTES: usize = 1 << 20;

pub(super) fn allowed(name: &str) -> bool {
    let name = name.to_ascii_lowercase();
    PLAIN.contains(&name.as_str()) || ours().any(|ours| ours == name)
}

fn ours() -> impl Iterator<Item = &'static str> {
    OURS.iter().map(|(name, ..)| *name).chain(GROUPED.iter().copied())
}

/// Names of every function that a question may use, in order.
pub fn functions() -> Vec<&'static str> {
    let named = PLAIN.iter().copied().filter(|name| !name.starts_with('-'));
    let mut all: Vec<&str> = named.chain(ours()).collect();
    all.sort_unstable();
    all
}

/// Adds ours to a connection. `values` is how many numbers one of them may hold at a time.
pub(super) fn add(connection: &Connection, values: usize) -> Result<()> {
    let same = FunctionFlags::SQLITE_UTF8 | FunctionFlags::SQLITE_DETERMINISTIC;
    for (name, given, answer) in OURS {
        connection.create_scalar_function(*name, *given, same, *answer)?;
    }
    connection.create_aggregate_function("median", 1, same, Middle { values })?;
    connection.create_aggregate_function("percentile", 2, same, Middle { values })?;
    connection.create_aggregate_function("stddev", 1, same, Spread(f64::sqrt))?;
    connection.create_aggregate_function("variance", 1, same, Spread(|variance| variance))
}

/// A number, also when the table keeps it as text.
fn number(context: &Context<'_>, at: usize) -> Option<f64> {
    match context.get_raw(at) {
        ValueRef::Integer(number) => Some(number as f64),
        ValueRef::Real(number) => Some(number),
        ValueRef::Text(text) => std::str::from_utf8(text).ok()?.trim().parse().ok(),
        ValueRef::Null | ValueRef::Blob(_) => None,
    }
    .filter(|number: &f64| number.is_finite())
}

/// What is written, also when the table keeps a number.
fn text(value: ValueRef<'_>) -> Option<String> {
    match value {
        ValueRef::Text(text) => Some(String::from_utf8_lossy(text).into_owned()),
        ValueRef::Integer(number) => Some(number.to_string()),
        ValueRef::Real(number) => Some(number.to_string()),
        ValueRef::Null | ValueRef::Blob(_) => None,
    }
}

fn rounded(context: &Context<'_>, how: fn(f64) -> f64) -> Result<Out> {
    let whole = |number: f64| {
        let number = how(number);
        if number.abs() < 9.0e15 { (number as i64).into() } else { number.into() }
    };
    Ok(number(context, 0).map(whole))
}

fn written(context: &Context<'_>, how: fn(&str) -> Option<String>) -> Result<Out> {
    Ok(text(context.get_raw(0)).and_then(|text| how(&text)).map(Into::into))
}

/// Where nobody was chosen yet, the sources write "No Definido" or "No Adjudicado".
fn company(context: &Context<'_>) -> Out {
    let number = text(context.get_raw(0))?;
    if number.trim().is_empty() || number.starts_with("No") {
        return None;
    }
    Some(i64::from(nit::company(&number).is_some()).into())
}

/// Whether a text has another inside, whatever their accents and capitals.
fn contains(context: &Context<'_>) -> Result<Out> {
    let piece: Arc<Option<String>> = context
        .get_or_create_aux(1, |value| Ok::<_, Wrong>(text(value).map(|piece| fold(&piece))))?;
    let (Some(text), Some(piece)) = (text(context.get_raw(0)), piece.as_ref()) else {
        return Ok(None);
    };
    Ok(Some(i64::from(fold(&text).contains(piece)).into()))
}

/// `text REGEXP pattern`, that SQLite asks with the pattern first.
fn matches(context: &Context<'_>) -> Result<Out> {
    let pattern: Arc<Option<Regex>> = context.get_or_create_aux(0, |value| {
        let compile =
            |pattern: String| RegexBuilder::new(&pattern).size_limit(PATTERN_BYTES).build();
        text(value).map(compile).transpose().map_err(|_| Wrong::Pattern)
    })?;
    let (Some(pattern), Some(text)) = (pattern.as_ref(), text(context.get_raw(1))) else {
        return Ok(None);
    };
    Ok(Some(i64::from(pattern.is_match(&text)).into()))
}

/// Why one of our functions could not answer.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum Wrong {
    Pattern,
    /// A percentile that is not between 0 and 100.
    Percentile,
    /// More numbers than fit in memory.
    Many,
}

impl Wrong {
    /// SQLite only gives back what an error said.
    pub(super) fn read(message: &str) -> Option<Self> {
        [Self::Pattern, Self::Percentile, Self::Many]
            .into_iter()
            .find(|wrong| wrong.to_string() == message)
    }
}

impl fmt::Display for Wrong {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{self:?}")
    }
}

impl std::error::Error for Wrong {}

impl From<Wrong> for Error {
    fn from(wrong: Wrong) -> Self {
        Self::UserFunctionError(Box::new(wrong))
    }
}

/// The value that leaves part of the others below, half of them for a median.
struct Middle {
    values: usize,
}

struct Values {
    all: Vec<f64>,
    part: f64,
}

impl Aggregate<Values, Option<f64>> for Middle {
    fn init(&self, context: &mut Context<'_>) -> Result<Values> {
        let part = if context.len() == 1 { Some(50.0) } else { number(context, 1) };
        let part = part.filter(|part| (0.0..=100.0).contains(part)).ok_or(Wrong::Percentile)?;
        Ok(Values { all: Vec::new(), part })
    }

    fn step(&self, context: &mut Context<'_>, values: &mut Values) -> Result<()> {
        if let Some(number) = number(context, 0) {
            if values.all.len() >= self.values {
                return Err(Wrong::Many.into());
            }
            values.all.push(number);
        }
        Ok(())
    }

    fn finalize(&self, _: &mut Context<'_>, values: Option<Values>) -> Result<Option<f64>> {
        let Some(Values { mut all, part }) = values.filter(|values| !values.all.is_empty()) else {
            return Ok(None);
        };
        let place = (all.len() - 1) as f64 * part / 100.0;
        let (_, low, above) = all.select_nth_unstable_by(place as usize, f64::total_cmp);
        let next = above.iter().copied().min_by(f64::total_cmp).unwrap_or(*low);
        Ok(Some(*low + (next - *low) * place.fract()))
    }
}

/// How far the numbers of a sample are from their average.
struct Spread(fn(f64) -> f64);

#[derive(Default)]
struct Seen {
    count: f64,
    mean: f64,
    squares: f64,
}

impl Aggregate<Seen, Option<f64>> for Spread {
    fn init(&self, _: &mut Context<'_>) -> Result<Seen> {
        Ok(Seen::default())
    }

    fn step(&self, context: &mut Context<'_>, seen: &mut Seen) -> Result<()> {
        if let Some(number) = number(context, 0) {
            seen.count += 1.0;
            let far = number - seen.mean;
            seen.mean += far / seen.count;
            seen.squares += far * (number - seen.mean);
        }
        Ok(())
    }

    fn finalize(&self, _: &mut Context<'_>, seen: Option<Seen>) -> Result<Option<f64>> {
        Ok(seen.filter(|s| s.count > 1.0).map(|seen| (self.0)(seen.squares / (seen.count - 1.0))))
    }
}

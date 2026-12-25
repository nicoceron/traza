//! Made-up tables for the demonstration, for development and for the browser tests.
//!
//! A sample file is JSON: `{"dataset", "name", "columns": [[name, type]], "rows": [{…}]}`.
//! Everything read from it says it is a sample. With `"as_of": "2026-12-25"` its dates are those
//! of someone who looks at it that day, and they advance with the calendar.

use chrono::{Datelike, NaiveDate, TimeDelta};
use serde::Deserialize;
use serde_json::{Map, Value};
use traza_kit::{At, Error, Result, sha256, text::fold, time};

use super::{Kind, Lake, Manifest};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct File {
    dataset: String,
    name: String,
    columns: Vec<(String, String)>,
    #[serde(default)]
    index: Vec<String>,
    as_of: Option<NaiveDate>,
    /// The column of a year and the ones with the names of its months, the first of which is the
    /// month of that year.
    #[serde(default)]
    months: Vec<String>,
    /// Columns that begin with the year of something everybody renews by the end of March.
    #[serde(default)]
    renewals: Vec<String>,
    rows: Vec<Map<String, Value>>,
}

/// Days that the dates advance at a time. Work that was saved from a sample would otherwise see
/// its source change every day.
const STEP: i64 = 28;
/// Days of the year that a yearly renewal may wait.
const RENEWAL: TimeDelta = TimeDelta::days(90);
const MONTHS: [&str; 12] = [
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
];

impl File {
    /// Moves every date as far as the calendar did, and says how many days that is.
    fn advance(&mut self) -> i64 {
        let Some(day) = self.as_of else { return 0 };
        let days = (time::today() - day).num_days().max(0) / STEP * STEP;
        if days == 0 {
            return 0;
        }
        let days = TimeDelta::days(days);
        let renewed = (day - RENEWAL).year().to_string();
        let renewal = (time::today() - RENEWAL).year().to_string();
        for row in &mut self.rows {
            for name in &self.renewals {
                if let Some(Value::String(text)) = row.get_mut(name)
                    && let Some(rest) = text.strip_prefix(&renewed)
                {
                    *text = format!("{renewal}{rest}");
                }
            }
            for value in row.values_mut() {
                if let Value::String(text) = value
                    && let Some(moved) = moved(text, days)
                {
                    *text = moved;
                }
            }
            if let [year, first, ..] = &self.months[..] {
                move_months(row, year, first, &self.months[1..], days);
            }
        }
        days.num_days()
    }
}

/// `2026-12-20`, with or without the hour, some days later.
fn moved(text: &str, days: TimeDelta) -> Option<String> {
    let rest = text.get(10..).filter(|rest| rest.is_empty() || rest.starts_with('T'))?;
    let day = NaiveDate::parse_from_str(text.get(..10)?, "%Y-%m-%d").ok()?;
    Some(format!("{}{rest}", day + days))
}

/// `Febrero` of `2027`, some days later.
fn move_months(
    row: &mut Map<String, Value>,
    year: &str,
    first: &str,
    months: &[String],
    days: TimeDelta,
) {
    let text = |name: &str| row.get(name).and_then(Value::as_str);
    let number = |name: &str| {
        let name = fold(text(name)?);
        MONTHS.iter().position(|month| fold(month) == name).map(|month| month as u32)
    };
    let written = text(year).and_then(|year| year.parse().ok()).zip(number(first));
    let start = written.and_then(|(year, month)| NaiveDate::from_ymd_opt(year, month + 1, 15));
    let Some((start, later)) = start.map(|start| (start, start + days)) else { return };
    let ahead = (later.year() - start.year()) as u32 * 12 + later.month() - start.month();
    let after = months.iter().filter_map(|name| Some((name.clone(), number(name)? + ahead)));
    let after: Vec<_> = after.collect();
    row.insert(year.to_owned(), later.year().to_string().into());
    for (name, month) in after {
        row.insert(name, MONTHS[month as usize % 12].into());
    }
}

impl Lake {
    /// Stores a sample table. A real downloaded table is never replaced.
    pub fn load_sample(&self, text: &str) -> Result<()> {
        let mut file: File = serde_json::from_str(text)
            .map_err(|error| Error::internal(format!("sample table: {error}")))?;
        let days = file.advance();
        // A damaged copy is worth nothing, so the sample may take its place.
        if matches!(self.local(&file.dataset), Ok(Some(table)) if !table.manifest.sample) {
            return Ok(());
        }
        for column in file.rows.iter().flat_map(|row| row.keys()) {
            if !file.columns.iter().any(|(name, _)| name == column) {
                return Err(Error::internal(format!("sample {}: column {column}", file.dataset)));
            }
        }
        let digest = sha256(format!("{days} {text}"));
        let now = At::now();
        let mut loader = self.loader(Manifest {
            dataset: file.dataset,
            name: file.name,
            generation: format!("sample-{}", &digest[..12]),
            started_at: now,
            finished_at: None,
            source_updated_at: Some(now),
            columns: file
                .columns
                .iter()
                .map(|(name, kind)| (name.clone(), Kind::of(kind)))
                .collect(),
            excluded: Vec::new(),
            rows: 0,
            expected: Some(file.rows.len() as u64),
            sha256: String::new(),
            sample: true,
        })?;
        loader.append(&file.rows, &digest)?;
        loader.index(&file.index)?;
        self.publish(loader)?;
        Ok(())
    }
}

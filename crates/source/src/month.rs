//! Calendar months in Colombia. Budgets start again with each one.

use std::fmt;

use chrono::{Datelike, Months, NaiveDate, TimeDelta, TimeZone, Utc};
use serde::{Deserialize, Serialize};
use traza_kit::{At, time};

/// A month such as `2026-12`, from its first midnight in Colombia to the next one.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(try_from = "String", into = "String")]
pub struct Month(NaiveDate);

impl Month {
    pub fn of(at: At) -> Self {
        let day = at.local_date();
        Self(day.with_day(1).unwrap_or(day))
    }

    pub fn starts(self) -> At {
        At::new(Utc.from_utc_datetime(&self.0.and_time(chrono::NaiveTime::MIN)))
            + TimeDelta::hours(5)
    }

    /// Start of the following month.
    pub fn ends(self) -> At {
        Self(self.0 + Months::new(1)).starts()
    }

    pub fn previous(self) -> Self {
        Self(self.0 - Months::new(1))
    }

    /// `dic 2026`
    pub fn label(self) -> String {
        time::month(self.0)
    }
}

impl TryFrom<String> for Month {
    type Error = &'static str;

    fn try_from(value: String) -> Result<Self, &'static str> {
        NaiveDate::parse_from_str(&format!("{value}-01"), "%Y-%m-%d")
            .ok()
            .filter(|day| value.len() == 7 && (2000..2100).contains(&day.year()))
            .map(Self)
            .ok_or("USAGE_PERIOD_INVALID")
    }
}

impl From<Month> for String {
    fn from(month: Month) -> Self {
        month.to_string()
    }
}

impl fmt::Display for Month {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.0.format("%Y-%m"))
    }
}

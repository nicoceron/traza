use std::{
    cell::Cell,
    fmt,
    ops::{Add, Deref, Sub},
    sync::OnceLock,
};

use chrono::{
    DateTime, Datelike, FixedOffset, NaiveDate, SecondsFormat, SubsecRound, TimeDelta, Timelike,
    Utc,
};
use rusqlite::types::{Assign, FromSql, FromSqlError, FromSqlResult, ToSql, ValueRef};
use serde::{Deserialize, Deserializer, Serialize, Serializer};

/// An instant at microsecond precision. In JSON it reads `2026-12-24T17:03:00Z`, with six
/// decimals when it has a fraction, which is how sealed records have always been written.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct At(DateTime<Utc>);

/// How far behind the clock of this process runs.
static BEHIND: OnceLock<TimeDelta> = OnceLock::new();

/// Makes this process live some days ago, or ahead with a negative number. Only tests do it,
/// because their data is of one day.
pub fn go_back(days: i32) {
    let _ = BEHIND.set(TimeDelta::days(days.into()));
}

impl At {
    pub fn now() -> Self {
        let behind = BEHIND.get().copied().unwrap_or_default();
        Self((Utc::now() - behind).trunc_subsecs(6))
    }

    pub fn new(value: DateTime<Utc>) -> Self {
        Self(value.trunc_subsecs(6))
    }

    /// Reads any RFC 3339 text.
    pub fn parse(value: &str) -> Option<Self> {
        DateTime::parse_from_rfc3339(value).ok().map(|value| Self::new(value.with_timezone(&Utc)))
    }

    /// Text for database columns. Always six decimals, so text order is time order.
    pub fn stamp(self) -> String {
        self.0.to_rfc3339_opts(SecondsFormat::Micros, true)
    }

    /// Colombia keeps UTC-5 all year.
    pub fn local(self) -> DateTime<FixedOffset> {
        self.0.with_timezone(&FixedOffset::west_opt(5 * 3600).expect("valid offset"))
    }

    /// Calendar date in Colombia.
    pub fn local_date(self) -> NaiveDate {
        self.local().date_naive()
    }

    /// The instant when a day ends in Colombia.
    pub fn end_of(day: NaiveDate) -> Self {
        Self(day.and_time(chrono::NaiveTime::MIN).and_utc()) + TimeDelta::hours(24 + 5)
    }

    /// Calendar date in UTC, used by rules that were defined that way.
    pub fn date(self) -> NaiveDate {
        self.0.date_naive()
    }
}

impl Deref for At {
    type Target = DateTime<Utc>;
    fn deref(&self) -> &DateTime<Utc> {
        &self.0
    }
}

impl From<DateTime<Utc>> for At {
    fn from(value: DateTime<Utc>) -> Self {
        Self::new(value)
    }
}

impl Add<TimeDelta> for At {
    type Output = Self;
    fn add(self, delta: TimeDelta) -> Self {
        Self(self.0 + delta)
    }
}

impl Sub<TimeDelta> for At {
    type Output = Self;
    fn sub(self, delta: TimeDelta) -> Self {
        Self(self.0 - delta)
    }
}

impl Sub for At {
    type Output = TimeDelta;
    fn sub(self, other: Self) -> TimeDelta {
        self.0 - other.0
    }
}

impl fmt::Display for At {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let precision =
            if self.0.nanosecond() == 0 { SecondsFormat::Secs } else { SecondsFormat::Micros };
        f.write_str(&self.0.to_rfc3339_opts(precision, true))
    }
}

impl fmt::Debug for At {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Display::fmt(self, f)
    }
}

impl Serialize for At {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_str(self)
    }
}

impl<'de> Deserialize<'de> for At {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let text = String::deserialize(deserializer)?;
        Self::parse(&text).ok_or_else(|| serde::de::Error::custom("TIMESTAMP_INVALID"))
    }
}

impl ToSql for At {
    fn to_sql(&self, slot: Assign) -> rusqlite::Result<()> {
        self.stamp().to_sql(slot)
    }
}

impl FromSql for At {
    fn column_result(value: ValueRef<'_>) -> FromSqlResult<Self> {
        Self::parse(value.as_str()?).ok_or(FromSqlError::InvalidType)
    }
}

/// Today in Colombia.
pub fn today() -> NaiveDate {
    At::now().local_date()
}

const MONTHS: [&str; 12] =
    ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

/// `24 dic 2026`
pub fn date(value: NaiveDate) -> String {
    format!("{} {} {}", value.day(), MONTHS[value.month0() as usize], value.year())
}

/// `dic 2026`
pub fn month(value: NaiveDate) -> String {
    format!("{} {}", MONTHS[value.month0() as usize], value.year())
}

/// `24 dic 2026, 17:13` in Colombian time.
pub fn moment(value: At) -> String {
    format!("{}, {}", date(value.local_date()), value.local().format("%H:%M"))
}

thread_local! { static WHOLE: Cell<bool> = const { Cell::new(false) }; }

/// Runs `work` with every date written whole, for what somebody will read on another day, when
/// `hace 3 horas` is not true any more.
pub fn written_whole<T>(work: impl FnOnce() -> T) -> T {
    struct Before(bool);
    impl Drop for Before {
        fn drop(&mut self) {
            WHOLE.set(self.0);
        }
    }
    let _before = Before(WHOLE.replace(true));
    work()
}

/// Whether dates are being [written whole](written_whole).
pub fn whole() -> bool {
    WHOLE.get()
}

/// Distance in words: `hace 3 horas`, `en 2 días`.
pub fn relative(value: At, now: At) -> String {
    if whole() {
        return format!("el {}", moment(value));
    }
    let seconds = (value - now).num_seconds();
    let magnitude = seconds.unsigned_abs();
    let (count, one, many) = match magnitude {
        0..60 => {
            return if seconds > 0 { "en un momento".into() } else { "hace un momento".into() };
        }
        60..3600 => (magnitude / 60, "minuto", "minutos"),
        3600..86_400 => (magnitude / 3600, "hora", "horas"),
        86_400..2_592_000 => (magnitude / 86_400, "día", "días"),
        2_592_000..31_536_000 => (magnitude / 2_592_000, "mes", "meses"),
        _ => (magnitude / 31_536_000, "año", "años"),
    };
    let unit = if count == 1 { one } else { many };
    if seconds > 0 { format!("en {count} {unit}") } else { format!("hace {count} {unit}") }
}

/// Days left until a date, in words: `vence hoy`, `vence en 3 días`, `venció hace 2 días`.
pub fn due(value: NaiveDate, today: NaiveDate) -> String {
    if whole() {
        return format!("{} el {}", if value < today { "venció" } else { "vence" }, date(value));
    }
    match (value - today).num_days() {
        0 => "vence hoy".into(),
        1 => "vence mañana".into(),
        days if days > 1 => format!("vence en {days} días"),
        -1 => "venció ayer".into(),
        days => format!("venció hace {} días", -days),
    }
}

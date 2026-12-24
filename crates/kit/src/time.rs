use chrono::{DateTime, Datelike, FixedOffset, NaiveDate, SecondsFormat, SubsecRound, Utc};

/// Current instant at microsecond precision, the precision that is stored.
pub fn now() -> DateTime<Utc> {
    Utc::now().trunc_subsecs(6)
}

/// Storage format. Always six decimals so text order is time order.
pub fn stamp(value: DateTime<Utc>) -> String {
    value.to_rfc3339_opts(SecondsFormat::Micros, true)
}

/// Reads any stored timestamp, with or without decimals.
pub fn parse(value: &str) -> Option<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(value).ok().map(|value| value.with_timezone(&Utc))
}

/// Colombia keeps UTC-5 all year.
pub fn bogota(value: DateTime<Utc>) -> DateTime<FixedOffset> {
    value.with_timezone(&FixedOffset::west_opt(5 * 3600).expect("valid offset"))
}

/// Calendar date in Colombia.
pub fn today() -> NaiveDate {
    bogota(Utc::now()).date_naive()
}

const MONTHS: [&str; 12] =
    ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

/// `24 dic 2026`
pub fn date(value: NaiveDate) -> String {
    format!("{} {} {}", value.day(), MONTHS[value.month0() as usize], value.year())
}

/// `24 dic 2026, 17:13` in Colombian time.
pub fn moment(value: DateTime<Utc>) -> String {
    let local = bogota(value);
    format!("{}, {}", date(local.date_naive()), local.format("%H:%M"))
}

/// Distance from now in words: `hace 3 horas`, `en 2 días`.
pub fn relative(value: DateTime<Utc>, now: DateTime<Utc>) -> String {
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

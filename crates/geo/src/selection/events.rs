//! Road crashes: how many, how serious, when and where.

use chrono::{Datelike, Utc};
use traza_kit::Result;

use super::{Asked, Distribution, Outcome, Shape, Share, Tally, codes, total};

const FIRST_YEAR: i64 = 2015;

pub(super) fn read(asked: &Asked<'_>) -> Result<Outcome> {
    let layer = asked.layer;
    let last_year = i64::from(Utc::now().year());
    let mut count = 0_u64;
    let mut hours = [0_u64; 24];
    let mut years = vec![0_u64; (last_year - FIRST_YEAR + 1) as usize];
    let names = ["hour", "year", "weekday", "severity", "crash_class", "locality"];
    let (mut weekday, mut severity, mut class, mut locality) =
        (Tally::default(), Tally::default(), Tally::default(), Tally::default());
    asked.each(&names, |found| {
        count += 1;
        let slot = |value: Option<i64>, from: i64| {
            value.and_then(|value| usize::try_from(value - from).ok())
        };
        if let Some(hour) = slot(found.whole(0), 0).and_then(|hour| hours.get_mut(hour)) {
            *hour += 1;
        }
        if let Some(year) = slot(found.whole(1), FIRST_YEAR).and_then(|year| years.get_mut(year)) {
            *year += 1;
        }
        weekday.add(found.whole(2).map(|day| day.to_string()).as_deref(), 1.0);
        severity.add(found.text(3), 1.0);
        class.add(found.text(4), 1.0);
        locality.add(found.text(5), 1.0);
        Ok(())
    })?;
    let amount = |name, label, key| total(name, label, Some(severity.get(key)), "siniestros");
    let totals = vec![
        total("events", "Siniestros", Some(count as f64), "siniestros"),
        amount("fatal", "Con muertos", "CON MUERTOS"),
        amount("injury", "Con heridos", "CON HERIDOS"),
        amount("damage", "Solo daños", "SOLO DANOS"),
    ];
    let named = |tally: Tally, name: &str, label: &str, limit, sorted: bool| {
        let field = layer.known_field(name)?;
        let order = codes(field);
        let order = sorted.then_some(&order[..]);
        Ok::<_, traza_kit::Error>(tally.named(field, name, label, "siniestros", limit, order))
    };
    let bars = |name: &str, label: &str, items: Vec<Share>, note: Option<&str>| Distribution {
        name: name.into(),
        label: label.into(),
        kind: Shape::Histogram,
        unit: Some("siniestros".into()),
        items,
        missing: None,
        note: note.map(str::to_owned),
    };
    let by_hour = hours.iter().enumerate().map(|(hour, crashes)| Share {
        key: hour.to_string(),
        label: format!("{hour:02}"),
        value: *crashes as f64,
    });
    let by_year = (FIRST_YEAR..).zip(&years).map(|(year, crashes)| Share {
        key: year.to_string(),
        label: year.to_string(),
        value: *crashes as f64,
    });
    let distributions = vec![
        bars("hour", "Siniestros por hora", by_hour.collect(), None),
        named(weekday, "weekday", "Por día de la semana", 8, true)?,
        named(severity, "severity", "Por gravedad", 8, true)?,
        named(class, "crash_class", "Por clase", 12, false)?,
        bars(
            "year",
            "Siniestros por año",
            by_year.collect(),
            Some("Desde 2023 casi no se registran siniestros con solo daños."),
        ),
        named(locality, "locality", "Por localidad", 24, false)?,
    ];
    Ok(Outcome { count, totals, distributions, ..Outcome::default() })
}

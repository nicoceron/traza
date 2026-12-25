//! Building blocks of the cadastre: ground they cover, floors and basements.

use traza_kit::{Result, fmt};

use super::{Asked, Distribution, Outcome, Shape, Share, Statistic, Tally, grow, total};

/// First number of floors of each bar, and the end of the last one.
const FLOORS: [i64; 12] = [1, 2, 3, 4, 5, 6, 8, 11, 16, 21, 31, 151];
const FLOOR_NAMES: [&str; 11] =
    ["1", "2", "3", "4", "5", "6-7", "8-10", "11-15", "16-20", "21-30", "31+"];

pub(super) fn read(asked: &Asked<'_>) -> Result<Outcome> {
    let layer = asked.layer;
    let (mut count, mut ids) = (0_u64, asked.list());
    let (mut footprint, mut built) = (None, None);
    let mut floors: Vec<i64> = Vec::new();
    let (mut basements, mut cantilever, mut improvement) =
        (Tally::default(), Tally::default(), Tally::default());
    asked.each(&["floors", "basements", "cantilever", "improvement"], |found| {
        count += 1;
        grow(&mut footprint, found.area());
        if let Some(levels) = found.whole(0) {
            grow(&mut built, found.area() * levels as f64);
            floors.push(levels);
        }
        for (index, tally) in
            [&mut basements, &mut cantilever, &mut improvement].into_iter().enumerate()
        {
            tally.add(found.whole(index + 1).map(|value| value.to_string()).as_deref(), 1.0);
        }
        if let Some(ids) = &mut ids {
            ids.push(found.id());
        }
        Ok(())
    })?;
    floors.sort_unstable();
    let field = layer.known_field("floors")?;
    let known = floors.len() as u64;
    let statistic = Statistic {
        name: field.name.clone(),
        label: field.label.clone(),
        unit: field.unit.map(str::to_owned),
        count: known,
        missing: count - known,
        minimum: floors.first().map(|value| *value as f64),
        maximum: floors.last().map(|value| *value as f64),
        mean: (known > 0).then(|| floors.iter().sum::<i64>() as f64 / known as f64),
        median: median(&floors),
    };
    let flag = |tally: Tally, name: &str, label: &str| {
        let field = layer.known_field(name)?;
        Ok::<_, traza_kit::Error>(tally.named(
            field,
            name,
            label,
            "registros",
            3,
            Some(&["1", "0"]),
        ))
    };
    let distributions = vec![
        Distribution {
            name: "floors".into(),
            label: "Bloques por número de pisos".into(),
            kind: Shape::Histogram,
            unit: Some("registros".into()),
            items: FLOORS
                .windows(2)
                .zip(FLOOR_NAMES)
                .map(|(ends, name)| {
                    let below = |end: i64| floors.partition_point(|value| *value < end);
                    let value = (below(ends[1]) - below(ends[0])) as f64;
                    Share { key: name.into(), label: name.into(), value }
                })
                .collect(),
            missing: Some((count - known) as f64),
            note: None,
        },
        below_ground(basements),
        flag(cantilever, "cantilever", "Voladizos")?,
        flag(improvement, "improvement", "Mejoras sobre predio ajeno")?,
    ];
    Ok(Outcome {
        count,
        totals: vec![
            total("buildings", "Bloques de construcción", Some(count as f64), "registros"),
            total("footprint_m2", "Área de huella", footprint, "m²"),
            total("floor_area_m2", "Área construida estimada", built, "m²"),
            total("median_floors", "Pisos (mediana)", statistic.median, "pisos"),
        ],
        distributions,
        statistics: vec![statistic],
        ids,
        ..Outcome::default()
    })
}

/// Middle of a sorted list.
fn median(sorted: &[i64]) -> Option<f64> {
    let half = sorted.len() / 2;
    let high = *sorted.get(half)? as f64;
    let even = sorted.len().is_multiple_of(2);
    Some(if even { f64::midpoint(sorted[half - 1] as f64, high) } else { high })
}

fn below_ground(tally: Tally) -> Distribution {
    let mut rows = tally.ranked(8);
    rows.sort_by_key(|(key, _)| {
        (key.is_none(), key.as_ref().and_then(|key| key.parse::<i64>().ok()))
    });
    let items = rows.into_iter().map(|(key, value)| {
        let levels = key.as_ref().and_then(|key| key.parse::<i64>().ok());
        Share {
            key: key.unwrap_or_else(|| "unknown".into()),
            label: levels.map_or_else(|| "Sin dato".into(), |n| fmt::count(n, "sótano", "sótanos")),
            value,
        }
    });
    Distribution {
        name: "basements".into(),
        label: "Bloques por número de sótanos".into(),
        kind: Shape::Category,
        unit: Some("registros".into()),
        items: items.collect(),
        missing: None,
        note: None,
    }
}

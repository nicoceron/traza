//! What the census and the cadastre would say of each block of the invented neighbourhood.

use serde_json::{Map, Value, json};

use crate::{
    random::Random,
    town::{Block, Town},
};

/// Weights of the nine age groups of the census.
const AGES: [f64; 9] = [11.0, 13.0, 19.0, 17.0, 13.0, 12.0, 9.0, 4.5, 1.5];
/// Weights of the levels of education, in the order of the source.
const EDUCATION: [(&str, f64); 6] = [
    ("TP51PRIMAR", 21.0),
    ("TP51SECUND", 36.0),
    ("TP51SUPERI", 27.0),
    ("TP51POSTGR", 8.0),
    ("TP51_13_ED", 3.0),
    ("TP51_99_ED", 1.0),
];
const KINDS_OF_HOME: [f64; 6] = [38.0, 57.0, 4.0, 0.1, 0.1, 0.8];
const OCCUPANCY: [f64; 4] = [86.0, 4.0, 3.0, 7.0];

type Row = (Map<String, Value>, Value);

fn row(values: Value, geometry: Value) -> Row {
    let Value::Object(values) = values else { unreachable!("a row is an object") };
    (values, geometry)
}

/// One row of the census for each block. A few have nothing published, as in the real one.
pub fn census(town: &Town, city: &str, random: &mut Random) -> Vec<Row> {
    let blocks = town.blocks.iter();
    blocks
        .map(|block| {
            let people = residents(block, random);
            let mut values = counts(block, people, random);
            if block.id % 97 == 13 {
                // The source writes a negative number where it keeps a figure to itself.
                let homes = |name: &str| name == "TVIVIENDA" || name.starts_with("TP14");
                for (_, value) in values.iter_mut().filter(|(name, _)| !homes(name)) {
                    *value = (-99).into();
                }
                values.insert("TP16_HOG".into(), Value::Null);
            }
            values.insert("COD_DANE_A".into(), format!("{city}1000000{:08}", block.id).into());
            (values, town.block(block))
        })
        .collect()
}

/// Homes and people that fit in a block.
fn residents(block: &Block, random: &mut Random) -> (i64, i64) {
    let lived_in = match block.usage {
        "Residencial" => 0.92,
        "Comercio y oficinas" => 0.3,
        "Industrial" | "Bodegas" => 0.03,
        _ => 0.0,
    };
    let covered = if block.floors > 8.0 { 0.34 } else { 0.6 };
    let homes = block.ground * covered * block.floors * lived_in / random.between(64.0, 170.0);
    let homes = homes.round() as i64;
    (homes, (homes as f64 * random.between(2.3, 3.1)).round() as i64)
}

fn counts(block: &Block, (homes, people): (i64, i64), random: &mut Random) -> Map<String, Value> {
    let mut values = Map::new();
    let mut put = |name: String, value: i64| {
        values.insert(name, value.into());
    };
    put("TP27_PERSO".into(), people);
    put("TVIVIENDA".into(), homes);
    put("TP16_HOG".into(), (homes as f64 * 0.93).round() as i64);
    let sex = random.split(people, &[47.5, 52.5]);
    put("TP32_1_SEX".into(), sex[0]);
    put("TP32_2_SEX".into(), sex[1]);
    for (index, count) in (1..).zip(random.split(people, &AGES)) {
        put(format!("TP34_{index}_EDA"), count);
    }
    let taught = random.split((people as f64 * 0.94).round() as i64, &EDUCATION.map(|(_, w)| w));
    for ((name, _), count) in EDUCATION.iter().zip(taught) {
        put((*name).into(), count);
    }
    for (index, count) in (1..).zip(random.split(homes, &KINDS_OF_HOME)) {
        put(format!("TP14_{index}_TIP"), count);
    }
    let occupied = random.split(homes, &OCCUPANCY);
    for (index, count) in (1..).zip(&occupied) {
        put(format!("TP15_{index}_OCU"), *count);
    }
    let usual: f64 = block.stratum.parse().ok().filter(|s| (1.0..=6.0).contains(s)).unwrap_or(3.0);
    let near = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 9.0].map(|stratum: f64| {
        if stratum > 6.0 { 2.0 } else { 100.0 * (-3.2 * (stratum - usual).abs()).exp() }
    });
    for (stratum, count) in [1, 2, 3, 4, 5, 6, 9].into_iter().zip(random.split(occupied[0], &near))
    {
        put(format!("TP19_EE_E{stratum}"), count);
    }
    let served = [
        ("TP19_EE_1", 1.0),
        ("TP19_ACU_1", 0.99),
        ("TP19_ALC_1", 0.985),
        ("TP19_GAS_1", 0.9),
        ("TP19_RECB1", 0.99),
        ("TP19_INTE1", 0.34 + 0.13 * (usual - 1.0)),
    ];
    for (name, part) in served {
        put(name.into(), (occupied[0] as f64 * part).round() as i64);
    }
    values
}

/// Reference value of the ground, higher near the centre and along the avenues.
pub fn values(town: &Town, random: &mut Random) -> Vec<Row> {
    let blocks = town.blocks.iter();
    blocks
        .map(|block| {
            let away = block.middle[0].hypot(block.middle[1]);
            let trade = if block.usage == "Comercio y oficinas" { 1.45 } else { 1.0 };
            let price = (5_400_000.0 - 3_900.0 * away).max(1_150_000.0) * trade;
            let price = (price * random.between(0.86, 1.14) / 10_000.0).round() * 10_000.0;
            let price = match block.id % 83 {
                7 => json!(-99),
                11 => Value::Null,
                _ => json!(price),
            };
            let code = format!("00{:07}", block.id);
            let shape = town.block(block);
            row(json!({"MANCODIGO": code, "V_REF": price}), shape)
        })
        .collect()
}

pub fn usage(town: &Town) -> Vec<Row> {
    let blocks = town.blocks.iter();
    blocks
        .map(|block| {
            let usage = if block.id % 89 == 5 { Value::Null } else { block.usage.into() };
            let code = format!("00{:07}", block.id);
            row(json!({"MANCODIGO": code, "GRUPOUSOECON": usage}), town.block(block))
        })
        .collect()
}

pub fn strata(town: &Town) -> Vec<Row> {
    let blocks = town.blocks.iter();
    blocks
        .map(|block| {
            let code = format!("00{:07}", block.id);
            row(json!({"CODIGO_MANZANA": code, "ESTRATO": block.stratum}), town.block(block))
        })
        .collect()
}

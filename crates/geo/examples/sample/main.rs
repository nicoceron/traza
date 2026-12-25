//! `cargo run -p traza-geo --example sample` writes the sample layers again.
//!
//! Two invented neighbourhoods stand over the centres of Bogotá and Medellín, and 112 invented
//! zones over the first city. Their rows go through the same builder as a real source, so the
//! files hold sealed editions with everything a real one has: repaired outlines, values nobody
//! published and records left out for a reason. Run it after changing the definition of a layer,
//! or the sample of that layer is refused as a retired edition.

mod blocks;
mod ground;
mod random;
mod things;
mod town;

use std::{fs, path::Path, sync::Arc};

use chrono::TimeDelta;
use serde_json::{Map, Value, json};
use traza_geo::{
    builder::{Draft, Published},
    layers,
    manifest::{Acquisition, Join},
};
use traza_kit::{At, Error, Result, digest};
use traza_net::{
    Access, Lake, Net, NetConfig, Select,
    lake::{Kind, LocalTable},
};

use crate::{
    random::Random,
    town::{Place, Town},
};

type Row = (Map<String, Value>, Value);

const BOGOTA: Place = [-74.0817, 4.6097];
const MEDELLIN: Place = [-75.5736, 6.2442];
/// When the samples were "read".
const DAY: &str = "2026-12-01T06:00:00Z";

fn main() -> Result<()> {
    let folder = std::env::temp_dir().join(format!("traza-geo-sample-{}", std::process::id()));
    let net = Net::new(NetConfig {
        cache: folder.join("cache"),
        access: Access::Off,
        hosts: Vec::new(),
        reroute: Vec::new(),
    })?;
    let lake = Lake::new(Arc::new(net), folder.join("lake"), None);
    for (index, (id, rows)) in layers_of_the_sample().into_iter().enumerate() {
        publish(&lake, id, rows, index as i64)?;
    }
    let target = Path::new(env!("CARGO_MANIFEST_DIR")).join("sample");
    fs::create_dir_all(&target)?;
    for table in lake.downloaded()? {
        let name = table.manifest.dataset.replace("-20261201T", "@");
        let name = name.split('@').next().unwrap_or_default();
        let text = written(&table)?;
        println!("{name}: {} rows, {} kB", table.manifest.rows, text.len() / 1000);
        fs::write(target.join(format!("{name}.json")), text)?;
    }
    fs::remove_dir_all(&folder)?;
    Ok(())
}

fn layers_of_the_sample() -> Vec<(&'static str, Vec<Row>)> {
    let town = Town::new(BOGOTA, 14.0, (17, 17), Some(5), true, &mut Random(11));
    let other = Town::new(MEDELLIN, -21.0, (13, 11), None, false, &mut Random(23));
    let stream = town.stream.map(|index| town.columns[index]);
    let stream = stream.map_or(0.0, |strip| f64::midpoint(strip.from, strip.to));
    let south = town.rows.first().map_or(0.0, |row| row.from) - 60.0;
    let north = town.rows.last().map_or(0.0, |row| row.to) + 60.0;
    let east = town.columns.last().map_or(0.0, |column| column.to);
    vec![
        ("bogota-population-upz-2026", ground::zones(&mut Random(3))),
        ("bogota-census-2018", blocks::census(&town, "11001", &mut Random(31))),
        ("bogota-buildings", things::buildings(&town, &mut Random(37))),
        ("bogota-crashes", things::crashes(&town, 620, &mut Random(41))),
        ("bogota-land-value-2026", blocks::values(&town, &mut Random(43))),
        ("bogota-land-use-2026", blocks::usage(&town)),
        ("bogota-stratification", blocks::strata(&town)),
        ("bogota-hazard-flood", ground::flood(&town, stream, [south, north])),
        ("bogota-hazard-ponding", ground::ponding(&town, &mut Random(47))),
        ("bogota-hazard-landslide", ground::landslide(&town, east, [south, north])),
        ("bogota-hazard-torrential", ground::torrential(&town, stream, north, &mut Random(53))),
        ("bogota-facilities-2025", things::facilities(&town, &mut Random(59))),
        ("medellin-census-2018", blocks::census(&other, "05001", &mut Random(61))),
    ]
}

fn publish(lake: &Lake, id: &str, rows: Vec<Row>, index: i64) -> Result<()> {
    let layer = layers::find(id).ok_or_else(|| Error::internal(format!("no layer {id}")))?;
    let start = At::parse(DAY).ok_or_else(|| Error::internal("the day is not a moment"))?;
    let second = |after: i64| start + TimeDelta::seconds(index * 600 + after);
    let mut draft = Draft::begin(lake, layer, second(60))?.as_sample();
    let page: Vec<Published> = (1..)
        .zip(rows)
        .map(|(id, (properties, geometry))| Published { id: Some(id), properties, geometry })
        .collect();
    draft.add(&page)?;
    let acquisition = Acquisition {
        source_metadata_sha256: digest(&json!({"muestra": id})),
        count_before: draft.rows(),
        count_after: draft.rows(),
        pages: 1,
        page_receipts_sha256: digest(&json!({"muestra": id, "filas": draft.rows()})),
        retrieved_from: second(0),
        retrieved_to: second(45),
    };
    let join = layer.table.map(|table| Join::new(table, layer, &acquisition)).transpose()?;
    draft.finish(acquisition, join)?.publish()?;
    Ok(())
}

/// A table as a sample file, one row in each line.
fn written(table: &LocalTable) -> Result<String> {
    let columns = &table.manifest.columns;
    let kinds: Vec<Value> = columns
        .iter()
        .map(|(name, kind)| {
            let kind = match kind {
                Kind::Number => "number",
                Kind::Date => "date",
                Kind::Flag => "checkbox",
                Kind::Text => "text",
                Kind::Json => "json",
            };
            json!([name, kind])
        })
        .collect();
    let mut rows = Vec::new();
    let select = Select::from(&table.manifest.dataset)
        .columns(columns.iter().map(|(name, _)| name))
        .asc("rowid");
    table.walk(&select, |row| {
        let mut values = Map::new();
        for (index, (name, _)) in columns.iter().enumerate() {
            let number =
                || row.integer(index).map(Value::from).or(row.number(index).map(Value::from));
            if let Some(value) = row.text(index).map(Value::from).or_else(number) {
                values.insert(name.clone(), value);
            }
        }
        rows.push(Value::Object(values).to_string());
        Ok(())
    })?;
    let index: &[&str] =
        if columns.iter().any(|(name, _)| name == "cell") { &["cell"] } else { &[] };
    Ok(format!(
        "{{\"dataset\": {}, \"name\": {},\n\"columns\": {},\n\"index\": {},\n\"rows\": [\n{}\n]}}\n",
        json!(table.manifest.dataset),
        json!(table.manifest.name),
        Value::Array(kinds),
        json!(index),
        rows.join(",\n"),
    ))
}

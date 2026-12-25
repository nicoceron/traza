//! How much of the catalogue the model understands, and samples to judge it by eye.
//!
//! `cargo run --release -p traza-atlas --example audit -- names|unsure|sample [N] [seed]`

use std::collections::HashMap;

use rayon::prelude::*;
use traza_atlas::{column, column::Sure, model::model, source};

fn main() {
    let mut args = std::env::args().skip(1);
    let show = args.next().unwrap_or_default();
    let limit: usize = args.next().and_then(|n| n.parse().ok()).unwrap_or(60);
    let seed: usize = args.next().and_then(|n| n.parse().ok()).unwrap_or(7);
    let started = std::time::Instant::now();
    let tables = source::tables().expect("catalogue");
    println!("read {} tables in {:?}", tables.len(), started.elapsed());
    let model = model();
    let mut count: HashMap<Sure, usize> = HashMap::new();
    let mut unsure: HashMap<String, (usize, String)> = HashMap::new();
    let mut lines = Vec::new();
    let meanings: Vec<Vec<column::Meaning>> = tables
        .par_iter()
        .map(|table| table.cols.iter().map(|col| column::read(model, col)).collect())
        .collect();
    println!("understood in {:?}", started.elapsed());
    for (table, meanings) in tables.iter().zip(&meanings) {
        for (col, meaning) in table.cols.iter().zip(meanings) {
            *count.entry(meaning.sure).or_default() += 1;
            let target = format!(
                "{}.{}{}",
                meaning.thing.map_or("*", |thing| thing.id),
                meaning.says.map_or("?", |says| says.id),
                if meaning.detail.is_empty() { String::new() } else { format!("@{}", meaning.detail) }
            );
            if meaning.sure <= Sure::Likely {
                let entry = unsure
                    .entry(col.name.to_lowercase())
                    .or_insert_with(|| (0, format!("{target} {:?}", meaning.why)));
                entry.0 += 1;
            }
            lines.push(format!("{} [{}] => {target} {:?}", col.name, col.kind.label(), meaning.sure));
        }
    }
    println!("{count:?} in {:?}", started.elapsed());
    match show.as_str() {
        "unsure" => {
            let mut list: Vec<_> = unsure.into_iter().collect();
            list.sort_by(|a, b| b.1.0.cmp(&a.1.0).then(a.0.cmp(&b.0)));
            for (name, (times, target)) in list.into_iter().take(limit) {
                println!("{times} {name} => {target}");
            }
        }
        "sample" => {
            let step = lines.len() / limit;
            lines.iter().skip(seed % step).step_by(step).for_each(|line| println!("{line}"));
        }
        _ => {}
    }
}

//! Tries the search and the plans: `cargo run -p traza-atlas --example find contratos bogotá`.

use std::time::Instant;

use traza_atlas::{atlas::atlas, plan::Bring};

fn main() {
    let start = Instant::now();
    let atlas = atlas().expect("catalogue");
    println!("{} entries in {:?}", atlas.entries.len(), start.elapsed());
    let query = std::env::args().skip(1).collect::<Vec<_>>().join(" ");
    if let Some((table, reading, plan)) = atlas.table(&query) {
        println!("{:?} {} pages {} bytes {:?}", plan.bring, plan.pages, plan.bytes, plan.every);
        for (name, value) in plan.requests(table, reading).into_iter().flatten() {
            println!("{name}={value}");
        }
        let at = atlas.entry(&query).map(|entry| entry.at);
        if let Some(traza_atlas::atlas::At::Table(at)) = at {
            for join in atlas.joins(at) {
                println!("{} {}", join.hub.label, join.total);
                for other in join.best {
                    let other = &atlas.entries[other];
                    println!("    {} {} ({})", other.id, other.title, other.publisher);
                }
            }
        }
        return;
    }
    if query.is_empty() {
        let mut brings = std::collections::BTreeMap::new();
        for (plan, table) in atlas.plans.iter().zip(&atlas.tables) {
            let name = match &plan.bring {
                Bring::Companies { .. } => "companies".to_owned(),
                Bring::Totals { by } => format!("totals by {}", by.len()),
                other => format!("{other:?}"),
            };
            let sum: &mut (usize, i64, u64, i64) = brings.entry(name).or_default();
            *sum = (sum.0 + 1, sum.1 + table.rows, sum.2 + plan.bytes, sum.3 + plan.pages);
        }
        for (name, (tables, rows, bytes, pages)) in brings {
            println!("{name}: {tables} tables, {rows} rows, {} GB, {pages} requests", bytes >> 30);
        }
        return;
    }
    let start = Instant::now();
    let Some((scores, partial)) = atlas.score(&query) else { return };
    let mut list: Vec<_> = scores.into_iter().collect();
    list.sort_by(|a, b| b.1.total_cmp(&a.1));
    println!("{} found in {:?}, partial {partial}", list.len(), start.elapsed());
    for (at, score) in list.into_iter().take(15) {
        let entry = &atlas.entries[at];
        let class = entry.record.map_or("-", |record| record.id);
        println!("{score:6.1} {:?} {} | {} | {class}", entry.sort(), entry.title, entry.publisher);
    }
}

//! How much of the catalogue the model understands, and lists to judge it by eye.
//!
//! `cargo run -p traza-atlas --example audit -- unsure|top|sample|classes|loose|table [N] [seed]`

use std::collections::HashMap;

use rayon::prelude::*;
use traza_atlas::{
    column::Sure,
    model::model,
    source::{self, Table},
    table::{self, Privacy, Reading},
};

struct Seen<'a> {
    times: usize,
    target: String,
    how: String,
    table: &'a Table,
    about: &'a str,
}

fn main() {
    let mut args = std::env::args().skip(1);
    let show = args.next().unwrap_or_default();
    let next = args.next().unwrap_or_default();
    let limit: usize = next.parse().unwrap_or(60);
    let seed: usize = args.next().and_then(|n| n.parse().ok()).unwrap_or(7);
    let started = std::time::Instant::now();
    let tables = source::tables().expect("catalogue");
    let model = model();
    let readings: Vec<Reading> = tables.par_iter().map(|table| table::read(model, table)).collect();
    let mut sure: HashMap<Sure, usize> = HashMap::new();
    let mut privacy: HashMap<Privacy, usize> = HashMap::new();
    let mut names: HashMap<String, Seen> = HashMap::new();
    let mut lines = Vec::new();
    for (table, reading) in tables.iter().zip(&readings) {
        for (col, mapped) in table.cols.iter().zip(&reading.columns) {
            *sure.entry(mapped.sure).or_default() += 1;
            *privacy.entry(mapped.privacy).or_default() += 1;
            let how = format!("{:?} {:?} {:?}", mapped.sure, mapped.why, mapped.privacy);
            let key = format!("{} [{}]", col.name.to_lowercase().trim(), col.kind.label());
            let entry = names.entry(key).or_insert_with(|| Seen {
                times: 0,
                target: mapped.target.clone(),
                how: how.clone(),
                table,
                about: "",
            });
            entry.times += 1;
            if entry.about.len() < col.about.len() && col.about.len() < 400 {
                entry.about = &col.about;
            }
            lines.push(format!("{} [{}] => {} {how}", col.name, col.kind.label(), mapped.target));
        }
    }
    let classed = readings.iter().filter(|reading| reading.record.is_some()).count();
    println!(
        "{sure:?} {privacy:?} {classed} of {} tables in {:?}",
        tables.len(),
        started.elapsed()
    );
    match show.as_str() {
        "unsure" | "top" => {
            let mut list: Vec<_> = names.into_iter().collect();
            if show == "unsure" {
                list.retain(|(_, seen)| !seen.how.starts_with("Rule"));
            }
            list.sort_by(|a, b| b.1.times.cmp(&a.1.times).then(a.0.cmp(&b.0)));
            for (name, seen) in list.into_iter().skip(seed.saturating_sub(7)).take(limit) {
                let title: String = seen.table.name.chars().take(48).collect();
                let about: String = seen.about.chars().take(90).collect();
                println!(
                    "{} {name} => {} | {} | {title} | {about}",
                    seen.times, seen.target, seen.how
                );
            }
        }
        "sample" => {
            let step = (lines.len() / limit).max(1);
            lines.iter().skip(seed % step).step_by(step).for_each(|line| println!("{line}"));
        }
        "classes" => {
            let mut count: HashMap<&str, (usize, usize, i64)> = HashMap::new();
            for (table, reading) in tables.iter().zip(&readings) {
                let entry =
                    count.entry(reading.record.map_or("ninguna", |record| record.id)).or_default();
                entry.0 += 1;
                entry.1 += usize::from(reading.sure == Sure::Likely);
                entry.2 += table.rows;
            }
            let mut list: Vec<_> = count.into_iter().collect();
            list.sort_by(|a, b| b.1.0.cmp(&a.1.0).then(a.0.cmp(b.0)));
            for (class, (times, unsure, rows)) in list {
                println!("{class}: {times} tablas, {unsure} por revisar, {rows} filas");
            }
        }
        // Titles of one class, or of the tables without a class.
        "class" | "loose" => {
            let seed = if show == "loose" { limit } else { seed };
            let of = |reading: &Reading| match show.as_str() {
                "loose" => reading.record.is_none(),
                _ => reading.record.is_some_and(|record| record.id == next),
            };
            let mut list: Vec<_> =
                tables.iter().zip(&readings).filter(|(_, reading)| of(reading)).collect();
            println!("{} tables", list.len());
            if seed > 1000 {
                list.sort_by_key(|(table, _)| std::cmp::Reverse(table.rows));
            }
            for (table, reading) in list.iter().step_by((list.len() / seed.max(1)).max(1)) {
                let cols: Vec<&str> =
                    table.cols.iter().take(6).map(|col| col.name.trim()).collect();
                let title: String = table.name.chars().take(100).collect();
                let cols: String = cols.join("; ").chars().take(110).collect();
                println!("{} {:?} {} {title} << {cols}", table.id, reading.sure, table.rows);
            }
        }
        // Tables at random with their class, to judge how often it is right.
        "judge" => {
            let mut list: Vec<_> = tables.iter().zip(&readings).collect();
            list.sort_by_key(|(table, _)| {
                table
                    .id
                    .bytes()
                    .fold(seed as u64, |sum, b| sum.wrapping_mul(1_000_003) ^ u64::from(b))
            });
            for (table, reading) in list.into_iter().take(limit) {
                let title = table.name.split_whitespace().collect::<Vec<_>>().join(" ");
                let title: String = title.chars().take(110).collect();
                println!(
                    "{} {} | {title}",
                    table.id,
                    reading.record.map_or("ninguna", |record| record.id)
                );
            }
        }
        // The class of every table, to compare two versions of the model.
        "kinds" => {
            for (table, reading) in tables.iter().zip(&readings) {
                println!(
                    "{}\t{}\t{:?}\t{}\t{}\t{:?}\t{:?}",
                    table.id,
                    reading.record.map_or("ninguna", |record| record.id),
                    reading.sure,
                    reading.people,
                    table.name.split_whitespace().collect::<Vec<_>>().join(" "),
                    reading.place,
                    reading.time,
                );
            }
        }
        // Every column in one line, to compare two versions of the model.
        "dump" => {
            for (table, reading) in tables.iter().zip(&readings) {
                for (col, mapped) in table.cols.iter().zip(&reading.columns) {
                    println!(
                        "{}\t{}\t{}\t{}\t{}\t#{}\t{:?}\t{:?}\t{}\t{}",
                        table.id,
                        col.field,
                        col.name.split_whitespace().collect::<Vec<_>>().join(" "),
                        col.kind.label(),
                        mapped.target,
                        mapped.convert,
                        mapped.sure,
                        mapped.privacy,
                        mapped.hub().unwrap_or_default(),
                        col.about.split_whitespace().take(14).collect::<Vec<_>>().join(" "),
                    );
                }
            }
        }
        // How a name is read, and how each class scores for a table.
        "words" => println!("{:?}", model.vocabulary.read(&next)),
        "why" => {
            for table in tables.iter().filter(|table| table.id == next) {
                let meanings: Vec<_> = table
                    .cols
                    .iter()
                    .map(|col| traza_atlas::column::read(model, &col.name, col))
                    .collect();
                for score in traza_atlas::class::scores(model, table, &meanings).iter().take(5) {
                    println!(
                        "{} {:.1} title {:.1} share {:.2}",
                        score.record.id, score.total, score.title, score.share
                    );
                }
            }
        }
        "table" => {
            for (table, reading) in
                tables.iter().zip(&readings).filter(|(table, _)| table.id == next)
            {
                println!("{} — {}", table.name, table.about);
                println!(
                    "{:?} {:?} people={} {:?} {:?}",
                    reading.record.map(|record| record.id),
                    reading.sure,
                    reading.people,
                    reading.place,
                    reading.time
                );
                for (col, mapped) in table.cols.iter().zip(&reading.columns) {
                    println!(
                        "  {} [{}] => {} #{} {:?} {:?} {:?} {}",
                        col.name,
                        col.kind.label(),
                        mapped.target,
                        mapped.convert,
                        mapped.unit,
                        mapped.sure,
                        mapped.privacy,
                        mapped.hub().unwrap_or("")
                    );
                }
            }
        }
        _ => {}
    }
}

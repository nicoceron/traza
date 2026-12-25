//! A second opinion on the class of every table, to find where the rules may be wrong.
//!
//! It learns which words, columns and publishers go with each class from the rest of the
//! catalogue and lists the tables where that disagrees with the rules.
//! `cargo run -p traza-atlas --example cross -- [N]`

use std::collections::{HashMap, HashSet};

use rayon::prelude::*;
use traza_atlas::{class, column, model::model, source, table};

type Features = HashSet<String>;

struct Case {
    rule: &'static str,
    features: Features,
}

fn main() {
    let limit: usize = std::env::args().nth(1).and_then(|n| n.parse().ok()).unwrap_or(200);
    let tables = source::tables().expect("catalogue");
    let model = model();
    let cases: Vec<Case> = tables
        .par_iter()
        .map(|table| {
            let reading = table::read(model, table);
            let mut features: Features = HashSet::new();
            for word in model.vocabulary.read(&table.name) {
                if word.text.len() > 2 && !word.text.chars().all(|c| c.is_ascii_digit()) {
                    features.insert(format!("t:{}", word.text));
                    // The title is worth more than one column.
                    features.insert(format!("T:{}", word.text));
                }
            }
            for word in model.vocabulary.read(table.publisher.as_deref().unwrap_or_default()) {
                features.insert(format!("o:{}", word.text));
            }
            for mapped in &reading.columns {
                if let (Some(thing), Some(says)) = (mapped.thing, mapped.says) {
                    features.insert(format!("c:{}.{}", thing.id, says.id));
                }
            }
            for tag in &table.tags {
                features.insert(format!("g:{}", tag.to_lowercase()));
            }
            Case { rule: reading.record.map_or("ninguna", |record| record.id), features }
        })
        .collect();
    let mut size: HashMap<&str, f64> = HashMap::new();
    let mut seen: HashMap<&str, HashMap<&str, f64>> = HashMap::new();
    for case in &cases {
        *size.entry(case.rule).or_default() += 1.0;
        for feature in &case.features {
            *seen.entry(feature).or_default().entry(case.rule).or_default() += 1.0;
        }
    }
    let all = cases.len() as f64;
    let mut list: Vec<(f64, usize, &str)> = cases
        .par_iter()
        .enumerate()
        .filter_map(|(at, case)| {
            let score = |class: &str| {
                let own = f64::from(u8::from(class == case.rule));
                let size = size[class] - own;
                if size < 3.0 {
                    return f64::NEG_INFINITY;
                }
                let evidence: f64 = case
                    .features
                    .iter()
                    .map(|feature| {
                        let classes = &seen[feature.as_str()];
                        let here = classes.get(class).copied().unwrap_or(0.0) - own;
                        let total = classes.values().sum::<f64>() - 1.0;
                        // How much more likely here than in the whole catalogue.
                        ((here + 0.5 * (total + 1.0) / all) / (size + 0.5)).ln()
                            - ((total + 1.0) / all).ln()
                    })
                    .map(|gain| gain.clamp(-2.5, 5.0))
                    .sum();
                evidence + 0.3 * (size / all).ln()
            };
            let mut scores: Vec<(f64, &str)> = size
                .keys()
                .filter(|class| **class != "ninguna")
                .map(|class| (score(class), *class))
                .collect();
            scores.sort_by(|a, b| b.0.total_cmp(&a.0));
            let (best, other) = *scores.first()?;
            let own = if case.rule == "ninguna" { best - 6.0 } else { score(case.rule) };
            (other != case.rule).then_some((best - own, at, other))
        })
        .collect();
    list.sort_by(|a, b| b.0.total_cmp(&a.0));
    println!("{} of {} tables in doubt", list.len(), cases.len());
    for (gap, at, other) in list.into_iter().take(limit) {
        let table = &tables[at];
        let meanings: Vec<_> =
            table.cols.iter().map(|col| column::read(model, &col.name, col)).collect();
        let scores = class::scores(model, table, &meanings);
        let second = scores.get(1).map_or("", |score| score.record.id);
        let title: String =
            table.name.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(92).collect();
        println!("{gap:.0} {} {} ? {other} ({second}) | {title}", table.id, cases[at].rule);
    }
}

//! How the geographic records and services were read: `layers`, `layers class <id> [N]`,
//! `layers loose [N]`, `layers terms`, `layers find <text>`.

use std::{collections::HashMap, env, time::Instant};

use rayon::prelude::*;
use traza_atlas::{
    column::Sure,
    layer::{self, From},
    model::model,
    source,
};

fn main() {
    let (layers, texts) = source::layers().expect("catalogue");
    let start = Instant::now();
    let model = model();
    let read: Vec<_> = layers.par_iter().map(|one| layer::read(model, one, &texts)).collect();
    println!("{} layers in {:?}", layers.len(), start.elapsed());
    let args: Vec<String> = env::args().skip(1).collect();
    let words: Vec<&str> = args.iter().map(String::as_str).collect();
    let count = |list: &mut HashMap<String, usize>, key: String| *list.entry(key).or_default() += 1;
    let show = |at: usize| {
        let (one, read) = (&layers[at], &read[at]);
        println!(
            "{:<16} {:<8} {:<22} {:>7} {:>5} {:<13} {} <= {}",
            read.record.map_or("-", |record| record.id),
            format!("{:?}", read.sure),
            read.place.map(|place| place.full()).unwrap_or_default(),
            read.scale.map(|scale| scale.to_string()).unwrap_or_default(),
            read.year.map(|year| year.to_string()).unwrap_or_default(),
            read.terms.id(),
            read.title.chars().take(110).collect::<String>(),
            one.name.chars().take(90).collect::<String>(),
        );
    };
    match words.as_slice() {
        ["class", id, rest @ ..] => {
            let limit = rest.first().and_then(|n| n.parse().ok()).unwrap_or(40);
            let fits = |at: &usize| read[*at].record.map_or("-", |record| record.id) == *id;
            let found: Vec<usize> = (0..layers.len()).filter(fits).collect();
            println!("{} layers", found.len());
            let step = (found.len() / limit).max(1);
            found.iter().step_by(step).take(limit).for_each(|at| show(*at));
        }
        ["loose", rest @ ..] => {
            let limit = rest.first().and_then(|n| n.parse().ok()).unwrap_or(60);
            let mut found: Vec<usize> = (0..layers.len())
                .filter(|at| matches!(read[*at].sure, Sure::Literal | Sure::Likely))
                .collect();
            println!("{} layers", found.len());
            found.sort_by_key(|at| read[*at].title.clone());
            let step = (found.len() / limit).max(1);
            found.iter().step_by(step).take(limit).for_each(|at| show(*at));
        }
        ["find", text] => {
            let found = |at: &usize| layers[*at].name.to_lowercase().contains(&text.to_lowercase());
            (0..layers.len()).filter(found).take(60).for_each(show);
        }
        _ => {
            let (mut classes, mut terms, mut ways) =
                (HashMap::new(), HashMap::new(), HashMap::new());
            let (mut placed, mut scaled, mut dated, mut sure) = (0, 0, 0, HashMap::new());
            for (one, read) in layers.iter().zip(&read) {
                let class = read.record.map_or("-", |record| record.id);
                count(
                    &mut classes,
                    format!("{class}{}", if read.background { " (fondo)" } else { "" }),
                );
                count(&mut terms, format!("{:?} {}", one.from, read.terms.label()));
                count(&mut sure, format!("{:?} {:?}", one.from, read.sure));
                let best = read.ways.first();
                let best = best.map_or("nada".to_owned(), |way| {
                    format!("{}{}", way.by.label(), if way.public { "" } else { " (interno)" })
                });
                count(&mut ways, format!("{:?} {best}", one.from));
                placed += usize::from(read.place.is_some());
                scaled += usize::from(read.scale.is_some());
                dated += usize::from(read.year.is_some());
            }
            println!("lugar {placed}, escala {scaled}, año {dated}");
            for list in [classes, terms, ways, sure] {
                let mut list: Vec<_> = list.into_iter().collect();
                list.sort_by_key(|(key, times)| (std::cmp::Reverse(*times), key.clone()));
                println!(
                    "{}",
                    list.iter().map(|(k, n)| format!("{k} {n}")).collect::<Vec<_>>().join(" | ")
                );
            }
            let missing: Vec<&str> = layers
                .iter()
                .zip(&read)
                .filter(|(one, read)| {
                    one.from == From::Service && read.record.is_none() && !read.background
                })
                .map(|(one, _)| one.name.as_str())
                .collect();
            println!("servicios sin clase: {missing:?}");
        }
    }
}

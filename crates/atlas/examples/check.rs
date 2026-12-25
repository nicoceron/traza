//! Helps to check tables by hand, for `model/columns.txt`.
//!
//! `check pending [N] [skip]` lists the most useful tables that nobody has read yet.
//! `check <table>…` prints each column with its reading beside what its publisher explains.

use traza_atlas::{
    atlas::{Atlas, atlas},
    column::Sure,
    model::model,
    table::Privacy,
};
use traza_kit::text::excerpt;

fn main() {
    let asked: Vec<String> = std::env::args().skip(1).collect();
    let atlas = atlas().expect("catalogue");
    match asked.split_first() {
        Some((what, rest)) if what == "pending" => {
            let number = |at: usize, usual: usize| {
                rest.get(at).and_then(|text| text.parse().ok()).unwrap_or(usual)
            };
            pending(atlas, number(0, 60), number(1, 0));
        }
        Some(_) => asked.iter().for_each(|id| table(atlas, id)),
        None => eprintln!("check pending [N] [skip] | check <table>…"),
    }
}

fn pending(atlas: &Atlas, limit: usize, skip: usize) {
    let mut tables: Vec<usize> = (0..atlas.tables.len())
        .filter(|at| model().checked(&atlas.tables[*at].id).is_none())
        .collect();
    let use_of = |at: &usize| {
        let table = &atlas.tables[*at];
        (1.0 + table.views as f64).ln() + (1.0 + table.rows as f64).ln()
    };
    tables.sort_by(|a, b| use_of(b).total_cmp(&use_of(a)));
    for at in tables.into_iter().skip(skip).take(limit) {
        let (table, reading) = (&atlas.tables[at], &atlas.readings[at]);
        let class = reading.record.map_or("ninguna", |record| record.id);
        println!(
            "{} {class} {} cols {} rows {} views | {} | {}",
            table.id,
            table.cols.len(),
            table.rows,
            table.views,
            excerpt(&table.name, 80),
            excerpt(&atlas.entries[at].publisher, 50),
        );
    }
}

fn table(atlas: &Atlas, id: &str) {
    let Some((table, reading, _)) = atlas.table(id) else {
        return eprintln!("{id} is not a table");
    };
    let class = reading.record.map_or("ninguna", |record| record.id);
    let people = if reading.people { " people" } else { "" };
    println!("\n{id} {class}{people} {} rows | {}", table.rows, table.name.trim());
    println!("  «{}»", excerpt(&table.about, 400));
    for (column, mapped) in table.cols.iter().zip(&reading.columns) {
        let sure = match mapped.sure {
            Sure::Checked | Sure::Rule => "",
            Sure::Likely => " likely",
            Sure::Literal => " LITERAL",
        };
        let privacy = match mapped.privacy {
            Privacy::Open => "",
            Privacy::Personal => " !personal",
            Privacy::Mixed => " !mixed",
            Privacy::Sensitive => " !sensitive",
        };
        println!(
            "{} ({}) [{}] {} #{}{sure}{privacy} «{}»",
            column.field,
            excerpt(&column.name, 70),
            column.kind.label(),
            mapped.target,
            mapped.convert,
            excerpt(&column.about, 160),
        );
    }
}

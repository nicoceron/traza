//! Prints the rules of the model that do not read back as they were written, because a word was
//! dropped as a joiner or taken for a way of writing another one.

use std::collections::{HashMap, HashSet};

use traza_atlas::{model::model, table::read, title::shouted, words::one_slip};
use traza_kit::text::{fold, words};

const SOFT: &[&str] = &[
    "de", "del", "la", "las", "el", "los", "lo", "en", "y", "o", "u", "e", "a", "al", "por",
    "para", "que", "se", "su", "sus", "un", "una",
];

/// Words that were corrected or split, with the number of tables where that happened.
fn changes() {
    let model = model();
    let mut seen: HashMap<String, (String, usize, String)> = HashMap::new();
    for table in traza_atlas::source::tables().expect("catalogue") {
        let mut here = HashSet::new();
        let texts = table.cols.iter().map(|col| col.name.as_str()).chain([table.name.as_str()]);
        for (piece, words) in texts.flat_map(|text| model.vocabulary.explain(text)) {
            let read: Vec<&str> = words.iter().map(|word| word.text.as_str()).collect();
            let read = read.join(" ");
            if read != piece && !read.is_empty() && here.insert(piece.clone()) {
                let entry = seen.entry(piece).or_insert((read, 0, table.id.clone()));
                entry.1 += 1;
            }
        }
    }
    let mut list: Vec<_> = seen.into_iter().collect();
    list.sort_by(|a, b| b.1.1.cmp(&a.1.1).then(a.0.cmp(&b.0)));
    for (piece, (read, times, _)) in list {
        println!("{times} {piece} > {read}");
    }
}

/// The words of the descriptions, without the slips. It is the content of `model/spanish.txt`.
fn spanish() {
    let mut publishers: HashMap<String, HashSet<String>> = HashMap::new();
    for table in traza_atlas::source::tables().expect("catalogue") {
        let who = table.publisher.clone();
        let texts = table.cols.iter().map(|col| col.about.as_str()).chain([table.about.as_str()]);
        for text in texts {
            for word in fold(text).split(|c: char| !c.is_alphabetic()) {
                if word.len() >= 4 && word.is_ascii() {
                    publishers.entry(word.to_owned()).or_default().insert(who.clone());
                }
            }
        }
    }
    let count: HashMap<&str, usize> =
        publishers.iter().map(|(word, who)| (word.as_str(), who.len())).collect();
    let common: Vec<(&str, usize)> = count
        .iter()
        .filter(|(_, times)| **times >= 60)
        .map(|(word, times)| (*word, *times))
        .collect();
    let slip = |word: &str, times: usize| {
        common.iter().any(|(other, most)| {
            *most >= times * 40 && other.len() >= 7 && word.len() >= 6 && one_slip(word, other)
        })
    };
    let mut list: Vec<&str> = count
        .iter()
        .filter(|(word, times)| **times >= 3 && !slip(word, **times))
        .map(|(word, _)| *word)
        .collect();
    list.sort_unstable();
    println!(
        "# Words that at least three publishers use in their descriptions. They are never corrected."
    );
    println!("# cargo run -p traza-atlas --example lint spanish > crates/atlas/model/spanish.txt");
    let mut line = String::new();
    for word in list {
        if line.len() + word.len() > 98 {
            println!("{line}");
            line.clear();
        }
        if !line.is_empty() {
            line.push(' ');
        }
        line.push_str(word);
    }
    println!("{line}");
}

/// How the words of shouted names and of details are written elsewhere. It is
/// `model/written.txt`.
fn written() {
    let tables = traza_atlas::source::tables().expect("catalogue");
    let mut wanted: HashSet<String> = HashSet::new();
    let names = tables.iter().flat_map(|t| [t.name.as_str(), t.publisher.as_str()]);
    for name in names.filter(|name| shouted(name)) {
        wanted.extend(name.split(|c: char| !c.is_alphanumeric()).map(fold));
    }
    // What tells a column from a similar one is kept without accents.
    let details = tables.iter().flat_map(|table| read(model(), table).columns);
    wanted.extend(details.flat_map(|col| words(&col.detail)));
    let mut forms: HashMap<String, HashMap<String, usize>> = HashMap::new();
    for table in &tables {
        let texts = table.cols.iter().map(|col| col.about.as_str()).chain([table.about.as_str()]);
        let who = table.publisher.as_str();
        for text in texts.chain([who]).filter(|text| !shouted(text)) {
            let mut start = true;
            for piece in text.split_whitespace() {
                let word = piece.trim_matches(|c: char| !c.is_alphanumeric());
                let key = fold(word);
                let capitals = word.chars().skip(1).filter(|c| c.is_uppercase()).count();
                let whole = capitals == 0 || capitals + 1 == word.chars().count();
                let plain = word.chars().all(char::is_alphanumeric);
                if !start && plain && whole && wanted.contains(&key) {
                    *forms.entry(key).or_default().entry(word.to_owned()).or_default() += 1;
                }
                start = piece.ends_with(['.', ':', ';', '?', '!', '"']);
            }
        }
    }
    println!(
        "# How words that some names shout, or that details have without accents, are written"
    );
    println!("# in the descriptions of the catalogue.");
    println!("# cargo run -p traza-atlas --example lint written > crates/atlas/model/written.txt");
    let mut lines: Vec<(String, String)> = Vec::new();
    for (key, forms) in forms {
        let small = |form: &str| form.chars().all(|c| !c.is_uppercase());
        let sum = |test: &dyn Fn(&str) -> bool| {
            forms.iter().filter(|(form, _)| test(form)).map(|(_, times)| times).sum::<usize>()
        };
        let common = sum(&small) * 5 >= sum(&|_| true);
        let accents = sum(&|form| small(form) == common && form.to_lowercase() != key);
        let plain = sum(&|form| small(form) == common && form.to_lowercase() == key);
        let best = forms
            .iter()
            .filter(|(form, _)| small(form) == common)
            .filter(|(form, _)| (form.to_lowercase() != key) == (accents * 3 >= plain))
            .max_by_key(|(form, times)| (**times, (*form).clone()));
        if let Some((best, _)) = best
            && *best != key
        {
            lines.push((key, best.clone()));
        }
    }
    lines.sort();
    for (key, best) in lines {
        println!("{key}\t{best}");
    }
}

fn main() {
    match std::env::args().nth(1).as_deref() {
        Some("written") => return written(),
        Some("changes") => return changes(),
        Some("spanish") => return spanish(),
        _ => {}
    }
    let model = model();
    let files = [
        ("things", include_str!("../model/things.txt"), 3),
        ("traits", include_str!("../model/traits.txt"), 3),
        ("records", include_str!("../model/records.txt"), 5),
    ];
    let mut patterns: Vec<(String, String)> = Vec::new();
    for (file, text, at) in files {
        for line in text.lines().filter(|line| !line.starts_with('#') && line.contains('|')) {
            let cells: Vec<&str> = line.split('|').map(str::trim).collect();
            for written in cells.get(at).copied().unwrap_or_default().split(',') {
                patterns.push((format!("{file} {}", cells[0]), written.trim().to_owned()));
            }
        }
    }
    for line in include_str!("../model/phrases.txt").lines() {
        if let Some((written, target)) = line.split_once("=>")
            && !line.starts_with("== ")
            && !line.starts_with('#')
        {
            let written = written.trim().trim_start_matches("= ");
            let written = written.rsplit_once('/').map_or(written, |(text, kind)| {
                if matches!(kind, "n" | "t") { text } else { written }
            });
            patterns.push((format!("phrase {}", target.trim()), written.to_owned()));
        }
    }
    for (from, written) in patterns.iter().filter(|(_, written)| !written.is_empty()) {
        let read: Vec<String> =
            model.vocabulary.read(written).into_iter().map(|word| word.text).collect();
        let folded = fold(written);
        let expected: Vec<&str> =
            folded.split_whitespace().filter(|word| !SOFT.contains(word)).collect();
        if read != expected {
            println!("{from}: {written} => {}", read.join(" "));
        }
    }
}

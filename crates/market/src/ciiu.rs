//! Economic activities, CIIU revision 4 adapted for Colombia. Four digits each.

use traza_kit::text::{fold, words};

const CLASSES: &str = include_str!("ciiu.tsv");

fn all() -> impl Iterator<Item = (&'static str, &'static str)> {
    CLASSES.lines().filter_map(|line| line.split_once('\t'))
}

pub fn name(code: &str) -> Option<&'static str> {
    all().find(|(known, _)| *known == code).map(|(_, name)| name)
}

/// Activities whose name contains every word, shortest names first.
pub fn search(text: &str, limit: usize) -> Vec<(&'static str, &'static str)> {
    let wanted = words(text);
    if wanted.iter().all(|word| word.len() < 3) {
        return Vec::new();
    }
    let mut out: Vec<_> = all()
        .filter(|(code, name)| {
            let name = fold(name);
            wanted.iter().all(|word| name.contains(word.as_str()) || code == word)
        })
        .collect();
    out.sort_by_key(|(code, name)| (name.len(), *code));
    out.truncate(limit);
    out
}

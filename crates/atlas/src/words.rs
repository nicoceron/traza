//! Reads a published name as words the model knows.
//!
//! Names come from thousands of offices: `CÓD. MPIO`, `nombremunicipioatencion`, `FechaCorte`,
//! `NOMBRE O TÍTULO DE LA CATEFORÍA`. The same idea has to come out the same way.

use std::{
    collections::{HashMap, HashSet},
    sync::RwLock,
};

use traza_kit::text::fold;

/// Words that join others and carry no meaning of their own.
const JOINERS: &[&str] = &[
    "de", "del", "la", "las", "el", "los", "lo", "en", "y", "o", "u", "e", "a", "al", "por",
    "para", "con", "que", "se", "su", "sus", "un", "una", "the", "of", "segun", "como", "cual",
    "cuales", "este", "esta", "ante", "sobre", "entre", "si", "esp", "s", "ser", "fue", "es",
    "sin", "mas",
];

/// Letters and digits that form one word.
const WHOLE: &[&str] = &[
    "cie10", "pm10", "pm2", "co2", "no2", "so2", "o3", "m2", "m3", "mg/l", "ug/m3", "g/m3",
    "t/ha", "ton/ha", "ciiu4",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Word {
    pub text: String,
    pub plural: bool,
    pub known: bool,
}

/// Every word of the model with the ways people write it.
#[derive(Default)]
pub struct Vocabulary {
    variants: HashMap<String, String>,
    known: HashSet<String>,
    /// Known words by their first letter, longest first, to split and to correct.
    by_letter: HashMap<char, Vec<String>>,
    /// Pieces that took work to understand. The same ones repeat in thousands of tables.
    solved: RwLock<HashMap<String, Vec<Word>>>,
}

impl Vocabulary {
    pub fn learn(&mut self, word: &str) {
        if !word.is_empty() && !is_joiner(word) {
            self.known.insert(word.to_owned());
        }
    }

    pub fn variant(&mut self, written: &str, word: &str) {
        self.variants.insert(written.to_owned(), word.to_owned());
    }

    /// Call it once after the last word.
    pub fn close(&mut self) {
        for word in &self.known {
            if let Some(first) = word.chars().next() {
                self.by_letter.entry(first).or_default().push(word.clone());
            }
        }
        for words in self.by_letter.values_mut() {
            words.sort_by(|a, b| b.len().cmp(&a.len()).then(a.cmp(b)));
        }
    }

    /// The words of a name without joiners, in order.
    pub fn read(&self, name: &str) -> Vec<Word> {
        let mut words = Vec::new();
        for piece in pieces(name) {
            self.push(&piece, &mut words);
        }
        words
    }

    fn push(&self, piece: &str, words: &mut Vec<Word>) {
        if let Some(word) = self.lookup(piece) {
            words.push(word);
            return;
        }
        if is_joiner(piece) {
            return;
        }
        if let Some(solved) = self.solved.read().ok().and_then(|seen| seen.get(piece).cloned()) {
            words.extend(solved);
            return;
        }
        let solved = self.solve(piece);
        if let Ok(mut seen) = self.solved.write() {
            seen.insert(piece.to_owned(), solved.clone());
        }
        words.extend(solved);
    }

    fn solve(&self, piece: &str) -> Vec<Word> {
        if let Some(parts) = self.split(piece) {
            return parts.iter().filter_map(|part| self.lookup(part)).collect();
        }
        let corrected = self.correct(piece);
        let known = corrected.is_some();
        vec![Word { text: corrected.unwrap_or_else(|| piece.to_owned()), plural: false, known }]
    }

    fn lookup(&self, piece: &str) -> Option<Word> {
        let word = |text: &str, plural| Word { text: text.to_owned(), plural, known: true };
        if let Some(text) = self.variants.get(piece) {
            return Some(word(text, piece.ends_with('s') && !text.ends_with('s')));
        }
        if self.known.contains(piece) {
            return Some(word(piece, false));
        }
        singulars(piece).into_iter().find_map(|single| {
            let text = self.variants.get(&single).or_else(|| self.known.get(&single))?;
            Some(word(text, true))
        })
    }

    /// `nombremunicipioatencion` is three words written together.
    fn split(&self, piece: &str) -> Option<Vec<String>> {
        if piece.len() < 7 || !piece.is_ascii() {
            return None;
        }
        let mut best: Vec<Option<Vec<String>>> = vec![None; piece.len() + 1];
        best[0] = Some(Vec::new());
        for start in 0..piece.len() {
            let Some(so_far) = best[start].clone() else { continue };
            for end in (start + 2)..=piece.len() {
                let part = &piece[start..end];
                let joins = matches!(part, "de" | "del" | "la" | "el" | "en" | "id" | "por");
                let long = part.len() >= 3 && self.lookup(part).is_some();
                if !(long || joins && start > 0 || part == "id") {
                    continue;
                }
                if best[end].as_ref().is_none_or(|other| other.len() > so_far.len() + 1) {
                    let mut parts = so_far.clone();
                    parts.push(part.to_owned());
                    best[end] = Some(parts);
                }
            }
        }
        best.pop().flatten().filter(|parts| parts.len() > 1)
    }

    /// A cut word (`departamen`) or one with a single slip (`cateforia`).
    fn correct(&self, piece: &str) -> Option<String> {
        if piece.len() < 5 || piece.bytes().any(|b| b.is_ascii_digit()) {
            return None;
        }
        let same_letter = self.by_letter.get(&piece.chars().next()?)?;
        let mut longer = same_letter.iter().filter(|word| word.starts_with(piece));
        if let (Some(word), None) = (longer.next(), longer.next()) {
            return Some(word.clone());
        }
        if piece.len() < 7 {
            return None;
        }
        same_letter.iter().find(|word| word.len() >= 7 && one_slip(piece, word)).cloned()
    }
}

pub fn is_joiner(word: &str) -> bool {
    JOINERS.contains(&word)
}

/// Cuts a name into lower-case pieces without accents.
fn pieces(name: &str) -> Vec<String> {
    let name = mend(name);
    let glued = !name.trim().contains(' ');
    let mut spaced = String::with_capacity(name.len() + 8);
    let mut before = ' ';
    for letter in name.chars() {
        if glued && letter.is_uppercase() && before.is_lowercase() {
            spaced.push(' ');
        }
        spaced.push(letter);
        before = letter;
    }
    let folded = fold(&spaced);
    let mut list = Vec::new();
    let keep = |c: char| c.is_alphanumeric() || matches!(c, '%' | '#' | '°' | '/' | '$');
    for chunk in folded.split(|c: char| !keep(c)).filter(|chunk| !chunk.is_empty()) {
        if WHOLE.contains(&chunk) {
            list.push(chunk.to_owned());
            continue;
        }
        for part in chunk.split('/').filter(|part| !part.is_empty()) {
            if WHOLE.contains(&part) {
                list.push(part.to_owned());
            } else {
                digits_apart(part, &mut list);
            }
        }
    }
    drop_numbering(&name, list)
}

fn digits_apart(part: &str, list: &mut Vec<String>) {
    let mut current = String::new();
    for letter in part.chars() {
        let digit = letter.is_ascii_digit();
        let symbol = matches!(letter, '%' | '#' | '°' | '$');
        if let Some(last) = current.chars().last()
            && (symbol || last.is_ascii_digit() != digit || matches!(last, '%' | '#' | '$'))
        {
            list.push(std::mem::take(&mut current));
        }
        current.push(letter);
    }
    if !current.is_empty() {
        list.push(current);
    }
}

/// `B. IDIOMA`, `3) Municipio`: the mark only counts the columns.
fn drop_numbering(name: &str, mut list: Vec<String>) -> Vec<String> {
    let marked = name
        .trim_start()
        .char_indices()
        .take_while(|(_, c)| c.is_alphanumeric())
        .count();
    let after = name.trim_start().chars().nth(marked);
    if list.len() > 1 && marked <= 2 && matches!(after, Some('.' | ')' | '-' | ':')) {
        list.remove(0);
    }
    list
}

/// Repairs text that was decoded twice.
fn mend(name: &str) -> String {
    if !name.contains(['Ã', 'Â', '\u{fffd}']) {
        return name.to_owned();
    }
    let bytes: Option<Vec<u8>> = name.chars().map(|c| u8::try_from(u32::from(c)).ok()).collect();
    bytes
        .and_then(|bytes| String::from_utf8(bytes).ok())
        .unwrap_or_else(|| name.replace('\u{fffd}', ""))
}

fn singulars(word: &str) -> Vec<String> {
    let mut list = Vec::new();
    if word.len() > 4
        && let Some(stem) = word.strip_suffix("ces")
    {
        list.push(format!("{stem}z"));
    }
    if word.len() > 4
        && let Some(stem) = word.strip_suffix("es")
    {
        list.push(stem.to_owned());
    }
    if word.len() > 3
        && let Some(stem) = word.strip_suffix('s')
    {
        list.push(stem.to_owned());
    }
    list
}

/// Whether two words differ in one letter: changed, missing, extra or swapped with the next.
fn one_slip(a: &str, b: &str) -> bool {
    let (a, b): (Vec<char>, Vec<char>) = (a.chars().collect(), b.chars().collect());
    let same = a.iter().zip(&b).take_while(|(x, y)| x == y).count();
    let (rest_a, rest_b) = (&a[same..], &b[same..]);
    match rest_a.len().cmp(&rest_b.len()) {
        std::cmp::Ordering::Equal => {
            rest_a.len() <= 1
                || rest_a[1..] == rest_b[1..]
                || rest_a[0] == rest_b[1] && rest_a[1] == rest_b[0] && rest_a[2..] == rest_b[2..]
        }
        std::cmp::Ordering::Greater => rest_a[1..] == *rest_b,
        std::cmp::Ordering::Less => *rest_a == rest_b[1..],
    }
}

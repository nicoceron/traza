//! Names as people write them. The accounts come in capitals, mostly without accents, and with
//! hyphens where a person would use a comma.

use traza_kit::{
    spelling::{accented, bare},
    text::{capital, fold, words},
};
use traza_market::places::DEPARTMENTS;

/// Words that never lose their capitals.
const INITIALS: &str = "adres bid bpin ccpet cdt dc dian epm eps ese esp fonpet ica icbf icld ips \
                        iva mga pae pgn ppl sa sas sena sgp sgr soat tic vip vis";

/// Words that a name leaves in small letters.
const LINKS: &str = "a al con de del e el en la las los o para por y";

fn one_of(list: &str, word: &str) -> bool {
    list.split_whitespace().any(|known| known == word)
}

fn capitals(text: &str) -> bool {
    !text.chars().any(char::is_lowercase)
}

fn word(text: &str) -> String {
    let initials = one_of(INITIALS, &bare(text).1.to_lowercase());
    if initials { text.to_owned() } else { accented(text) }
}

/// A name that the source wrote in capitals, as a sentence. One that already has small letters is
/// left alone.
pub fn written(text: &str) -> String {
    let text = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if !capitals(&text) {
        return text;
    }
    capital(&apart(&text).split(' ').map(word).collect::<Vec<_>>().join(" "))
}

/// The name of a public body: `HOSPITAL SAN JOSE ESE` becomes `Hospital San José ESE`.
pub fn named(text: &str) -> String {
    let text = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if !capitals(&text) {
        return text;
    }
    let name = |(index, one): (usize, &str)| {
        let right = word(one);
        if index > 0 && one_of(LINKS, &right) { right } else { capital(&right) }
    };
    text.split(' ').enumerate().map(name).collect::<Vec<_>>().join(" ")
}

/// `SGP-EDUCACION-CALIDAD` with commas. Between two numbers a hyphen stays.
fn apart(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let digit = |index: Option<usize>| {
        index.and_then(|index| chars.get(index)).is_some_and(char::is_ascii_digit)
    };
    let mut out = String::new();
    for (index, char) in chars.iter().enumerate() {
        let numbers = digit(index.checked_sub(1)) || digit(Some(index + 1));
        if !matches!(char, '-' | '–' | '_') || numbers {
            out.push(*char);
        } else {
            out.truncate(out.trim_end().len());
            out.push_str(", ");
        }
    }
    let joined = out.split_whitespace().collect::<Vec<_>>().join(" ");
    joined.trim_matches([',', ' ']).to_owned()
}

/// The same for the name of a project, which often says where it is. `place` is the name of its
/// municipality.
pub fn written_in(text: &str, place: Option<&str>) -> String {
    let mut parts: Vec<String> = written(text).split(' ').map(str::to_owned).collect();
    let departments = DEPARTMENTS.iter().map(|(_, name)| *name);
    for name in place.into_iter().chain(departments).chain(["Colombia"]) {
        let named: Vec<&str> = name.split_whitespace().collect();
        let wanted = words(name);
        if wanted.is_empty() || wanted.len() != named.len() || parts.len() < wanted.len() {
            continue;
        }
        for at in 0..=parts.len() - wanted.len() {
            let here = &mut parts[at..at + wanted.len()];
            if here.iter().map(|part| fold(bare(part).1)).eq(wanted.iter().cloned()) {
                for (part, right) in here.iter_mut().zip(&named) {
                    let (before, _, after) = bare(part);
                    *part = format!("{before}{right}{after}");
                }
            }
        }
    }
    parts.join(" ")
}

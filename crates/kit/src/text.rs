//! Bounded text and list types. Parsing trims, counts characters and rejects control bytes,
//! so a value of one of these types is already valid.

use std::{borrow::Borrow, fmt, ops::Deref};

use serde::{Deserialize, Deserializer, Serialize, de::Error as _};
use unicode_normalization::{UnicodeNormalization, char::is_combining_mark};

/// Trimmed text between `MIN` and `MAX` characters.
#[derive(Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize)]
#[serde(transparent)]
pub struct Str<const MIN: usize, const MAX: usize>(String);

pub type Text = Str<1, 1000>;
pub type Note = Str<0, 4000>;

impl<const MIN: usize, const MAX: usize> Str<MIN, MAX> {
    pub fn new(value: impl AsRef<str>) -> Result<Self, &'static str> {
        let value = value.as_ref().trim();
        let length = value.chars().count();
        if length < MIN {
            return Err(if length == 0 { "TEXT_REQUIRED" } else { "TEXT_TOO_SHORT" });
        }
        if length > MAX {
            return Err("TEXT_TOO_LONG");
        }
        if value.chars().any(|c| c.is_control() && !matches!(c, '\n' | '\r' | '\t')) {
            return Err("TEXT_CONTROL_CHARACTER");
        }
        Ok(Self(value.to_owned()))
    }

    /// For text composed by the program. Anything over the bound is cut, never rejected.
    pub fn clip(value: impl AsRef<str>) -> Self {
        let clean: String = value
            .as_ref()
            .trim()
            .chars()
            .filter(|c| !c.is_control() || *c == '\n')
            .take(MAX)
            .collect();
        Self(clean)
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
    pub fn into_string(self) -> String {
        self.0
    }
}

impl<const MIN: usize, const MAX: usize> Default for Str<MIN, MAX> {
    fn default() -> Self {
        Self(String::new())
    }
}

impl<const MIN: usize, const MAX: usize> Deref for Str<MIN, MAX> {
    type Target = str;
    fn deref(&self) -> &str {
        &self.0
    }
}

impl<const MIN: usize, const MAX: usize> AsRef<str> for Str<MIN, MAX> {
    fn as_ref(&self) -> &str {
        &self.0
    }
}

impl<const MIN: usize, const MAX: usize> Borrow<str> for Str<MIN, MAX> {
    fn borrow(&self) -> &str {
        &self.0
    }
}

impl<const MIN: usize, const MAX: usize> fmt::Display for Str<MIN, MAX> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl<const MIN: usize, const MAX: usize> fmt::Debug for Str<MIN, MAX> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Debug::fmt(&self.0, f)
    }
}

impl<const MIN: usize, const MAX: usize> PartialEq<str> for Str<MIN, MAX> {
    fn eq(&self, other: &str) -> bool {
        self.0 == other
    }
}

impl<const MIN: usize, const MAX: usize> PartialEq<&str> for Str<MIN, MAX> {
    fn eq(&self, other: &&str) -> bool {
        self.0 == *other
    }
}

impl<const MIN: usize, const MAX: usize> PartialEq<String> for Str<MIN, MAX> {
    fn eq(&self, other: &String) -> bool {
        &self.0 == other
    }
}

impl<'de, const MIN: usize, const MAX: usize> Deserialize<'de> for Str<MIN, MAX> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Self::new(String::deserialize(deserializer)?).map_err(D::Error::custom)
    }
}

macro_rules! token {
    ($(#[$meta:meta])* $name:ident, $code:literal, $valid:expr) => {
        $(#[$meta])*
        #[derive(Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize)]
        #[serde(transparent)]
        pub struct $name(String);

        impl $name {
            pub fn new(value: impl Into<String>) -> Result<Self, &'static str> {
                let value = value.into();
                let valid: fn(&str) -> bool = $valid;
                if valid(&value) { Ok(Self(value)) } else { Err($code) }
            }
            pub fn as_str(&self) -> &str { &self.0 }
            pub fn into_string(self) -> String { self.0 }
        }
        impl Deref for $name { type Target = str; fn deref(&self) -> &str { &self.0 } }
        impl AsRef<str> for $name { fn as_ref(&self) -> &str { &self.0 } }
        impl Borrow<str> for $name { fn borrow(&self) -> &str { &self.0 } }
        impl fmt::Display for $name { fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result { f.write_str(&self.0) } }
        impl fmt::Debug for $name { fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result { fmt::Debug::fmt(&self.0, f) } }
        impl PartialEq<str> for $name { fn eq(&self, other: &str) -> bool { self.0 == other } }
        impl PartialEq<&str> for $name { fn eq(&self, other: &&str) -> bool { self.0 == *other } }
        impl PartialEq<String> for $name { fn eq(&self, other: &String) -> bool { &self.0 == other } }
        impl<'de> Deserialize<'de> for $name {
            fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
                Self::new(String::deserialize(deserializer)?).map_err(D::Error::custom)
            }
        }
    };
}

fn identifier(value: &str) -> bool {
    value.len() <= 160
        && value.starts_with(|c: char| c.is_ascii_alphanumeric())
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b':' | b'-'))
}

token!(
    /// Opaque reference: letters, digits, `.`, `_`, `:` and `-`, up to 160 characters.
    Identifier,
    "IDENTIFIER_INVALID",
    identifier
);
token!(
    /// SHA-256 in lowercase hexadecimal.
    Digest,
    "DIGEST_INVALID",
    |value| value.len() == 64 && value.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
);
token!(
    /// Directory candidate identity.
    CheckRef,
    "REFERENCE_INVALID",
    |value| !value.is_empty() && value.len() <= 300 && value.bytes().all(|b| (0x21..=0x7e).contains(&b))
);

/// A list with at most `MAX` items.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize)]
#[serde(transparent)]
pub struct List<T, const MAX: usize>(Vec<T>);

impl<T, const MAX: usize> List<T, MAX> {
    pub fn new(items: Vec<T>) -> Result<Self, &'static str> {
        if items.len() > MAX { Err("LIST_TOO_LONG") } else { Ok(Self(items)) }
    }
    pub fn into_vec(self) -> Vec<T> {
        self.0
    }
    pub fn try_push(&mut self, item: T) -> Result<(), &'static str> {
        if self.0.len() >= MAX {
            return Err("LIST_TOO_LONG");
        }
        self.0.push(item);
        Ok(())
    }
    pub fn as_mut_slice(&mut self) -> &mut [T] {
        &mut self.0
    }
    pub fn retain(&mut self, keep: impl FnMut(&T) -> bool) {
        self.0.retain(keep);
    }
}

impl<T, const MAX: usize> Default for List<T, MAX> {
    fn default() -> Self {
        Self(Vec::new())
    }
}

impl<T, const MAX: usize> Deref for List<T, MAX> {
    type Target = [T];
    fn deref(&self) -> &[T] {
        &self.0
    }
}

impl<'a, T, const MAX: usize> IntoIterator for &'a List<T, MAX> {
    type Item = &'a T;
    type IntoIter = std::slice::Iter<'a, T>;
    fn into_iter(self) -> Self::IntoIter {
        self.0.iter()
    }
}

impl<T, const MAX: usize> IntoIterator for List<T, MAX> {
    type Item = T;
    type IntoIter = std::vec::IntoIter<T>;
    fn into_iter(self) -> Self::IntoIter {
        self.0.into_iter()
    }
}

impl<'de, T: Deserialize<'de>, const MAX: usize> Deserialize<'de> for List<T, MAX> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Self::new(Vec::deserialize(deserializer)?).map_err(D::Error::custom)
    }
}

/// Lowercase without accents: `"Bogotá D.C."` becomes `"bogota d.c."`.
pub fn fold(value: &str) -> String {
    let mut plain = String::with_capacity(value.len());
    for c in value.chars() {
        plain.push(match c {
            _ if c.is_ascii() => c.to_ascii_lowercase(),
            'á' | 'Á' => 'a',
            'é' | 'É' => 'e',
            'í' | 'Í' => 'i',
            'ó' | 'Ó' => 'o',
            'ú' | 'Ú' | 'ü' | 'Ü' => 'u',
            'ñ' | 'Ñ' => 'n',
            // Anything rarer in Spanish needs the tables of Unicode.
            _ => return fold_any(value),
        });
    }
    plain
}

fn fold_any(value: &str) -> String {
    value.nfkd().filter(|c| !is_combining_mark(*c)).flat_map(char::to_lowercase).collect()
}

/// Folded words: letters and digits only, split everywhere else.
pub fn words(value: &str) -> Vec<String> {
    fold(value)
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|word| !word.is_empty())
        .map(str::to_owned)
        .collect()
}

/// Whether every word of a question is in a text, whatever its accents and capitals. A question
/// without words leaves nothing out.
pub fn mentions(text: &str, question: &str) -> bool {
    let text = fold(text);
    words(question).iter().all(|word| text.contains(word.as_str()))
}

/// A text that begins with a capital letter.
pub fn capital(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map(|first| first.to_uppercase().chain(letters).collect()).unwrap_or_default()
}

/// The same text to continue a sentence that already began.
pub fn small(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map(|first| first.to_lowercase().chain(letters).collect()).unwrap_or_default()
}

/// Several names as people say them: `uno, dos y tres`. `word` is «y», «o» or «ni», and changes
/// before the same sound.
pub fn together<T: AsRef<str>>(names: &[T], word: &str) -> String {
    let [first @ .., last] = names else { return String::new() };
    let last = last.as_ref();
    if first.is_empty() {
        return last.to_owned();
    }
    let sound = fold(last);
    let word = match word {
        "y" if sound.starts_with(['i'])
            || (sound.starts_with("hi") && !sound.starts_with("hie")) =>
        {
            "e"
        }
        "o" if sound.starts_with(['o']) || sound.starts_with("ho") => "u",
        word => word,
    };
    let first: Vec<&str> = first.iter().map(AsRef::as_ref).collect();
    format!("{} {word} {last}", first.join(", "))
}

/// Folded words joined with `_`: a stable key for a column or label.
pub fn slug(value: &str) -> String {
    words(value).join("_")
}

/// A cell of a file for spreadsheets, which would run one that begins like a formula. A quote
/// before it keeps it as text.
pub fn harmless(cell: &str) -> String {
    let cell = cell.replace('\u{a0}', " ");
    let number = cell.replace(',', ".").parse::<f64>().is_ok();
    if !number && cell.starts_with(['=', '+', '-', '@', '\t', '\r']) {
        return format!("'{cell}");
    }
    cell
}

/// Whether a word is one of the asked ones, or begins like it.
fn asked_for(word: &str, asked: &[String]) -> bool {
    asked.iter().any(|asked| word.starts_with(asked.as_str()))
}

/// How much a text speaks about some words. It grows with each one and with how often it
/// appears, less in a longer text.
pub fn relevance(text: &str, asked: &[String]) -> f64 {
    /// Words of a page.
    const USUAL: f64 = 300.0;
    let said = words(text);
    let long = 0.3 + 0.9 * said.len() as f64 / USUAL;
    let word = |asked: &String| {
        let times = said.iter().filter(|word| word.starts_with(asked.as_str())).count() as f64;
        times / (times + long)
    };
    asked.iter().map(word).sum()
}

/// The part of a text where some words first appear, in `max` characters.
pub fn around(text: &str, asked: &[String], max: usize) -> String {
    let parts: Vec<&str> = text.split_whitespace().collect();
    let says = |part: &&str| words(part).iter().any(|word| asked_for(word, asked));
    let mut from = parts.iter().position(says).unwrap_or(0);
    let mut before = 0;
    while from > 0 {
        before += parts[from - 1].chars().count() + 1;
        if before > max / 3 {
            break;
        }
        from -= 1;
    }
    let rest = excerpt(&parts[from..].join(" "), max);
    if from == 0 { rest } else { format!("…{rest}") }
}

/// Shortens to `max` characters at a word boundary and adds an ellipsis.
pub fn excerpt(value: &str, max: usize) -> String {
    let flat = value.split_whitespace().collect::<Vec<_>>().join(" ");
    if flat.chars().count() <= max {
        return flat;
    }
    let cut: String = flat.chars().take(max).collect();
    let end = cut.rfind(' ').filter(|end| *end > max / 2).unwrap_or(cut.len());
    format!("{}…", cut[..end].trim_end_matches([',', ';', ':', '.', ' ']))
}

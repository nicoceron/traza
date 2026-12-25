//! Text of a private list. Characters that hide or reorder what people read are refused, so
//! two entries that look the same are the same.

use std::{fmt, ops::Deref};

use serde::{Deserialize, Deserializer, Serialize, de::Error as _};
use unicode_normalization::{UnicodeNormalization, char::canonical_combining_class};

pub const UNSAFE: &str = "PRIVATE_LIST_TEXT_UNSAFE";

/// Control, invisible and direction-changing characters.
pub fn hidden(c: char) -> bool {
    matches!(c,
        '\0'..='\u{8}' | '\u{b}' | '\u{c}' | '\u{e}'..='\u{1f}' | '\u{7f}'..='\u{9f}'
        | '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{2069}'
        | '\u{feff}' | '\u{fffd}')
}

fn spaces(value: &str) -> String {
    value.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn sized(value: String, min: usize, max: usize) -> Result<String, &'static str> {
    match value.chars().count() {
        length if length < min => Err(if min > 1 { "TEXT_TOO_SHORT" } else { "TEXT_REQUIRED" }),
        length if length > max => Err("TEXT_TOO_LONG"),
        _ => Ok(value),
    }
}

macro_rules! kept_text {
    ($(#[$meta:meta])* $name:ident, $clean:expr) => {
        $(#[$meta])*
        #[derive(Clone, PartialEq, Eq, Serialize)]
        #[serde(transparent)]
        pub struct $name<const MIN: usize, const MAX: usize>(String);

        impl<const MIN: usize, const MAX: usize> $name<MIN, MAX> {
            pub fn new(value: &str) -> Result<Self, &'static str> {
                let clean: fn(&str) -> Result<String, &'static str> = $clean;
                let value: String = value.trim().nfc().collect();
                sized(clean(&value)?, MIN, MAX).map(Self)
            }
        }
        impl<const MIN: usize, const MAX: usize> Default for $name<MIN, MAX> {
            fn default() -> Self { Self(String::new()) }
        }
        impl<const MIN: usize, const MAX: usize> Deref for $name<MIN, MAX> {
            type Target = str;
            fn deref(&self) -> &str { &self.0 }
        }
        impl<const MIN: usize, const MAX: usize> fmt::Display for $name<MIN, MAX> {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result { f.write_str(&self.0) }
        }
        /// Entries are private, so what they say never reaches a log by accident.
        impl<const MIN: usize, const MAX: usize> fmt::Debug for $name<MIN, MAX> {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result { f.write_str("\"…\"") }
        }
        impl<'de, const MIN: usize, const MAX: usize> Deserialize<'de> for $name<MIN, MAX> {
            fn deserialize<D: Deserializer<'de>>(source: D) -> Result<Self, D::Error> {
                Self::new(&String::deserialize(source)?).map_err(D::Error::custom)
            }
        }
    };
}

kept_text!(
    /// One line: no breaks and single spaces.
    Line,
    |value| {
        if value.contains(|c| hidden(c) || matches!(c, '\t' | '\r' | '\n')) {
            return Err(UNSAFE);
        }
        Ok(spaces(value))
    }
);
kept_text!(
    /// Several lines, each one without spaces around it.
    Lines,
    |value| {
        if value.contains(|c| hidden(c) || c == '\t') {
            return Err(UNSAFE);
        }
        let value = value.replace("\r\n", "\n").replace('\r', "\n");
        let lines: Vec<_> = value.split('\n').map(str::trim).collect();
        Ok(lines.join("\n").trim().to_owned())
    }
);

/// How two names are compared: without accents, case or punctuation. Public lists are
/// compared the same way.
pub fn normalized(name: &str) -> String {
    let folded: String = name
        .nfkd()
        .flat_map(char::to_lowercase)
        .flat_map(|c| match c {
            'ß' => ['s', 's'].into_iter().take(2),
            'ς' => ['σ', ' '].into_iter().take(1),
            c => [c, ' '].into_iter().take(1),
        })
        .filter(|c| canonical_combining_class(*c) == 0)
        .map(|c| if c.is_alphanumeric() { c } else { ' ' })
        .collect();
    spaces(&folded)
}

/// The same name in one piece. "S.A.S." and "SAS" only differ in the spaces that take the
/// place of the dots.
pub fn joined(name: &str) -> String {
    normalized(name).replace(' ', "")
}

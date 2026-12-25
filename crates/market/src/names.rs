//! Company and person names: how two of them compare, and why.
//!
//! A name is evidence of a possible match and never of an identity.

use std::collections::BTreeMap;

use traza_kit::{
    spelling::accented,
    text::{capital, words},
};

/// Legal forms in the ways sources write them: canonical word, spellings and usual label.
/// They only rank a search, because companies change form and sources abbreviate.
const FORMS: [(&str, &[&[&str]], &str); 18] = [
    ("sencs", &[&["s", "en", "c", "s"], &["sencs"]], "S. en C.S."),
    ("senc", &[&["s", "en", "c"], &["senc"]], "S. en C."),
    ("sca", &[&["s", "c", "a"], &["sca"]], "SCA"),
    ("sas", &[&["s", "a", "s"], &["sas"]], "SAS"),
    ("esp", &[&["e", "s", "p"], &["esp"]], "ESP"),
    ("bic", &[&["b", "i", "c"], &["bic"]], "BIC"),
    ("sa", &[&["s", "a"], &["sa"]], "SA"),
    ("eu", &[&["e", "u"], &["eu"]], "EU"),
    ("ci", &[&["c", "i"], &["ci"]], "CI"),
    ("ltda", &[&["ltda"], &["limitada"]], "Ltda"),
    ("ese", &[&["e", "s", "e"], &["ese"]], "ESE"),
    ("srl", &[&["s", "r", "l"], &["srl"]], "SRL"),
    ("inc", &[&["inc"], &["incorporated"]], "Inc"),
    ("corp", &[&["corp"], &["corporation"]], "Corp"),
    ("llc", &[&["llc"], &["l", "l", "c"]], "LLC"),
    ("ltd", &[&["ltd"], &["limited"]], "Ltd"),
    ("gmbh", &[&["gmbh"]], "GmbH"),
    ("bv", &[&["b", "v"], &["bv"]], "BV"),
];
/// Forms of the published search policy; the rest are foreign and only matter for lists.
const POLICY_FORMS: usize = 10;

/// Words so usual in company names that sharing them says nothing.
const USUAL: [&str; 47] = [
    "asociacion",
    "asociados",
    "colombia",
    "colombiana",
    "comercial",
    "comercializadora",
    "compania",
    "consorcio",
    "construcciones",
    "constructora",
    "consultores",
    "cooperativa",
    "corporacion",
    "distribuciones",
    "distribuidora",
    "empresa",
    "empresas",
    "fundacion",
    "general",
    "group",
    "grupo",
    "hermanos",
    "importaciones",
    "industria",
    "industrial",
    "industrias",
    "ingenieria",
    "ingenieros",
    "international",
    "internacional",
    "inversiones",
    "logistica",
    "multiservicios",
    "nacional",
    "organizacion",
    "proyectos",
    "servicio",
    "servicios",
    "sociedad",
    "soluciones",
    "suministros",
    "temporal",
    "trading",
    "transporte",
    "transportes",
    "union",
    "company",
];

/// A name ready to compare: folded words with the legal form set apart.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Name {
    words: Vec<String>,
    core: Vec<String>,
    form: Option<&'static str>,
}

/// What two names have in common.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Likeness {
    /// Same words in the same order, apart from capitals, accents and punctuation.
    Same,
    /// Same words, another legal form: the one asked for and the one found.
    OtherForm(Option<&'static str>, Option<&'static str>),
    /// Same words in another order.
    OtherOrder,
    /// Alike but not the same.
    Near(Difference),
}

/// Words that set two similar names apart.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct Difference {
    /// Shared words that say something about the name.
    pub shared: Vec<String>,
    /// Only in the name asked for.
    pub missing: Vec<String>,
    /// Only in the name found.
    pub extra: Vec<String>,
    /// One letter apart: asked for and found.
    pub spelled: Option<(String, String)>,
}

impl Name {
    pub fn new(text: &str) -> Self {
        let words = collapse(&words(text), &FORMS);
        let mut core: Vec<String> =
            words.iter().filter(|word| label(word).is_none()).cloned().collect();
        if core.is_empty() {
            core.clone_from(&words);
        }
        let form = words.iter().rev().find_map(|word| label(word));
        Self { words, core, form }
    }

    /// Whole name, legal form included.
    pub fn key(&self) -> String {
        self.words.join(" ")
    }

    /// The same words in any order, without the legal form.
    pub fn word_key(&self) -> String {
        let mut sorted = self.core.clone();
        sorted.sort_unstable();
        sorted.join(" ")
    }

    pub fn form(&self) -> Option<&'static str> {
        self.form
    }

    /// Whether there is anything to look for.
    pub fn is_empty(&self) -> bool {
        !self.core.iter().any(|word| word.chars().any(|c| c.is_ascii_alphabetic()))
    }

    /// Words that tell this name from others.
    pub fn telling(&self) -> Vec<&str> {
        self.core
            .iter()
            .map(String::as_str)
            .filter(|word| word.len() >= 4 && !USUAL.contains(word))
            .collect()
    }

    /// Fragments that any similar name must contain at least one of. When one word alone tells
    /// the name, both of its halves count, so that a wrong letter in it does not hide the rest.
    pub fn anchors(&self) -> Vec<String> {
        let telling = self.telling();
        if let [word] = telling[..]
            && word.len() >= 7
        {
            let (start, end) = word.split_at(word.len() / 2);
            return vec![start.to_owned(), end.to_owned()];
        }
        let chosen: Vec<&str> = if telling.is_empty() {
            self.core.iter().map(String::as_str).filter(|word| word.len() >= 3).collect()
        } else {
            telling
        };
        let mut out: Vec<String> = chosen
            .into_iter()
            .map(|word| if word.len() > 6 { word[..6].to_owned() } else { word.to_owned() })
            .collect();
        out.sort_unstable();
        out.dedup();
        out
    }

    /// Compares with a name found in a source. `None` when they have too little in common.
    pub fn compare(&self, found: &Self) -> Option<Likeness> {
        if self.is_empty() || found.is_empty() {
            return None;
        }
        if self.words == found.words {
            return Some(Likeness::Same);
        }
        if self.core == found.core {
            return Some(Likeness::OtherForm(self.form, found.form));
        }
        if self.word_key() == found.word_key() {
            return Some(Likeness::OtherOrder);
        }
        self.near(found).map(Likeness::Near)
    }

    fn near(&self, found: &Self) -> Option<Difference> {
        let mut missing = without(&self.core, &found.core);
        let mut extra = without(&found.core, &self.core);
        let shared: Vec<String> = self
            .telling()
            .into_iter()
            .filter(|word| found.core.iter().any(|other| other == word))
            .map(str::to_owned)
            .collect();
        let spelled = one_letter_apart(&missing, &extra);
        if let Some((asked, seen)) = &spelled {
            missing.retain(|word| word != asked);
            extra.retain(|word| word != seen);
            let close = missing.is_empty() && extra.is_empty();
            return (close && (!shared.is_empty() || asked.len() >= 7)).then_some(Difference {
                shared,
                missing,
                extra,
                spelled,
            });
        }
        let telling = |words: &[String]| {
            words.iter().filter(|word| word.len() >= 4 && !USUAL.contains(&word.as_str())).count()
        };
        let contained = telling(&missing) == 0 || telling(&extra) == 0;
        let enough = shared.len() >= 2
            || (shared.len() == 1 && shared[0].len() >= 6 && missing.len() + extra.len() <= 2);
        (contained && enough && missing.len() + extra.len() <= 4).then_some(Difference {
            shared,
            missing,
            extra,
            spelled: None,
        })
    }
}

fn label(word: &str) -> Option<&'static str> {
    FORMS.iter().find(|(form, ..)| *form == word).map(|(.., label)| *label)
}

/// Replaces every known spelling of a legal form with its canonical word, longest first.
fn collapse(words: &[String], forms: &[(&str, &[&[&str]], &str)]) -> Vec<String> {
    let mut out = Vec::with_capacity(words.len());
    let mut rest = words;
    while let Some(word) = rest.first() {
        let found = forms.iter().find_map(|(form, spellings, _)| {
            spellings
                .iter()
                .find(|spelling| {
                    rest.len() >= spelling.len() && spelling.iter().zip(rest).all(|(a, b)| a == b)
                })
                .map(|spelling| (*form, spelling.len()))
        });
        let (next, used) = found.map_or((word.as_str(), 1), |(form, used)| (form, used));
        out.push(next.to_owned());
        rest = &rest[used..];
    }
    out
}

/// Words of `left` that `right` does not have, counting repetitions.
fn without(left: &[String], right: &[String]) -> Vec<String> {
    let mut available = right.to_vec();
    left.iter()
        .filter(|word| match available.iter().position(|other| other == *word) {
            Some(index) => {
                available.swap_remove(index);
                false
            }
            None => true,
        })
        .cloned()
        .collect()
}

fn one_letter_apart(missing: &[String], extra: &[String]) -> Option<(String, String)> {
    missing
        .iter()
        .filter(|word| word.len() >= 4)
        .find_map(|word| Some((word, extra.iter().find(|other| one_edit(word, other))?)))
        .map(|(asked, found)| (asked.clone(), found.clone()))
}

/// One letter added, removed or changed, or two neighbours swapped.
pub fn one_edit(left: &str, right: &str) -> bool {
    let (a, b): (Vec<char>, Vec<char>) = (left.chars().collect(), right.chars().collect());
    if a == b || a.len().abs_diff(b.len()) > 1 {
        return false;
    }
    if a.len() == b.len() {
        let apart: Vec<usize> = (0..a.len()).filter(|&i| a[i] != b[i]).collect();
        return match apart[..] {
            [_] => true,
            [i, j] => j == i + 1 && a[i] == b[j] && a[j] == b[i],
            _ => false,
        };
    }
    let (short, long) = if a.len() < b.len() { (&a, &b) } else { (&b, &a) };
    let first = short.iter().zip(long).position(|(x, y)| x != y).unwrap_or(short.len());
    short[first..] == long[first + 1..]
}

/// How a directory name answers a search. Lower ranks come first.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Rank {
    pub order: [i64; 4],
    pub kind: &'static str,
}

/// Search policy `bounded-company-name/1`. Every word must appear, whole or as the beginning
/// of another; a legal form the name does not have lowers the rank and never excludes.
/// With `suggest`, answers only names that miss one word by a single letter.
pub fn rank(query: &str, name: &str, suggest: bool) -> Option<Rank> {
    let forms = &FORMS[..POLICY_FORMS];
    let is_form = |word: &String| forms.iter().any(|(form, ..)| form == word);
    let asked = collapse(&words(query), forms);
    let seen = collapse(&words(name), forms);
    let (mut legal, mut core): (Vec<String>, Vec<String>) =
        asked.iter().cloned().partition(is_form);
    if core.is_empty() {
        core = std::mem::take(&mut legal);
    }
    let extra = seen.len().saturating_sub(asked.len()) as i64;
    let length = seen.join(" ").len().abs_diff(asked.join(" ").len()) as i64;
    if asked == seen {
        return (!suggest).then_some(Rank { order: [1, 0, extra, 0], kind: "exact_name" });
    }
    let mut unused = count(&seen);
    let mut missing = Vec::new();
    for word in &core {
        match unused.get_mut(word) {
            Some(left) if *left > 0 => *left -= 1,
            _ => missing.push(word.clone()),
        }
    }
    let legal_misses = count(&legal)
        .into_iter()
        .map(|(word, asked)| (asked - unused.get(&word).copied().unwrap_or(0)).max(0))
        .sum::<i64>();
    if suggest {
        let [word] = &missing[..] else { return None };
        let near = word.len() >= 4
            && unused
                .iter()
                .any(|(other, left)| *left > 0 && other.len() >= 4 && one_edit(word, other));
        return near.then_some(Rank { order: [4, 1, extra, length], kind: "one_edit_suggestion" });
    }
    if missing.is_empty() {
        return Some(Rank { order: [2, legal_misses, extra, length], kind: "exact_tokens" });
    }
    missing.sort_by(|a, b| b.len().cmp(&a.len()).then(a.cmp(b)));
    for word in &missing {
        let (_, left) = unused
            .iter_mut()
            .find(|(other, left)| **left > 0 && word.len() >= 3 && other.starts_with(word))?;
        *left -= 1;
    }
    let order = [3, missing.len() as i64 + legal_misses, extra, length];
    Some(Rank { order, kind: "token_prefix" })
}

fn count(words: &[String]) -> BTreeMap<String, i64> {
    let mut out = BTreeMap::new();
    for word in words {
        *out.entry(word.clone()).or_default() += 1;
    }
    out
}

/// Words that one question to a directory carries, so that its address stays short.
const ASKED_WORDS: usize = 6;

/// Fragments of the words a directory search must find, longest first. A longer name is told
/// apart with [`rank`] in the answer.
pub fn search_words(query: &str) -> Vec<String> {
    let forms = &FORMS[..POLICY_FORMS];
    let asked = collapse(&words(query), forms);
    let mut core: Vec<String> =
        asked.iter().filter(|word| !forms.iter().any(|(form, ..)| form == word)).cloned().collect();
    if core.is_empty() {
        core = words(query);
    }
    core.sort_by(|a, b| b.len().cmp(&a.len()).then(a.cmp(b)));
    core.dedup();
    core.truncate(ASKED_WORDS);
    core
}

/// A name in capitals written as a person would: `SANTA MARTA` becomes `Santa Marta`. Names
/// that already mix capitals stay as they are.
pub fn title(text: &str) -> String {
    capitals(text, |_| None)
}

/// The same for the name of a company, which keeps its legal form as people write it:
/// `PAPELES DEL LLANO SAS` becomes `Papeles del Llano SAS`.
pub fn company(text: &str) -> String {
    capitals(text, label)
}

fn capitals(text: &str, known: impl Fn(&str) -> Option<&'static str>) -> String {
    if text.chars().any(char::is_lowercase) {
        return text.to_owned();
    }
    let word = |(index, word): (usize, &str)| {
        let lower = word.to_lowercase();
        if let Some(known) = known(&lower.replace('.', "")).filter(|_| index > 0) {
            return known.to_owned();
        }
        if index > 0
            && matches!(
                lower.as_str(),
                "de" | "del" | "la" | "las" | "los" | "para" | "por" | "y" | "e"
            )
        {
            return lower;
        }
        if lower.contains('.') {
            return word.to_owned();
        }
        capital(&lower)
    };
    text.split_whitespace().enumerate().map(word).collect::<Vec<_>>().join(" ")
}

/// Words in capitals written as a sentence: `SOCIEDAD ANONIMA` becomes `Sociedad anónima`.
/// Abbreviated legal forms keep their usual label, and texts that mix capitals stay as they are.
pub fn sentence(text: &str) -> String {
    if text.chars().any(char::is_lowercase) {
        return text.to_owned();
    }
    let word = |(index, word): (usize, &str)| {
        if let Some(label) = label(&word.to_lowercase()) {
            return label.to_owned();
        }
        let right = accented(word);
        if index == 0 { capital(&right) } else { right }
    };
    text.split_whitespace().enumerate().map(word).collect::<Vec<_>>().join(" ")
}

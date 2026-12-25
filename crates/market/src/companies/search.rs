//! Finds companies by tax number or by name, and says how each one matched.

use std::collections::HashSet;

use traza_kit::{
    Error, Result, nit,
    text::{fold, words},
};
use traza_net::{
    Expr,
    lake::{all, any, has_any, starts},
};
use traza_web::App;

use super::directory::{Company, Directory, POOL, Reading};
use crate::{
    contracts::is_company,
    names::{self, Rank},
    portal::refused,
};

/// Alternatives offered when no name matches.
const SUGGESTIONS: usize = 5;

/// Words that the question for those alternatives carries. Each one repeats the others.
const NEAR_WORDS: usize = 3;

/// What a person asked for.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Asked {
    /// A tax number without its check digit.
    Nit(String),
    Name(String),
}

impl Asked {
    /// Tells a number from a name, and checks either.
    pub fn parse(text: &str) -> Result<Self> {
        let refused = |code| refused(code, "query");
        let text = text.split_whitespace().collect::<Vec<_>>().join(" ");
        if !(3..=120).contains(&text.chars().count()) {
            return Err(refused("DIRECTORY_QUERY_INVALID"));
        }
        let letters: String = fold(&text).chars().filter(char::is_ascii_alphabetic).collect();
        if letters.is_empty() || letters == "nit" {
            let number = nit::parse(&text).filter(|nit| is_company(&nit.base));
            let number = number.ok_or_else(|| refused("DIRECTORY_NIT_INVALID"))?;
            if number.check_digit == nit::CheckDigit::Invalid {
                return Err(refused("DIRECTORY_DV_INVALID"));
            }
            return Ok(Self::Nit(number.base));
        }
        let words = words(&text);
        let telling =
            words.iter().any(|word| word.chars().filter(|c| c.is_alphabetic()).count() >= 3);
        if words.len() > 12 || !telling {
            return Err(refused("DIRECTORY_QUERY_INVALID"));
        }
        Ok(Self::Name(text))
    }

    /// The question as it may be shown or stored: numbers keep their last three digits.
    pub fn public(&self) -> String {
        match self {
            Self::Nit(base) => masked(base),
            Self::Name(name) => words(name).join(" "),
        }
    }
}

/// `******101`
pub fn masked(base: &str) -> String {
    format!("******{}", base.get(base.len().saturating_sub(3)..).unwrap_or_default())
}

/// A company with the reason it is in the answer.
pub struct Match {
    pub company: Company,
    pub rank: Rank,
}

/// What each directory answered to a question.
pub struct Answer {
    pub asked: Asked,
    /// Best first.
    pub matches: Vec<Match>,
    /// Names one letter away, only when nothing matched.
    pub suggestions: Vec<Match>,
    pub readings: Vec<(Directory, Result<Reading>)>,
    /// Some directory had more rows than one search looks at.
    pub cut: bool,
    /// Rows looked at, counting those read twice.
    pub scanned: usize,
}

impl Answer {
    /// Directories that could not be read, with the reason.
    pub fn failures(&self) -> impl Iterator<Item = (Directory, &Error)> {
        self.readings
            .iter()
            .filter_map(|(directory, read)| Some((*directory, read.as_ref().err()?)))
    }

    /// Whether some directory answered, even if it had nothing.
    pub fn answered(&self) -> bool {
        self.readings.iter().any(|(_, read)| read.is_ok())
    }

    /// The failure to report when no directory answered.
    pub fn nothing_read(self) -> Result<Self> {
        if self.answered() {
            return Ok(self);
        }
        match self.readings.into_iter().find_map(|(_, read)| read.err()) {
            Some(error) => Err(error),
            None => Err(Error::internal("no directory was asked")),
        }
    }
}

/// Every description of the company with a number.
pub async fn by_nit(app: &App, base: &str) -> Answer {
    let wanted = [base.to_owned()];
    let readings = every(app, |directory| Some(directory.numbered(&wanted))).await;
    let order = Rank { order: [0; 4], kind: "exact_nit" };
    let mut answer = Answer::new(Asked::Nit(base.to_owned()), readings);
    answer.matches = answer.rank(|company| (company.nit == base).then(|| order.clone()));
    answer
}

/// Companies that answer a question. A directory that fails never hides the others.
pub async fn search(app: &App, asked: &Asked) -> Answer {
    let name = match asked {
        Asked::Nit(base) => return by_nit(app, base).await,
        Asked::Name(name) => name,
    };
    let words = names::search_words(name);
    let every_word =
        |directory: Directory| Some(all(words.iter().map(|word| directory.named(word))));
    let mut answer = Answer::new(asked.clone(), every(app, every_word).await);
    if answer.cut {
        // Too many names contain the words. The ones that begin like the question go first.
        let first = every(app, |directory| {
            let cut = answer.reading(directory).is_some_and(|read| !read.evidence.complete);
            cut.then(|| all([beginning(directory, name), every_word(directory).unwrap_or(all([]))]))
        });
        let more = first.await;
        answer.add(more);
    }
    answer.matches = answer.rank(|company| names::rank(name, &company.name, false));
    if answer.matches.is_empty() {
        let telling = &words[..words.len().min(NEAR_WORDS)];
        let near = every(app, |directory| one_letter_away(directory, telling)).await;
        answer.add(near);
        answer.suggestions = answer.rank(|company| names::rank(name, &company.name, true));
        answer.suggestions.truncate(SUGGESTIONS);
    }
    answer
}

/// Asks the three directories at the same time.
async fn every(
    app: &App,
    wanted: impl Fn(Directory) -> Option<Expr>,
) -> Vec<(Directory, Result<Reading>)> {
    let read = |directory: Directory| {
        let wanted = wanted(directory);
        async move {
            match wanted {
                Some(wanted) => Some((directory, directory.read(app, wanted, POOL).await)),
                None => None,
            }
        }
    };
    let [a, b, c] = [Directory::Registry, Directory::Suppliers, Directory::Largest].map(read);
    let (a, b, c) = tokio::join!(a, b, c);
    [a, b, c].into_iter().flatten().collect()
}

/// Names that begin with the question, in the two ways the directories write capitals.
fn beginning(directory: Directory, name: &str) -> Expr {
    let column = directory.name_column();
    any([starts(column, &name.to_uppercase()), starts(column, name)])
}

/// Names that have every word but one, and half of that one. A single wrong letter always
/// leaves one half of the word intact.
fn one_letter_away(directory: Directory, words: &[String]) -> Option<Expr> {
    let column = directory.name_column();
    let options =
        words.iter().enumerate().filter(|(_, word)| word.len() >= 4).map(|(index, word)| {
            let half = word.len() / 2;
            let halves = [word.get(..half), word.get(half..)].into_iter().flatten();
            let others = words.iter().enumerate().filter(|(other, _)| *other != index);
            let others = others.map(|(_, word)| directory.named(word));
            all(others.chain([has_any(column, halves)]))
        });
    let options: Vec<Expr> = options.collect();
    (!options.is_empty()).then(|| any(options))
}

impl Answer {
    fn new(asked: Asked, readings: Vec<(Directory, Result<Reading>)>) -> Self {
        let mut answer = Self {
            asked,
            matches: Vec::new(),
            suggestions: Vec::new(),
            readings: Vec::new(),
            cut: false,
            scanned: 0,
        };
        answer.add(readings);
        answer
    }

    fn reading(&self, directory: Directory) -> Option<&Reading> {
        let (_, read) = self.readings.iter().find(|(known, _)| *known == directory)?;
        read.as_ref().ok()
    }

    /// Joins further rows of the same directories.
    fn add(&mut self, readings: Vec<(Directory, Result<Reading>)>) {
        for (directory, read) in readings {
            if let Ok(read) = &read {
                self.cut |= !read.evidence.complete;
                self.scanned += read.evidence.rows;
            }
            let known = self.readings.iter_mut().find(|(known, _)| *known == directory);
            match (known, read) {
                (Some((_, Ok(known))), Ok(read)) => known.join(read),
                (Some((_, known @ Err(_))), read) => *known = read,
                // What was already read still holds when a second look fails.
                (Some(_), Err(_)) => self.cut = true,
                (None, read) => self.readings.push((directory, read)),
            }
        }
    }

    fn rank(&self, rank: impl Fn(&Company) -> Option<Rank>) -> Vec<Match> {
        let companies = self.readings.iter().filter_map(|(_, read)| read.as_ref().ok());
        let mut out: Vec<Match> = companies
            .flat_map(|read| &read.companies)
            .filter_map(|company| Some(Match { rank: rank(company)?, company: company.clone() }))
            .collect();
        // Under one number the registry goes first, because it has the name in force.
        let numbered = matches!(self.asked, Asked::Nit(_));
        out.sort_by_cached_key(|Match { rank, company }| {
            (
                rank.order,
                numbered.then_some(company.directory),
                words(&company.name).join(" "),
                company.in_capitals(),
                company.directory,
                company.candidate_id.clone(),
            )
        });
        let mut seen = HashSet::new();
        out.retain(|item| seen.insert(item.company.candidate_id.clone()));
        out
    }
}

//! How one row becomes an entry. Files and the form for a single entry go through here, so
//! both accept the same and refuse the same. Problems are codes: they never repeat the text.

use std::collections::BTreeMap;

use chrono::{Datelike, NaiveDate};
use traza_kit::{List, nit, nit::CheckDigit};

use super::{
    model::{
        Category, DigitOrigin, EntryContent, EntryDraft, EntryNit, Field, MAX_ALIASES, Name,
        PrivateNote, Reference,
    },
    text::{UNSAFE, normalized},
};
use crate::tabular::key;

/// Leading characters that make a spreadsheet run a cell as a formula.
pub const FORMULA: [char; 7] = ['=', '+', '-', '@', '\t', '\r', '\n'];

/// What was read from one row.
#[derive(Default)]
pub struct Reading {
    /// Only when there are no errors.
    pub content: Option<EntryContent>,
    pub errors: Vec<String>,
    pub notes: Vec<String>,
}

/// The cells of a row by what they hold.
pub type Cells = BTreeMap<Field, Vec<String>>;

impl EntryDraft {
    pub fn cells(&self) -> Cells {
        let one = |text: &str| vec![text.to_owned()];
        BTreeMap::from([
            (Field::Identifier, one(self.identifier.as_str())),
            (Field::PrimaryName, one(self.primary_name.as_str())),
            (Field::Alias, self.aliases.iter().map(|alias| alias.as_str().to_owned()).collect()),
            (Field::Category, one(self.category.as_str())),
            (Field::PrivateNote, one(self.private_note.as_str())),
            (Field::SourceReference, one(self.source_reference.as_str())),
            (Field::ValidUntil, one(self.valid_until.as_str())),
        ])
    }
}

struct Reader {
    cells: Cells,
    errors: Vec<&'static str>,
    notes: Vec<&'static str>,
}

/// Reads a row. `category` is the one for rows that bring none.
pub fn read(cells: Cells, today: NaiveDate, category: Option<&Category>) -> Reading {
    let mut reader = Reader { cells, errors: Vec::new(), notes: Vec::new() };
    let content = reader.entry(today, category);
    let sorted = |mut codes: Vec<&'static str>| {
        codes.sort_unstable();
        codes.dedup();
        codes.into_iter().map(str::to_owned).collect::<Vec<_>>()
    };
    let errors = sorted(reader.errors);
    let content = content.filter(|_| errors.is_empty());
    Reading { content, errors, notes: sorted(reader.notes) }
}

impl Reader {
    fn entry(&mut self, today: NaiveDate, category: Option<&Category>) -> Option<EntryContent> {
        for values in self.cells.values_mut() {
            for value in values.iter_mut() {
                *value = value.trim().to_owned();
                // The quote a spreadsheet export adds so that a cell is not run as a formula.
                if value.strip_prefix('\'').is_some_and(|rest| rest.starts_with(FORMULA)) {
                    value.remove(0);
                    self.notes.push("FORMULA_ESCAPE_REMOVED");
                }
                // People write a dash or a dot where they have nothing to say.
                if !value.chars().any(char::is_alphanumeric) {
                    value.clear();
                }
            }
        }
        let nit = self.nit();
        let name = self.one(Field::PrimaryName);
        if name.is_empty() {
            self.errors.push("ROW_NAME_REQUIRED");
        }
        let aliases = self.aliases(&name);
        let declared = self.one(Field::Category);
        let category = match (declared.is_empty(), category) {
            (false, _) => declared,
            (true, Some(default)) => {
                self.notes.push("DEFAULT_CATEGORY_APPLIED");
                default.to_string()
            }
            (true, None) => {
                self.errors.push("ROW_CATEGORY_REQUIRED");
                declared
            }
        };
        let valid_until = self.valid_until(today);
        let written = self.cells.iter().filter(|(field, _)| **field != Field::ValidUntil);
        if written.flat_map(|(_, values)| values).any(|value| value.starts_with(FORMULA)) {
            self.notes.push("FORMULA_PREFIX_NEUTRALIZED_ON_EXPORT");
        }
        if !self.errors.is_empty() {
            return None;
        }
        let note = self.one(Field::PrivateNote);
        let reference = self.one(Field::SourceReference);
        let built = build(nit, &name, &aliases, &category, &note, &reference, valid_until);
        match built {
            Ok(content) => {
                let same = *content.primary_name == *name
                    && content.aliases.iter().map(|a| &**a).eq(aliases.iter().map(String::as_str));
                if !same {
                    self.notes.push("NAME_WHITESPACE_NORMALIZED");
                }
                Some(content)
            }
            Err(code) => {
                self.errors.push(code);
                None
            }
        }
    }

    /// The only value of a field. Two different ones are an error, never a choice.
    fn one(&mut self, field: Field) -> String {
        let values = self.cells.get(&field).map(Vec::as_slice).unwrap_or_default();
        let mut written = values.iter().filter(|value| !value.is_empty());
        let first = written.next().cloned().unwrap_or_default();
        if written.next().is_some() {
            self.errors.push("ROW_FIELD_REPEATED");
        }
        first
    }

    fn nit(&mut self) -> Option<EntryNit> {
        let written = self.one(Field::Identifier);
        if written.is_empty() {
            return None;
        }
        // Databases export `900123456.0` when a column has empty rows.
        let value = match written.rsplit_once(['.', ',']) {
            Some((whole, zeros))
                if whole.len() >= 9
                    && whole.bytes().all(|b| b.is_ascii_digit())
                    && zeros.bytes().all(|b| b == b'0') =>
            {
                whole
            }
            // The digit was in a column of its own.
            _ => written.trim_end_matches(['-', ' ']),
        };
        let Some(read) = nit::parse(value) else {
            self.errors.push("ROW_NIT_INVALID");
            return None;
        };
        let origin = match read.check_digit {
            CheckDigit::Valid => DigitOrigin::Declared,
            CheckDigit::Absent => DigitOrigin::Calculated,
            CheckDigit::Invalid => {
                let company = EntryNit::new(&read.base, DigitOrigin::Declared).is_some();
                self.errors.push(if company { "ROW_DV_MISMATCH" } else { "ROW_NIT_OUTSIDE_SCOPE" });
                return None;
            }
        };
        let Some(entry) = EntryNit::new(&read.base, origin) else {
            let ten = read.base.len() == 10;
            self.errors.push(if ten { "ROW_NIT_FORMAT" } else { "ROW_NIT_OUTSIDE_SCOPE" });
            return None;
        };
        if written != entry.value && written != entry.full() {
            self.notes.push("NIT_FORMAT_NORMALIZED");
        }
        if origin == DigitOrigin::Calculated {
            self.notes.push("DV_CALCULATED_NOT_DECLARED");
        }
        Some(entry)
    }

    /// Other names, without the ones that only repeat the first.
    fn aliases(&mut self, name: &str) -> Vec<String> {
        let written = self.cells.get(&Field::Alias).map(Vec::as_slice).unwrap_or_default();
        let mut seen = vec![normalized(name)];
        let mut kept = Vec::new();
        for alias in written.iter().flat_map(|value| value.split('|')).map(str::trim) {
            let same = normalized(alias);
            if same.is_empty() {
                continue;
            }
            if seen.contains(&same) {
                self.notes.push("ALIAS_REPEATED");
                continue;
            }
            seen.push(same);
            kept.push(alias.to_owned());
        }
        if kept.len() > MAX_ALIASES {
            self.errors.push("ROW_ALIAS_LIMIT");
        }
        kept
    }

    fn valid_until(&mut self, today: NaiveDate) -> Option<NaiveDate> {
        let written = self.one(Field::ValidUntil);
        if written.is_empty() {
            return None;
        }
        const OPEN: [&str; 7] = [
            "indefinido",
            "indefinida",
            "permanente",
            "sin fecha",
            "sin vencimiento",
            "no aplica",
            "n a",
        ];
        if OPEN.contains(&key(&written).as_str()) {
            self.notes.push("VALID_UNTIL_OPEN");
            return None;
        }
        let Some(date) = date(&written) else {
            self.errors.push("ROW_VALID_UNTIL_INVALID");
            return None;
        };
        if date.to_string() != written {
            self.notes.push("VALID_UNTIL_REFORMATTED");
        }
        if date < today {
            self.errors.push("ROW_VALID_UNTIL_PAST");
        }
        Some(date)
    }
}

fn build(
    identifier: Option<EntryNit>,
    name: &str,
    aliases: &[String],
    category: &str,
    note: &str,
    reference: &str,
    valid_until: Option<NaiveDate>,
) -> Result<EntryContent, &'static str> {
    let row = |code: &'static str| match code {
        UNSAFE => "ROW_TEXT_UNSAFE",
        "TEXT_TOO_LONG" => "ROW_TEXT_TOO_LONG",
        _ => "ROW_TEXT_TOO_SHORT",
    };
    let aliases = aliases.iter().map(|alias| Name::new(alias)).collect::<Result<Vec<_>, _>>();
    let content = EntryContent {
        identifier,
        primary_name: Name::new(name).map_err(row)?,
        aliases: List::new(aliases.map_err(row)?).map_err(|_| "ROW_ALIAS_LIMIT")?,
        category: Category::new(category).map_err(row)?,
        private_note: PrivateNote::new(note).map_err(row)?,
        source_reference: Reference::new(reference).map_err(row)?,
        valid_until,
    };
    if content.named() { Ok(content) } else { Err("ROW_NAMES_INVALID") }
}

/// A date the way people write it in Colombia: `2026-12-31`, `31/12/2026`, `31-12-26` or
/// `31 de diciembre de 2026`, with or without a time. The month never goes first: a date that
/// only makes sense that way is refused.
pub fn date(text: &str) -> Option<NaiveDate> {
    let text = text.trim();
    let text = match text.as_bytes().get(10) {
        Some(b'T') => text.get(..10)?,
        _ => text,
    };
    let folded = key(text);
    let words: Vec<&str> =
        folded.split(' ').filter(|word| !matches!(*word, "de" | "del") && !weekday(word)).collect();
    let [first, second, third, time @ ..] = words.as_slice() else { return None };
    let clock = |word: &&str| word.len() <= 3 && word.bytes().all(|b| b.is_ascii_digit());
    if time.len() > 4 || !time.iter().all(clock) {
        return None;
    }
    let (year, month, day) =
        if first.len() == 4 { (first, second, third) } else { (third, second, first) };
    let year = match year.len() {
        4 => year.parse().ok()?,
        2 => 2000 + year.parse::<i32>().ok()?,
        _ => return None,
    };
    let month = month.parse().ok().or_else(|| month_named(month))?;
    if day.len() > 2 {
        return None;
    }
    NaiveDate::from_ymd_opt(year, month, day.parse().ok()?).filter(|date| date.year() >= 1900)
}

fn weekday(word: &str) -> bool {
    matches!(word, "lunes" | "martes" | "miercoles" | "jueves" | "viernes" | "sabado" | "domingo")
}

fn month_named(word: &str) -> Option<u32> {
    const MONTHS: [&str; 12] = [
        "enero",
        "febrero",
        "marzo",
        "abril",
        "mayo",
        "junio",
        "julio",
        "agosto",
        "septiembre",
        "octubre",
        "noviembre",
        "diciembre",
    ];
    if word == "setiembre" {
        return Some(9);
    }
    let at = MONTHS.iter().position(|month| word.len() >= 3 && month.starts_with(word))?;
    u32::try_from(at + 1).ok()
}

//! How often a buyer comes back, and when it should buy again.
//!
//! Everything here is an estimate made from the months in which contracts were signed. Public
//! budgets are yearly, so the same month of another year weighs as much as a steady interval.

use chrono::{Datelike, NaiveDate};

/// A calendar month, counted so that months can be subtracted.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Month(i32);

const NAMES: [&str; 12] = [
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

impl Month {
    pub fn of(date: NaiveDate) -> Self {
        Self(date.year() * 12 + date.month0() as i32)
    }

    #[must_use]
    pub const fn plus(self, months: i32) -> Self {
        Self(self.0 + months)
    }

    /// Months from `other` to this one.
    pub const fn since(self, other: Self) -> i32 {
        self.0 - other.0
    }

    fn position(self) -> i32 {
        self.0.rem_euclid(12)
    }

    /// `febrero`
    pub fn name(self) -> &'static str {
        NAMES[self.position() as usize]
    }

    /// `febrero de 2027`
    pub fn long(self) -> String {
        format!("{} de {}", self.name(), self.0.div_euclid(12))
    }

    /// `feb 2027`
    pub fn short(self) -> String {
        format!("{} {}", &self.name()[..3], self.0.div_euclid(12))
    }

    /// `feb ’27`, for the axis of a chart.
    pub fn tick(self) -> String {
        format!("{} ’{:02}", &self.name()[..3], self.0.div_euclid(12) % 100)
    }
}

/// What the months say about a buyer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Pattern {
    /// A single round. Nothing can be estimated from it.
    Once,
    /// Buys in most months.
    Steady,
    /// Three rounds or more, always about the same number of months apart.
    Every(i32),
    /// The same months every year.
    Yearly(Vec<Month>),
    /// Only two rounds, this many months apart.
    Twice(i32),
    /// Several rounds without order.
    Irregular,
}

/// Where the expected purchase stands today.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Due {
    /// This month or later.
    Ahead,
    /// It should have happened by now.
    Late,
    /// There is nothing to expect.
    Unknown,
    /// It has been missing for so long that the buyer probably stopped.
    Stopped,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Rhythm {
    /// Months in which a round of purchases started, oldest first.
    pub rounds: Vec<Month>,
    pub pattern: Pattern,
    pub next: Option<Month>,
    /// Two rounds make a hint; three or more make an estimate.
    pub firm: bool,
    pub due: Due,
}

/// Reads the months with purchases. Consecutive months count as one round, because a yearly
/// purchase often takes two contracts.
pub fn read(months: impl IntoIterator<Item = Month>, today: Month) -> Rhythm {
    let mut months: Vec<Month> = months.into_iter().collect();
    months.sort_unstable();
    months.dedup();
    let rounds = rounds(&months);
    let (pattern, next, firm) = pattern(&months, &rounds);
    let due = match next {
        None => Due::Unknown,
        Some(next) if next >= today => Due::Ahead,
        Some(next) if today.since(next) <= 6 => Due::Late,
        Some(_) => Due::Stopped,
    };
    Rhythm { rounds, pattern, next, firm, due }
}

fn rounds(months: &[Month]) -> Vec<Month> {
    let mut out = Vec::new();
    let mut before: Option<Month> = None;
    for month in months {
        if before.is_none_or(|before| month.since(before) > 1) {
            out.push(*month);
        }
        before = Some(*month);
    }
    out
}

fn pattern(months: &[Month], rounds: &[Month]) -> (Pattern, Option<Month>, bool) {
    let (Some(first), Some(last)) = (months.first(), months.last()) else {
        return (Pattern::Once, None, false);
    };
    let span = last.since(*first) + 1;
    if months.len() >= 6 && months.len() as i32 * 10 >= span * 6 {
        return (Pattern::Steady, Some(last.plus(1)), true);
    }
    let Some(latest) = rounds.last().filter(|_| rounds.len() > 1) else {
        return (Pattern::Once, None, false);
    };
    let mut gaps: Vec<i32> = rounds.windows(2).map(|pair| pair[1].since(pair[0])).collect();
    if let [gap] = gaps[..] {
        return (Pattern::Twice(gap), Some(latest.plus(gap)), false);
    }
    gaps.sort_unstable();
    let middle = gaps[gaps.len() / 2];
    let slack = (middle / 4).max(1);
    if gaps.iter().all(|gap| (gap - middle).abs() <= slack) {
        return (Pattern::Every(middle), Some(latest.plus(middle)), true);
    }
    let seasons = seasons(rounds);
    let next = seasons.iter().map(|season| season.plus(12)).min();
    match next {
        Some(next) => (Pattern::Yearly(seasons), Some(next), true),
        None => (Pattern::Irregular, None, false),
    }
}

/// Latest round of each time of the year that already repeated in the year before it.
fn seasons(rounds: &[Month]) -> Vec<Month> {
    let same = |a: Month, b: Month| (a.since(b) - 12).abs() <= 1;
    let mut out: Vec<Month> = rounds
        .iter()
        .filter(|round| rounds.iter().any(|before| same(**round, *before)))
        .filter(|round| !rounds.iter().any(|after| same(*after, **round)))
        .copied()
        .collect();
    out.sort_unstable_by_key(|month| month.position());
    out
}

impl Rhythm {
    /// The pattern as a sentence.
    pub fn sentence(&self) -> String {
        match &self.pattern {
            Pattern::Once => {
                "Compró en un solo momento del periodo, y eso no alcanza para estimar otra compra."
                    .into()
            }
            Pattern::Steady => "Compra casi todos los meses.".into(),
            Pattern::Every(12) => match self.rounds.last() {
                Some(month) => format!("Compra una vez al año, hacia {}.", month.name()),
                None => "Compra una vez al año.".into(),
            },
            Pattern::Every(months) => format!("Compra cada {months} meses."),
            Pattern::Yearly(months) => {
                let names: Vec<&str> = months.iter().map(|month| month.name()).collect();
                format!("Compra cada año en {}.", join(&names))
            }
            Pattern::Twice(months) => format!(
                "Compró dos veces, con {} de diferencia.",
                traza_kit::fmt::count(*months, "mes", "meses")
            ),
            Pattern::Irregular => "Compra varias veces, sin un ritmo claro.".into(),
        }
    }

    /// The pattern in a table cell.
    pub fn brief(&self) -> String {
        match &self.pattern {
            Pattern::Once => "Compró una vez".into(),
            Pattern::Twice(_) => "Compró dos veces".into(),
            Pattern::Steady => "Compra casi cada mes".into(),
            Pattern::Every(12) => "Compra una vez al año".into(),
            Pattern::Every(months) => format!("Compra cada {months} meses"),
            Pattern::Yearly(months) => match months.len() {
                1 => "Compra una vez al año".into(),
                times => format!("Compra {times} veces al año"),
            },
            Pattern::Irregular => "Compra sin un ritmo claro".into(),
        }
    }

    /// What to expect, or why nothing can be expected.
    pub fn outlook(&self) -> String {
        let Some(next) = self.next else {
            return "No hay cómo estimar la siguiente compra.".into();
        };
        let basis = if self.firm { "" } else { " Es una pista débil, con solo dos compras." };
        match self.due {
            Due::Late => format!(
                "Se esperaba otra compra hacia {} y todavía no aparece.{basis}",
                next.long()
            ),
            Due::Stopped => {
                format!(
                    "Se esperaba otra compra hacia {}. Quizá dejó de comprar.{basis}",
                    next.long()
                )
            }
            Due::Ahead | Due::Unknown => {
                format!("La siguiente se espera hacia {}.{basis}", next.long())
            }
        }
    }
}

/// `enero, febrero y marzo`
pub fn join<S: AsRef<str>>(parts: &[S]) -> String {
    match parts {
        [] => String::new(),
        [one] => one.as_ref().to_owned(),
        [first @ .., last] => {
            let first: Vec<&str> = first.iter().map(AsRef::as_ref).collect();
            let and = if last.as_ref().to_lowercase().starts_with(['i', 'í']) { "e" } else { "y" };
            format!("{} {and} {}", first.join(", "), last.as_ref())
        }
    }
}

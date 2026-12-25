//! Days between receiving an invoice and paying it. A period has the invoices that were paid in
//! it, whenever they arrived, because the ones that are still waiting cannot say how long they
//! will take.

use std::collections::BTreeMap;

use chrono::{Datelike, Months, NaiveDate, TimeDelta};
use rust_decimal::Decimal;
use serde::Serialize;
use traza_kit::time;

use super::Invoice;

/// Paid invoices that a period needs before it says how long the body takes. With fewer, one
/// invoice would change the answer.
pub const LEAST: u32 = 30;

traza_kit::choice! {
    /// How long an invoice waited, or why nobody knows.
    pub enum Wait {
        Month = "30" => "30 días o menos",
        Two = "60" => "De 31 a 60 días",
        Three = "90" => "De 61 a 90 días",
        Six = "180" => "De 91 a 180 días",
        Longer = "mas" => "Más de 180 días",
        Unpaid = "sin-pago" => "Sin fecha de pago",
        Apart = "aparte" => "No cuentan",
    }
}

impl Wait {
    /// The ones that are a number of days.
    pub const KNOWN: [Self; 5] = [Self::Month, Self::Two, Self::Three, Self::Six, Self::Longer];

    pub const fn of(days: u32) -> Self {
        match days {
            0..=30 => Self::Month,
            31..=60 => Self::Two,
            61..=90 => Self::Three,
            91..=180 => Self::Six,
            _ => Self::Longer,
        }
    }
}

/// A period of payments.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Span {
    /// The last twelve months.
    Last,
    Year(i32),
}

impl Span {
    /// First day, and the one after the last.
    pub fn bounds(self) -> (NaiveDate, NaiveDate) {
        let today = time::today();
        match self {
            Self::Last => (
                today.checked_sub_months(Months::new(12)).unwrap_or(today),
                today + TimeDelta::days(1),
            ),
            Self::Year(year) => {
                let first = |year| NaiveDate::from_ymd_opt(year, 1, 1).unwrap_or_default();
                (first(year), first(year + 1))
            }
        }
    }

    pub fn has(self, day: NaiveDate) -> bool {
        let (from, until) = self.bounds();
        from <= day && day < until
    }

    /// `en los últimos 12 meses`, `en 2025`
    pub fn within(self) -> String {
        match self {
            Self::Last => "en los últimos 12 meses".into(),
            Self::Year(year) => format!("en {year}"),
        }
    }
}

/// What the invoices of a period say.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct Pace {
    /// Paid invoices by the days that they waited.
    days: BTreeMap<u32, u32>,
    /// What those invoices add up to.
    pub value: Decimal,
    /// Received in the period, without a payment date.
    pub unpaid: u32,
    /// Day on which the oldest of those arrived.
    pub oldest: Option<NaiveDate>,
    /// Paid in the period without saying when they arrived.
    pub undated: u32,
    /// Paid before they arrived, or on a day that has not come.
    pub impossible: u32,
    /// Rejected, returned or cancelled.
    pub void: u32,
}

/// The day that places an invoice in a period.
pub fn day_of(invoice: &Invoice, today: NaiveDate) -> Option<NaiveDate> {
    invoice.paid.filter(|paid| *paid <= today).or(invoice.received).or(invoice.paid)
}

/// How long an invoice waited, or that it does not count.
pub fn wait_of(invoice: &Invoice, today: NaiveDate) -> Wait {
    wait(invoice.void(), invoice.received, invoice.paid, today)
}

fn wait(
    void: bool,
    received: Option<NaiveDate>,
    paid: Option<NaiveDate>,
    today: NaiveDate,
) -> Wait {
    match (received, paid) {
        _ if void => Wait::Apart,
        (Some(received), Some(paid)) if received <= paid && paid <= today => {
            Wait::of((paid - received).num_days().unsigned_abs() as u32)
        }
        (Some(_), None) => Wait::Unpaid,
        _ => Wait::Apart,
    }
}

impl Pace {
    pub fn of<'a>(invoices: impl IntoIterator<Item = &'a Invoice>, span: Span) -> Self {
        let (from, until) = span.bounds();
        let today = time::today();
        let mut pace = Self::default();
        for invoice in invoices {
            if !day_of(invoice, today).is_some_and(|day| from <= day && day < until) {
                continue;
            }
            let wait = pace.count(invoice.void(), invoice.received, invoice.paid, today);
            if Wait::KNOWN.contains(&wait) {
                pace.value += invoice.value.unwrap_or_default();
            }
        }
        pace
    }

    /// Counts one invoice of the period, without its value, and says how long it waited.
    pub fn count(
        &mut self,
        void: bool,
        received: Option<NaiveDate>,
        paid: Option<NaiveDate>,
        today: NaiveDate,
    ) -> Wait {
        let wait = wait(void, received, paid, today);
        match (wait, received, paid) {
            (Wait::Unpaid, ..) => {
                self.unpaid += 1;
                self.oldest = [self.oldest, received].into_iter().flatten().min();
            }
            (Wait::Apart, ..) if void => self.void += 1,
            (Wait::Apart, None, _) => self.undated += 1,
            (_, Some(received), Some(paid)) if wait != Wait::Apart => {
                self.wait((paid - received).num_days().unsigned_abs() as u32, 1);
            }
            _ => self.impossible += 1,
        }
        wait
    }

    /// Adds some invoices that waited the same.
    pub fn wait(&mut self, days: u32, invoices: u32) {
        *self.days.entry(days).or_default() += invoices;
    }

    /// Paid invoices with their two dates in order.
    pub fn paid(&self) -> u32 {
        self.days.values().sum()
    }

    /// Whether there are enough to say how long the body takes.
    pub fn known(&self) -> bool {
        self.paid() >= LEAST
    }

    /// Nothing of the period, not even what does not count.
    pub fn is_empty(&self) -> bool {
        *self == Self::default()
    }

    /// Days in which half of the invoices were paid.
    pub fn half(&self) -> Option<u32> {
        self.within(2, 4)
    }

    /// Days in which three of every four were paid.
    pub fn most(&self) -> Option<u32> {
        self.within(3, 4)
    }

    /// The fewest days that cover a share of the invoices.
    fn within(&self, part: u32, whole: u32) -> Option<u32> {
        if !self.known() {
            return None;
        }
        let wanted = (self.paid() * part).div_ceil(whole);
        let mut seen = 0;
        self.days.iter().find_map(|(days, invoices)| {
            seen += invoices;
            (seen >= wanted).then_some(*days)
        })
    }

    /// Paid invoices by how long they waited.
    pub fn waits(&self) -> [(Wait, u32); 5] {
        Wait::KNOWN.map(|wait| {
            let found = self.days.iter().filter(|(days, _)| Wait::of(**days) == wait);
            (wait, found.map(|(_, invoices)| *invoices).sum())
        })
    }

    /// Invoices that the period leaves out, with the reason in the page.
    pub const fn apart(&self) -> u32 {
        self.undated + self.impossible + self.void
    }
}

/// The years in which something was paid or received, the newest first.
pub fn years<'a>(invoices: impl IntoIterator<Item = &'a Invoice>) -> Vec<i32> {
    let today = time::today();
    let days = invoices.into_iter().filter_map(|invoice| day_of(invoice, today));
    let mut years: Vec<i32> = days.filter(|day| *day <= today).map(|day| day.year()).collect();
    years.sort_unstable_by(|a, b| b.cmp(a));
    years.dedup();
    years
}

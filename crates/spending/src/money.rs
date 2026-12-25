//! The three amounts of every public expense, and the budget that pays for it.

use std::{iter::Sum, ops::AddAssign};

use rust_decimal::Decimal;
use traza_kit::text::fold;
use traza_net::{Rec, lake::Select};

/// Pesos that a public body committed, owes because it already received something, and paid.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Amounts {
    pub committed: Decimal,
    pub owed: Decimal,
    pub paid: Decimal,
}

impl Amounts {
    /// Adds the three sums to a question.
    pub fn ask(select: Select) -> Select {
        select
            .sum("compromisos", "comprometido")
            .sum("obligaciones", "obligado")
            .sum("pagos", "pagado")
    }

    /// Reads what [`Amounts::ask`] asked for. A sum of nothing is zero.
    pub fn read(row: &Rec) -> Self {
        let amount = |name: &str| row.decimal(name).unwrap_or_default();
        Self { committed: amount("comprometido"), owed: amount("obligado"), paid: amount("pagado") }
    }

    pub fn is_zero(&self) -> bool {
        self.committed.is_zero() && self.owed.is_zero() && self.paid.is_zero()
    }

    /// Part of what was committed that is already paid, from 0 to 100.
    pub fn done(&self) -> Option<Decimal> {
        let share = self.paid.checked_mul(Decimal::ONE_HUNDRED)?.checked_div(self.committed)?;
        (self.committed > Decimal::ZERO).then_some(share)
    }

    /// Whether both say the same, give or take the pesos lost when each row was rounded.
    pub fn close_to(&self, other: &Self) -> bool {
        let near = |a: Decimal, b: Decimal| {
            (a - b).abs() <= Decimal::ONE_THOUSAND.max(a.abs().max(b.abs()) / Decimal::from(200))
        };
        near(self.committed, other.committed) && near(self.paid, other.paid)
    }
}

impl AddAssign for Amounts {
    fn add_assign(&mut self, other: Self) {
        self.committed += other.committed;
        self.owed += other.owed;
        self.paid += other.paid;
    }
}

impl Sum for Amounts {
    fn sum<I: Iterator<Item = Self>>(all: I) -> Self {
        all.fold(Self::default(), |mut total, one| {
            total += one;
            total
        })
    }
}

/// Whose budget an expense belongs to.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Budget {
    /// The budget of the year, and what earlier years had left committed for it.
    This,
    /// Commitments of earlier years that were still unpaid when the year began.
    Before,
}

impl Budget {
    /// The columns that say it.
    pub const COLUMNS: [&str; 2] = ["cod_vigencia_del_gasto", "nom_vigencia_del_gasto"];

    pub fn read(row: &Rec) -> Self {
        let name = row.known(Self::COLUMNS[1]).map(fold).unwrap_or_default();
        let kept = name.contains("reserva") || name.contains("por pagar");
        if kept || (name.is_empty() && matches!(row.text(Self::COLUMNS[0]), Some("2" | "3" | "5")))
        {
            Self::Before
        } else {
            Self::This
        }
    }
}

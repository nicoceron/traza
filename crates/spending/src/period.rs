//! How far into a year a report goes. Public bodies report four times a year, and each report adds
//! up everything since January.

/// The last month that a report covers: March, June, September or December.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Cut {
    pub year: i32,
    pub month: u32,
}

impl Cut {
    /// Reads `20260901`. A quarter is written with its last month, and the first one means the
    /// same.
    pub fn read(text: &str) -> Option<Self> {
        let digits: String = text.chars().filter(char::is_ascii_digit).collect();
        let year = digits.get(..4)?.parse().ok().filter(|year| (2000..2100).contains(year))?;
        let month = match digits.get(4..6)?.parse().ok()? {
            month @ (3 | 6 | 9 | 12) => month,
            month @ (1 | 4 | 7 | 10) => month + 2,
            _ => return None,
        };
        Some(Self { year, month })
    }

    pub const fn whole_year(self) -> bool {
        self.month == 12
    }

    fn name(self) -> &'static str {
        match self.month {
            3 => "marzo",
            6 => "junio",
            9 => "septiembre",
            _ => "diciembre",
        }
    }

    /// `Hasta septiembre`, for a year that is already said.
    pub fn label(self) -> String {
        if self.whole_year() { "Todo el año".into() } else { format!("Hasta {}", self.name()) }
    }

    /// `entre enero y septiembre de 2026`
    pub fn span(self) -> String {
        if self.whole_year() {
            format!("en todo {}", self.year)
        } else {
            format!("entre enero y {} de {}", self.name(), self.year)
        }
    }

    /// `enero a septiembre de 2026`
    pub fn title(self) -> String {
        if self.whole_year() {
            format!("todo {}", self.year)
        } else {
            format!("enero a {} de {}", self.name(), self.year)
        }
    }
}

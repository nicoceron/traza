//! What somebody wants to know, and the exact things that may be searched for it.

use std::collections::HashSet;

use serde::{Deserialize, Serialize};
use traza_cases::buyer::{Industry, Phase};
use traza_kit::{Check, Identifier, List, Rule, Str, nit, rule};
use traza_territory::answers::{Buyer, Population};

use crate::capability::Want;

pub const YEARS: [i32; 4] = traza_territory::recipes::YEARS;

/// The question is only read to find its topics. Nothing in it is searched unless somebody
/// writes it in one of the other fields.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Input {
    pub question: Str<8, 500>,
    #[serde(default)]
    pub subject_name: Option<Str<3, 120>>,
    #[serde(default)]
    pub subject_nit: Option<Str<9, 9>>,
    #[serde(default)]
    pub department: Option<Str<2, 2>>,
    #[serde(default)]
    pub comparator_department: Option<Str<2, 2>>,
    pub year: i32,
    #[serde(default)]
    pub procurement_term: Option<Str<3, 80>>,
    #[serde(default)]
    pub procurement_stages: List<Phase, 3>,
    #[serde(default)]
    pub requested_capabilities: List<Want, 10>,
    #[serde(default)]
    pub excluded_steps: List<Identifier, 20>,
    // These came later. When nobody uses them they are not written, so older plans keep their
    // digest.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub population: Option<Population>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub buyer_channel: Option<Buyer>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub buyer_industry: Option<Industry>,
}

impl Input {
    pub fn new(question: Str<8, 500>, year: i32) -> Self {
        Self {
            question,
            subject_name: None,
            subject_nit: None,
            department: None,
            comparator_department: None,
            year,
            procurement_term: None,
            procurement_stages: List::default(),
            requested_capabilities: List::default(),
            excluded_steps: List::default(),
            population: None,
            buyer_channel: None,
            buyer_industry: None,
        }
    }

    /// The company as it was written.
    pub fn subject(&self) -> Option<&str> {
        self.subject_name.as_deref().or(self.subject_nit.as_deref())
    }

    /// The departments, the main one first.
    pub fn departments(&self) -> impl Iterator<Item = &str> {
        self.department.iter().chain(&self.comparator_department).map(Str::as_str)
    }
}

/// A phrase that is looked for as it is written, never an address or a piece of a query.
fn literal(text: Option<&str>, forbidden: &[char]) -> bool {
    text.is_none_or(|text| {
        let spaced = text.split_whitespace().collect::<Vec<_>>().join(" ") == text;
        spaced && !text.contains("://") && !text.contains(forbidden)
    })
}

fn twice<T: std::hash::Hash + Eq>(items: &[T]) -> bool {
    items.iter().collect::<HashSet<_>>().len() != items.len()
}

impl Check for Input {
    fn check(&self) -> Result<(), Rule> {
        let name = literal(self.subject_name.as_deref(), &['<', '>', '\\', ';', '%', '=', '|']);
        rule!(name, "INVESTIGATION_SUBJECT_INVALID", "subject_name");
        let company = |digits: &str| {
            traza_market::contracts::is_company(digits) && nit::parse(digits).is_some()
        };
        rule!(
            self.subject_nit.as_deref().is_none_or(company),
            "INVESTIGATION_NIT_INVALID",
            "subject_nit"
        );
        let forbidden = ['%', '_', '\\', ';', '<', '>', '=', '?', '&'];
        rule!(
            literal(self.procurement_term.as_deref(), &forbidden),
            "INVESTIGATION_TERM_INVALID",
            "procurement_term"
        );
        rule!(YEARS.contains(&self.year), "INVESTIGATION_YEAR_INVALID", "year");
        let code = |code: &str| code.bytes().all(|b| b.is_ascii_digit());
        rule!(self.departments().all(code), "INVESTIGATION_DEPARTMENT_UNAVAILABLE", "department");
        let compared = self.comparator_department.as_deref();
        rule!(
            compared.is_none()
                || (self.department.is_some() && compared != self.department.as_deref()),
            "INVESTIGATION_COMPARATOR_INVALID",
            "comparator_department"
        );
        rule!(
            traza_territory::answers::buyer(self.population, self.buyer_channel).is_ok(),
            "INVESTIGATION_POPULATION_CHANNEL_MISMATCH",
            "buyer_channel"
        );
        rule!(!twice(&self.procurement_stages), "INVESTIGATION_STAGE_DUPLICATE");
        rule!(!twice(&self.requested_capabilities), "INVESTIGATION_CAPABILITY_DUPLICATE");
        rule!(!twice(&self.excluded_steps), "INVESTIGATION_EXCLUSION_DUPLICATE");
        if let Some(Industry::Declared { scheme, version, code }) = &self.buyer_industry {
            let known = matches!(scheme.as_str(), "CIIU" | "ISIC");
            let written = version.chars().next().is_some_and(|c| c.is_ascii_alphanumeric())
                && version.chars().all(|c| c.is_ascii_alphanumeric() || " ._-".contains(c));
            rule!(
                known && written && code.bytes().all(|b| b.is_ascii_digit()),
                "INVESTIGATION_INDUSTRY_INVALID",
                "buyer_industry"
            );
        }
        Ok(())
    }
}

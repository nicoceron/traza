//! Who owns a company, as someone declared it.
//!
//! Traza cannot consult any register of owners. What nobody declared and the chains that stop
//! half way are shown as missing, never as zero.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use rust_decimal::Decimal;
use serde::{Deserialize, Deserializer, Serialize};
use traza_kit::{Check, Error, List, Rule, Str, choice, rule};

use crate::slug::Slug;

choice! {
    pub enum PartyKind {
        Entity = "entity" => "Empresa u organización",
        Person = "natural_person" => "Persona",
    }
}

choice! {
    pub enum Scheme {
        Nit = "nit" => "NIT",
        Citizen = "cc" => "Cédula de ciudadanía",
        Foreigner = "ce" => "Cédula de extranjería",
        Passport = "passport" => "Pasaporte",
        ForeignTax = "foreign_tax_id" => "Identificación tributaria de otro país",
        Other = "other" => "Otra identificación",
    }
}

choice! {
    pub enum Directness {
        Direct = "direct" => "Directa",
        Indirect = "indirect" => "A través de otros",
    }
}

choice! {
    pub enum Measure {
        Economic = "economic" => "Participación",
        Voting = "voting" => "Votos",
    }
}

/// More than 0 and up to 100, with at most four decimals. Written as text, digits kept.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(transparent)]
pub struct Percentage(Decimal);

impl Percentage {
    pub fn new(value: Decimal) -> Result<Self, &'static str> {
        let valid = value > Decimal::ZERO && value <= Decimal::ONE_HUNDRED && value.scale() <= 4;
        if valid { Ok(Self(value)) } else { Err("OWNERSHIP_PERCENTAGE_INVALID") }
    }

    /// Reads what a person writes: `33,5`, `33.5` or `33,5 %`.
    pub fn parse(text: &str) -> Result<Self, &'static str> {
        let text = text.trim().trim_end_matches('%').trim_end().replace(',', ".");
        Self::new(text.parse().map_err(|_| "OWNERSHIP_PERCENTAGE_INVALID")?)
    }

    pub const fn value(self) -> Decimal {
        self.0
    }
}

impl<'de> Deserialize<'de> for Percentage {
    fn deserialize<D: Deserializer<'de>>(source: D) -> Result<Self, D::Error> {
        Self::new(<Decimal as Deserialize>::deserialize(source)?).map_err(serde::de::Error::custom)
    }
}

/// A person or company of the table.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Party {
    pub party_id: Slug,
    pub kind: PartyKind,
    pub name: Str<1, 300>,
    #[serde(default)]
    pub identifier_scheme: Option<Scheme>,
    #[serde(default)]
    pub identifier_value: Option<Str<1, 64>>,
    /// Whether every owner of this company is in the table. Only companies say it.
    #[serde(default)]
    pub chain_complete: Option<bool>,
}

impl Check for Party {
    fn check(&self) -> Result<(), Rule> {
        let identified = self.identifier_scheme.is_some() == self.identifier_value.is_some();
        rule!(identified, "OWNERSHIP_IDENTIFIER_INCOMPLETE", "identifier_value");
        let marked = (self.kind == PartyKind::Entity) == self.chain_complete.is_some();
        rule!(marked, "OWNERSHIP_CHAIN_MARKER_INVALID", "chain_complete");
        Ok(())
    }
}

/// What a party holds of the company being asked about, or of another company of the table.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Holding {
    pub holder: Slug,
    /// `None` is the company the declaration is about.
    #[serde(default)]
    pub target: Option<Slug>,
    pub directness: Directness,
    pub measure: Measure,
    pub percentage: Percentage,
    #[serde(default)]
    pub note: Str<0, 500>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Table {
    #[serde(default)]
    pub parties: List<Party, 100>,
    #[serde(default)]
    pub holdings: List<Holding, 200>,
}

impl Check for Table {
    fn check(&self) -> Result<(), Rule> {
        self.parties.check()
    }
}

/// How much of one company was declared, and how much is missing.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Total {
    pub target: Option<Slug>,
    pub directness: Directness,
    pub measure: Measure,
    pub declared: String,
    pub undeclared: String,
}

choice! {
    pub enum Gap {
        Incomplete = "declared_incomplete" => "Faltan dueños por declarar",
        WithoutHolders = "declared_complete_without_holders" => "Sus dueños no aparecen en la lista",
    }
}

/// A company whose owners are not all known.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChainGap {
    pub party_id: Slug,
    pub reason: Gap,
}

/// What a person holds in the end, following only direct shares that were declared.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Effective {
    pub party_id: Slug,
    pub measure: Measure,
    pub percentage: String,
    pub basis: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Summary {
    pub totals: Vec<Total>,
    pub chain_gaps: Vec<ChainGap>,
    pub effective: Vec<Effective>,
    pub natural_persons: usize,
    pub disclosure: String,
}

type Basis<'a> = (Option<&'a Slug>, Directness, Measure);

impl Table {
    /// Checks that the table makes sense and derives its totals, gaps and final shares.
    pub fn summary(&self) -> Result<Summary, Rule> {
        let totals = self.totals()?;
        self.without_cycles()?;
        let total = |((target, directness, measure), declared): (Basis<'_>, Decimal)| Total {
            target: target.cloned(),
            directness,
            measure,
            declared: written(declared),
            undeclared: written(Decimal::ONE_HUNDRED - declared),
        };
        Ok(Summary {
            totals: totals.into_iter().map(total).collect(),
            chain_gaps: self.gaps(),
            effective: self.effective(),
            natural_persons: self.persons().count(),
            disclosure: "declared_not_registry_verified".into(),
        })
    }

    pub fn party(&self, id: &str) -> Option<&Party> {
        self.parties.iter().find(|party| *party.party_id == *id)
    }

    fn persons(&self) -> impl Iterator<Item = &Party> {
        self.parties.iter().filter(|party| party.kind == PartyKind::Person)
    }

    /// Declared share of each company, in a stable order.
    fn totals(&self) -> Result<BTreeMap<Basis<'_>, Decimal>, Rule> {
        let parties: HashMap<_, _> = self.parties.iter().map(|p| (&p.party_id, p)).collect();
        rule!(parties.len() == self.parties.len(), "OWNERSHIP_PARTY_DUPLICATE");
        let mut seen = BTreeSet::new();
        let mut totals = BTreeMap::new();
        for held in &self.holdings {
            let target = held.target.as_ref();
            let known = parties.contains_key(&held.holder)
                && target.is_none_or(|target| parties.contains_key(target));
            rule!(known, "OWNERSHIP_PARTY_UNKNOWN");
            let company = target.and_then(|target| parties.get(target));
            let owned = company.is_none_or(|party| party.kind == PartyKind::Entity);
            rule!(owned, "OWNERSHIP_TARGET_NOT_ENTITY");
            rule!(target != Some(&held.holder), "OWNERSHIP_SELF_HOLDING");
            let once = seen.insert((&held.holder, target, held.directness, held.measure));
            rule!(once, "OWNERSHIP_HOLDING_DUPLICATE");
            let basis = (target, held.directness, held.measure);
            *totals.entry(basis).or_insert(Decimal::ZERO) += held.percentage.value();
        }
        let possible = totals.values().all(|declared| *declared <= Decimal::ONE_HUNDRED);
        rule!(possible, "OWNERSHIP_TOTAL_EXCEEDS_100");
        Ok(totals)
    }

    /// Fails when a company ends up owning itself through others.
    fn without_cycles(&self) -> Result<(), Rule> {
        let mut owners: BTreeMap<&Slug, BTreeSet<&Slug>> = BTreeMap::new();
        for held in &self.holdings {
            if let Some(target) = &held.target {
                owners.entry(target).or_default().insert(&held.holder);
            }
        }
        // Takes away, again and again, the companies that nobody left in the table owns.
        loop {
            let free: Vec<_> = owners
                .iter()
                .filter(|(_, by)| by.iter().all(|holder| !owners.contains_key(holder)))
                .map(|(target, _)| *target)
                .collect();
            if free.is_empty() {
                break;
            }
            for target in free {
                owners.remove(target);
            }
        }
        rule!(owners.is_empty(), "OWNERSHIP_CYCLE");
        Ok(())
    }

    fn gaps(&self) -> Vec<ChainGap> {
        let owned: BTreeSet<_> =
            self.holdings.iter().filter_map(|held| held.target.as_ref()).collect();
        let gap = |party: &Party| {
            let reason = match party.chain_complete {
                Some(false) => Gap::Incomplete,
                _ if !owned.contains(&party.party_id) => Gap::WithoutHolders,
                _ => return None,
            };
            Some(ChainGap { party_id: party.party_id.clone(), reason })
        };
        self.parties
            .iter()
            .filter(|party| party.kind == PartyKind::Entity)
            .filter_map(gap)
            .collect()
    }

    fn effective(&self) -> Vec<Effective> {
        let mut found = Vec::new();
        for party in self.persons() {
            for measure in [Measure::Economic, Measure::Voting] {
                let share = self.share(&party.party_id, measure, &mut HashMap::new())
                    * Decimal::ONE_HUNDRED;
                if share > Decimal::ZERO {
                    found.push(Effective {
                        party_id: party.party_id.clone(),
                        measure,
                        percentage: written(share.min(Decimal::ONE_HUNDRED)),
                        basis: "product_of_declared_direct_chain".into(),
                    });
                }
            }
        }
        found
    }

    /// Part of the company that a party holds directly and through others, from 0 to 1. Each
    /// party is worked out once: a small table can hide millions of paths.
    fn share<'a>(
        &'a self,
        party: &'a Slug,
        measure: Measure,
        known: &mut HashMap<&'a Slug, Decimal>,
    ) -> Decimal {
        if let Some(share) = known.get(party) {
            return *share;
        }
        let mut total = Decimal::ZERO;
        for held in &self.holdings {
            let counts = held.holder == *party
                && held.measure == measure
                && held.directness == Directness::Direct;
            if counts {
                let part = held.percentage.value() / Decimal::ONE_HUNDRED;
                total += match &held.target {
                    None => part,
                    Some(target) => part * self.share(target, measure, known),
                };
            }
        }
        known.insert(party, total);
        total
    }
}

/// Four decimals at most, without zeros at the end.
fn written(value: Decimal) -> String {
    value.round_dp(4).normalize().to_string()
}

/// A broken rule of a table as the answer to a command.
pub(crate) fn inconsistent(rule: Rule) -> Error {
    let why = traza_kit::error::explain(rule.code).unwrap_or("La lista de dueños no cuadra.");
    Error::invalid(rule.code, why)
}

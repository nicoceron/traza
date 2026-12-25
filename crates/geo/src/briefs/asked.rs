//! What a person asks a brief to answer, and the command that saves it.

use std::collections::BTreeMap;

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use traza_cases::work::{Content, CreateWork, Kind};
use traza_kit::{Check, Digest, Identifier, List, Rule, Str, Text, choice, rule};

use crate::{selection::Circle, service::Wanted};

type Checked = std::result::Result<(), Rule>;

choice! {
    /// What a brief is about.
    pub enum About {
        City = "city" => "Ciudad",
    }
}

fn city() -> About {
    About::City
}

/// A circle with the exact digits a person chose.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Spot {
    pub lon: Decimal,
    pub lat: Decimal,
    pub radius_m: Decimal,
}

impl Spot {
    pub fn circle(&self) -> Circle {
        // The digits as text give the nearest binary number, which a division would not.
        let near = |exact: Decimal| exact.to_string().parse().unwrap_or(f64::NAN);
        Circle { lon: near(self.lon), lat: near(self.lat), radius_m: near(self.radius_m) }
    }
}

/// One place to read, with the exact editions to read it from.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Chosen {
    pub label: Str<1, 120>,
    pub layer_id: String,
    pub revision_id: String,
    /// Null for the whole layer. It has to be said, never left out.
    #[serde(deserialize_with = "Option::deserialize")]
    pub circle: Option<Spot>,
    #[serde(default)]
    pub filters: BTreeMap<String, List<Str<1, 80>, 64>>,
    /// Hazard editions the census is compared with, by layer.
    #[serde(default)]
    pub related_revisions: BTreeMap<String, String>,
}

impl Chosen {
    pub(super) fn wanted(&self) -> Wanted {
        let texts = |values: &[Str<1, 80>]| values.iter().map(ToString::to_string).collect();
        Wanted {
            circle: self.circle.map(|spot| spot.circle()),
            filters: self.filters.iter().map(|(name, v)| (name.clone(), texts(v))).collect(),
            revision: Some(self.revision_id.clone()),
            related: Some(self.related_revisions.clone()),
        }
    }

    /// Whether both read the same thing, whatever they are called.
    fn same_as(&self, other: &Self) -> bool {
        let named = Self { label: self.label.clone(), ..other.clone() };
        *self == named
    }
}

/// Whether a text can be the identity of a layer.
pub fn is_layer(id: &str) -> bool {
    (3..=64).contains(&id.len())
        && id.starts_with(|c: char| c.is_ascii_lowercase())
        && id.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

/// Whether a text can be the identity of an edition, such as `20261201T060100Z-0a1b2c3d4e5f`.
pub fn is_revision(id: &str) -> bool {
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    let sealed = |part: &str| part.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    id.is_ascii()
        && id.len() == 29
        && digits(&id[..8])
        && &id[8..9] == "T"
        && digits(&id[9..15])
        && &id[15..17] == "Z-"
        && sealed(&id[17..])
}

impl Check for Chosen {
    fn check(&self) -> Checked {
        let field = "REQUEST_VALIDATION_FAILED";
        rule!(is_layer(&self.layer_id), field, "layer_id");
        rule!(is_revision(&self.revision_id), field, "revision_id");
        if let Some(spot) = &self.circle {
            let within = |value: Decimal, low: i64, high: i64| {
                (Decimal::from(low)..=Decimal::from(high)).contains(&value)
            };
            let valid = within(spot.lon, -180, 180)
                && within(spot.lat, -85, 85)
                && within(spot.radius_m, 10, 50_000);
            rule!(valid, "GEO_CIRCLE_INVALID", "circle");
        }
        let named = |name: &String| (1..=63).contains(&name.chars().count());
        let filters = self.filters.len() <= 10
            && self.filters.iter().all(|(name, values)| named(name) && !values.is_empty());
        rule!(filters, "GEO_BRIEF_FILTERS_INVALID", "filters");
        let related = self.related_revisions.len() <= 4
            && self.related_revisions.iter().all(|(id, rev)| is_layer(id) && is_revision(rev));
        rule!(related, field, "related_revisions");
        Ok(())
    }
}

/// What a person asks a brief to answer.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    #[serde(default = "city")]
    pub kind: About,
    pub title: Str<1, 200>,
    pub question: Text,
    pub selections: List<Chosen, 2>,
}

impl Check for Request {
    fn check(&self) -> Checked {
        rule!(!self.selections.is_empty(), "GEO_BRIEF_SELECTION_REQUIRED", "selections");
        for chosen in &self.selections {
            chosen.check()?;
        }
        if let [first, second] = &self.selections[..] {
            let distinct = first.label != second.label && !first.same_as(second);
            rule!(distinct, "GEO_BRIEF_DISTINCT_SELECTIONS_REQUIRED", "selections");
        }
        Ok(())
    }
}

/// A command that saves a brief as a new case.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Save {
    #[serde(default = "market")]
    pub kind: Kind,
    pub title: Str<1, 200>,
    pub content: Content,
    #[serde(default)]
    pub opportunity_case_id: Option<Identifier>,
    #[serde(default)]
    pub candidate_ids: List<Identifier, 10>,
    #[serde(default)]
    pub market_query: Str<0, 120>,
    #[serde(default)]
    pub market_family: Str<0, 80>,
    pub city_brief: Request,
    /// Digest of the preview the person saw.
    pub preview_sha256: Digest,
}

fn market() -> Kind {
    Kind::Market
}

impl Save {
    pub fn new(content: Content, city_brief: Request, preview_sha256: Digest) -> Self {
        Self {
            kind: Kind::Market,
            title: city_brief.title.clone(),
            content,
            opportunity_case_id: None,
            candidate_ids: List::default(),
            market_query: Str::default(),
            market_family: Str::default(),
            city_brief,
            preview_sha256,
        }
    }

    pub(super) fn case(&self) -> CreateWork {
        CreateWork {
            kind: self.kind,
            title: self.title.clone(),
            content: self.content.clone(),
            opportunity_case_id: self.opportunity_case_id.clone(),
            candidate_ids: self.candidate_ids.clone(),
            market_query: self.market_query.clone(),
            market_family: self.market_family.clone(),
        }
    }
}

impl Check for Save {
    fn check(&self) -> Checked {
        rule!(self.kind == Kind::Market, "REQUEST_VALIDATION_FAILED", "kind");
        self.case().check()?;
        self.city_brief.check()?;
        let same = self.title == self.city_brief.title
            && self.content.scope.question == self.city_brief.question
            && self.market_query.is_empty()
            && self.market_family.is_empty();
        rule!(same, "GEO_BRIEF_WORK_SCOPE_MISMATCH");
        Ok(())
    }
}

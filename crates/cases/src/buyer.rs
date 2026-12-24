//! Public procurement records a person picked, and what they plan to sell.

use std::collections::HashSet;

use chrono::{NaiveDate, TimeDelta};
use serde::{Deserialize, Serialize};
use traza_kit::{Check, List, Result, Rule, Str, choice, digest, rule};

use crate::work::Offering;

type Checked = Result<(), Rule>;

choice! {
    /// Phase of the public purchase a search looks at.
    pub enum Phase {
        Plans = "plans" => "Planes de compra",
        Processes = "processes" => "Procesos abiertos",
        Contracts = "contracts" => "Contratos firmados",
    }
}

impl Phase {
    pub const fn dataset(self) -> &'static str {
        match self {
            Self::Plans => "9sue-ezhx",
            Self::Processes => "p6dx-8zbt",
            Self::Contracts => "jbjy-vk9h",
        }
    }
    /// Date that orders and bounds the records of this phase.
    pub const fn date_basis(self) -> &'static str {
        match self {
            Self::Plans => "plan_year",
            Self::Processes => "first_publication",
            Self::Contracts => "signature",
        }
    }
    pub const fn geography_basis(self) -> &'static str {
        match self {
            Self::Plans => "national_only",
            Self::Processes | Self::Contracts => "buyer_registration",
        }
    }
}

choice! {
    pub enum Order {
        Recent = "recent" => "Más recientes",
        Upcoming = "upcoming" => "Próximos a cerrar",
    }
}

choice! {
    pub enum Channel {
        Public = "public_institutions" => "Entidades públicas",
        Private = "private_businesses" => "Empresas privadas",
        Households = "households" => "Hogares",
    }
}

/// Industry of the intended buyer, when the person knows it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "status", rename_all = "snake_case", deny_unknown_fields)]
pub enum Industry {
    Unknown {},
    Declared { scheme: Str<4, 4>, version: Str<1, 80>, code: Str<4, 4> },
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CommercialContext {
    pub schema_version: String,
    pub buyer_channel: Channel,
    pub buyer_industry: Industry,
}

/// A search over public purchases.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BuyerScope {
    pub stage: Phase,
    pub term: Str<3, 80>,
    pub year: i32,
    #[serde(default)]
    pub department: Option<Str<2, 2>>,
    #[serde(default = "twenty")]
    pub limit: u8,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub order: Option<Order>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub window_start: Option<NaiveDate>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub page: Option<u8>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub revision: Option<Str<1, 20>>,
}

fn twenty() -> u8 {
    20
}

impl BuyerScope {
    /// Last day of the ninety that a search for upcoming deadlines covers.
    pub fn window_end(&self) -> Option<NaiveDate> {
        self.window_start.map(|start| start + TimeDelta::days(90))
    }
}

impl Check for BuyerScope {
    fn check(&self) -> Checked {
        let plain = !self.term.contains(['%', '_', '\\', ';', '<', '>', '=', '?', '&', '\n', '\t'])
            && !self.term.contains("://")
            && !self.term.contains("  ");
        rule!(plain, "BUYER_TERM_INVALID", "term");
        rule!((2022..=9998).contains(&self.year), "BUYER_YEAR_INVALID", "year");
        rule!((1..=50).contains(&self.limit), "BUYER_LIMIT_INVALID", "limit");
        if let Some(code) = &self.department {
            rule!(
                code.bytes().all(|b| b.is_ascii_digit()),
                "BUYER_DEPARTMENT_INVALID",
                "department"
            );
            rule!(self.stage != Phase::Plans, "BUYER_PLANS_GEOGRAPHY_UNSUPPORTED", "department");
        }
        rule!(
            self.stage != Phase::Plans || self.order.is_none(),
            "BUYER_PLANS_ORDER_UNSUPPORTED",
            "order"
        );
        rule!(
            self.page.is_none() == self.revision.is_none(),
            "BUYER_PAGE_REVISION_REQUIRED",
            "page"
        );
        rule!(self.page.is_none_or(|page| (2..=10).contains(&page)), "BUYER_PAGE_INVALID", "page");
        rule!(
            (self.order == Some(Order::Upcoming)) == self.window_start.is_some(),
            "BUYER_WINDOW_REQUIRED",
            "window_start"
        );
        if let Some(start) = self.window_start {
            use chrono::Datelike;
            rule!(
                (self.year..=9998).contains(&start.year()),
                "BUYER_WINDOW_INVALID",
                "window_start"
            );
        }
        Ok(())
    }
}

/// One public record, exactly as published.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Observation {
    pub observation_id: String,
    pub source_row_id: String,
    pub record_id: String,
    pub buyer_name: String,
    pub buyer_identifier: Option<String>,
    pub buyer_department: Option<String>,
    pub buyer_city: Option<String>,
    pub description: String,
    pub classification: Option<String>,
    pub source_status: Option<String>,
    pub reference_date: Option<String>,
    pub end_date: Option<String>,
    pub source_url: Option<String>,
}

impl Observation {
    pub fn id(dataset: &str, source_row: &str) -> String {
        let hash = digest(&serde_json::json!({"dataset_id": dataset, "source_row_id": source_row}));
        format!("bo-{hash}")
    }

    /// Only links into the official procurement sites are kept.
    pub fn official_url(value: &str) -> bool {
        url::Url::parse(value).is_ok_and(|url| {
            url.scheme() == "https"
                && url.username().is_empty()
                && url.password().is_none()
                && url.port().is_none()
                && matches!(
                    url.host_str(),
                    Some(
                        "community.secop.gov.co" | "www.colombiacompra.gov.co" | "www.datos.gov.co"
                    )
                )
        })
    }
}

/// The complete answer to a search, sealed when it was read.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Snapshot {
    pub schema_version: String,
    pub snapshot_id: String,
    pub scope: BuyerScope,
    pub dataset_id: String,
    pub source_url: String,
    pub source_revision: String,
    pub date_basis: String,
    pub geography_basis: String,
    pub observed_at: String,
    pub query_sha256: String,
    pub schema_sha256: String,
    pub projection_sha256: String,
    pub rows: Vec<Observation>,
    pub returned_count: usize,
    pub truncated: bool,
    pub limitations: Vec<String>,
}

impl Snapshot {
    /// Fills in the digests that identify the snapshot.
    pub fn seal(mut self) -> Result<Self, traza_kit::Error> {
        self.returned_count = self.rows.len();
        self.projection_sha256 = digest(&self.rows);
        let mut raw = serde_json::to_value(&self)?;
        if let Some(object) = raw.as_object_mut() {
            object.remove("snapshot_id");
        }
        self.snapshot_id = format!("bd-{}", digest(&raw));
        Ok(self)
    }

    pub fn row(&self, observation: &str) -> Option<&Observation> {
        self.rows.iter().find(|row| row.observation_id == observation)
    }
}

/// Picks records of a search and turns them into a case.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SaveOpportunity {
    pub snapshot_id: String,
    pub observation_ids: List<String, 10>,
    pub title: Str<3, 300>,
    pub offering_kind: Offering,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub commercial_context: Option<CommercialContext>,
    #[serde(default)]
    pub specification: Str<0, 5000>,
    #[serde(default)]
    pub note: Str<0, 5000>,
}

impl Check for SaveOpportunity {
    fn check(&self) -> Checked {
        let ids: HashSet<_> = self.observation_ids.iter().collect();
        rule!(!ids.is_empty(), "BUYER_SELECTION_REQUIRED", "observation_ids");
        rule!(ids.len() == self.observation_ids.len(), "BUYER_SELECTION_DUPLICATE");
        rule!(
            self.commercial_context.as_ref().is_none_or(|c| c.buyer_channel == Channel::Public),
            "BUYER_CHANNEL_UNSUPPORTED"
        );
        Ok(())
    }
}

/// What a case keeps of the public records it started from.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OpportunityEvidence {
    pub case_id: String,
    pub tenant_id: String,
    pub case_version: i64,
    pub snapshot: Snapshot,
    pub intent: SaveOpportunity,
    pub saved_at: String,
    pub evidence_sha256: String,
}

impl OpportunityEvidence {
    /// The records kept inside a piece of case evidence.
    pub fn read(evidence: &crate::work::Evidence) -> traza_kit::Result<Self> {
        serde_json::from_value(evidence.payload.clone().into()).map_err(|_| {
            traza_kit::Error::integrity(
                "COMMERCIAL_EVIDENCE_INTEGRITY",
                "La evidencia de contratación guardada no se pudo leer.",
            )
        })
    }

    /// Records the person chose, in the order of the source.
    pub fn chosen(&self) -> impl Iterator<Item = &Observation> {
        self.snapshot
            .rows
            .iter()
            .filter(|row| self.intent.observation_ids.contains(&row.observation_id))
    }
}

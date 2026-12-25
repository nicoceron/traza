//! Which part of a market question public data answers, for whom, and where. Purchases of the
//! State, surveys, context and scenarios are different things and are never added up as demand.

mod declared;

use std::{
    collections::{BTreeMap, BTreeSet},
    sync::LazyLock,
};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_kit::{canon, choice};

use crate::data;

pub use declared::{
    EDITION, Population, Resolution, SCHEME, Scope, Settled, buyer, resolve, scope,
};

choice! {
    /// Whom the person sells to.
    pub enum Buyer {
        State = "public_institutions" => "Entidades públicas",
        Households = "households" => "Hogares y personas",
        Companies = "private_businesses" => "Empresas",
    }
}

choice! {
    /// What a source can tell about a market.
    pub enum Evidence {
        Purchases = "published_procurement" => "¿Qué compran las entidades públicas?",
        Incidence = "published_incidence" => "¿Cuántos lo tienen, lo usan o lo hacen?",
        Spending = "published_expenditure" => "¿Cuánto gastan?",
        Context = "population_economic_context" => "¿Quién vive ahí y qué se produce?",
        Activity = "sector_activity" => "¿Cuánto se cosecha o cuántos prestadores hay?",
        Measured = "customer_measurement" => "¿Cuánto se vende de verdad?",
        Scenario = "scenario" => "¿Qué pasaría si se cumplen mis supuestos?",
    }
}

choice! {
    pub enum Status {
        Answerable = "answerable" => "Sí responde",
        Context = "context_only" => "Solo da contexto",
        Scenario = "scenario_only" => "Solo como supuesto",
        NotConnected = "not_connected" => "No hay fuente",
        NotApplicable = "not_applicable" => "No aplica",
        Prohibited = "prohibited" => "No se puede usar así",
    }
}

choice! {
    /// The page that answers.
    pub enum Route {
        Purchases = "customers_procurement" => "Buscar compras públicas",
        Consumers = "published_consumer_builder" => "Ver cifras de consumo",
        Places = "markets_territory_profile" => "Abrir un lugar",
        Sectors = "markets_sector_recipes" => "Consultar un sector",
        Company = "company_lookup" => "Buscar una empresa",
        Scenarios = "scenarios" => "Calcular un escenario",
    }
}

/// One kind of evidence for one kind of buyer.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Cell {
    pub buyer_channel: Buyer,
    pub evidence_class: Evidence,
    pub status: Status,
    pub statement: String,
    pub routes: Vec<Route>,
    pub source_ids: Vec<String>,
    pub survey_families: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Channel {
    pub buyer_channel: Buyer,
    pub verdict: String,
    pub summary: String,
    pub reason: String,
    pub cells: Vec<Cell>,
}

/// The reviewed statements, written once and read by the page and the API.
#[derive(Debug, Deserialize)]
struct Reviewed {
    evidence_classes: Vec<Value>,
    populations: Vec<Value>,
    channels: Vec<Channel>,
}

static REVIEWED: LazyLock<Reviewed> = LazyLock::new(|| data::json(data::ANSWERS));

pub fn channel(buyer: Buyer) -> Option<&'static Channel> {
    REVIEWED.channels.iter().find(|channel| channel.buyer_channel == buyer)
}

/// An activity of the official classification, from a section such as `A` to a class of four
/// digits.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Activity {
    pub level: Level,
    pub code: String,
    pub label: String,
    parent: Option<String>,
}

choice! {
    pub enum Level {
        Section = "section" => "Sección",
        Division = "division" => "División",
        Group = "group" => "Grupo",
        Class = "class" => "Clase",
    }
}

#[derive(Debug, Deserialize)]
struct Relation {
    relation_id: String,
    source_level: Level,
    source_code: String,
    target_scheme: Scheme,
    target_code: String,
    relation: String,
    status: String,
    basis: String,
}

choice! {
    pub enum Scheme {
        Gdp = "DANE-PIB-ACTIVIDAD" => "Actividad del PIB departamental",
        Sector = "CPDI-PAQUETE-SECTORIAL" => "Consulta de un sector",
        Goods = "UNSPSC" => "Clasificación de compras",
    }
}

#[derive(Debug, Deserialize)]
struct Pack {
    code: String,
    label: String,
    executable: bool,
}

#[derive(Debug, Deserialize)]
struct Target {
    scheme: Scheme,
    code: String,
    label: String,
}

#[derive(Debug, Deserialize)]
struct Crosswalk {
    nodes: Vec<Activity>,
    relations: Vec<Relation>,
    packs: Vec<Pack>,
    targets: Vec<Target>,
}

/// A reviewed relation between an activity and something the sources can tell about it.
#[derive(Debug, Clone, Serialize)]
pub struct Match {
    relation_id: String,
    pub target_scheme: Scheme,
    pub target_code: String,
    pub target_label: String,
    /// Broader when the relation belongs to an ancestor of the class.
    pub relation: String,
    status: String,
    basis: String,
    via_level: Level,
    via_code: String,
    /// The class belongs to a sector that can be consulted.
    pub selects_pack: bool,
    authorizes_join: bool,
}

/// The official classification of activities and what each class is related to.
pub struct Industry {
    text: String,
    activities: BTreeMap<String, Activity>,
    matches: BTreeMap<String, Vec<Match>>,
}

static INDUSTRY: LazyLock<Industry> = LazyLock::new(Industry::open);

pub fn industry() -> &'static Industry {
    &INDUSTRY
}

impl Industry {
    fn open() -> Self {
        let text = data::text(data::INDUSTRY);
        let crosswalk: Crosswalk = data::json(&text);
        let activities: BTreeMap<String, Activity> =
            crosswalk.nodes.iter().map(|node| (node.code.clone(), node.clone())).collect();
        let mut industry = Self { activities, matches: BTreeMap::new(), text };
        industry.matches = crosswalk
            .nodes
            .iter()
            .filter(|node| node.level == Level::Class)
            .map(|node| (node.code.clone(), industry.related(&crosswalk, &node.code)))
            .collect();
        industry
    }

    /// The class and everything above it, closest first.
    pub fn path(&self, code: &str) -> Vec<&Activity> {
        std::iter::successors(self.activities.get(code), |activity| {
            self.activities.get(activity.parent.as_deref()?)
        })
        .collect()
    }

    fn related(&self, crosswalk: &Crosswalk, class: &str) -> Vec<Match> {
        let ancestors = self.path(class).into_iter();
        ancestors
            .flat_map(|at| {
                let own = crosswalk.relations.iter().filter(|relation| {
                    relation.source_level == at.level && relation.source_code == at.code
                });
                own.map(|relation| crosswalk.matched(relation, at))
            })
            .collect()
    }

    pub fn matches(&self, class: &str) -> &[Match] {
        self.matches.get(class).map_or(&[], Vec::as_slice)
    }

    /// Classes whose code or name contains every word, the closest codes first.
    pub fn search(&self, query: &str, limit: usize) -> Vec<&Activity> {
        let wanted = traza_kit::text::words(query);
        if wanted.is_empty() {
            return Vec::new();
        }
        let classes = self.activities.values().filter(|item| item.level == Level::Class);
        classes
            .filter(|item| {
                let known: BTreeSet<String> = traza_kit::text::words(&item.label)
                    .into_iter()
                    .chain([item.code.clone()])
                    .collect();
                wanted.iter().all(|word| known.iter().any(|known| known.starts_with(word)))
            })
            .take(limit)
            .collect()
    }
}

impl Crosswalk {
    fn matched(&self, relation: &Relation, at: &Activity) -> Match {
        let pack = self.packs.iter().find(|pack| {
            relation.target_scheme == Scheme::Sector && pack.code == relation.target_code
        });
        let target = self.targets.iter().find(|target| {
            target.scheme == relation.target_scheme && target.code == relation.target_code
        });
        let label = pack.map(|pack| &pack.label).or(target.map(|target| &target.label));
        let wide = matches!(relation.relation.as_str(), "exact" | "broader");
        let kind = match (at.level, wide) {
            (Level::Class, _) => relation.relation.as_str(),
            (_, true) => "broader",
            (_, false) => "related",
        };
        let reviewed = relation.status == "reviewed";
        Match {
            relation_id: relation.relation_id.clone(),
            target_scheme: relation.target_scheme,
            target_code: relation.target_code.clone(),
            target_label: label.cloned().unwrap_or_default(),
            relation: kind.into(),
            status: relation.status.clone(),
            basis: relation.basis.clone(),
            via_level: at.level,
            via_code: at.code.clone(),
            selects_pack: reviewed
                && pack.is_some_and(|pack| pack.executable)
                && matches!(kind, "exact" | "broader"),
            authorizes_join: reviewed && kind == "exact",
        }
    }
}

/// Everything above as `buyers.answerability` publishes it.
pub static CATALOG: LazyLock<Value> = LazyLock::new(|| {
    let industry = industry();
    let classes: Vec<Value> = industry
        .matches
        .iter()
        .map(|(code, matches)| json!({"code": code, "matches": matches}))
        .collect();
    let crosswalk: Value = data::json(&industry.text);
    let catalog = json!({
        "schema_version": "market-answerability/1",
        "evidence_classes": REVIEWED.evidence_classes,
        "populations": REVIEWED.populations,
        "channels": REVIEWED.channels,
        "industry": {"crosswalk": crosswalk, "classes": classes},
    });
    canon::seal(catalog, "sha256").0
});

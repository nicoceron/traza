//! Contracts that join a public body with a company.
//!
//! The way is exact: the company's number, the account that the registry of suppliers gives to
//! that number alone, and the contracts of that account. A contract that cannot be attributed
//! joins nobody, and neither does a draft or a cancelled one.

use std::collections::{BTreeMap, BTreeSet};

use chrono::NaiveDate;
use serde::Serialize;
use traza_kit::{Page, Result, digest};
use traza_net::{
    Lake, Rec, Rows, Select,
    lake::{all, any, eq, null, one_of},
};
use traza_source::capability;
use traza_web::App;

use super::{Entity, Key, Proof, ROWS, Table, api::Window, entities, too_many};
use crate::{
    companies::procurement::{Account, Link, Period, account, of_company},
    contracts::{COLUMNS, Contract, NOT_BOUGHT, company, unique},
    portal::{self, CONTRACTS, FRESH, PROVIDERS, Publication, publication},
};

/// The only kind of relationship these sources prove.
const TYPE: &str = "SOURCE_PROCUREMENT_COUNTERPARTY";

traza_kit::choice! {
    /// Which end of a relationship the entity is. The body that buys is always its source.
    pub enum Direction {
        Outgoing = "outgoing" => "Lo que compra",
        Incoming = "incoming" => "Lo que le compran",
        Both = "both" => "Todo",
    }
}

/// Which relationships somebody wants.
#[derive(Debug, Clone)]
pub struct Links {
    /// Every kind when there is none.
    pub types: Vec<String>,
    pub direction: Direction,
    /// Only the ones already in force on a day.
    pub as_of: Option<NaiveDate>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Relationship {
    relationship_id: String,
    relationship_type: &'static str,
    source_entity_id: String,
    source_entity_name: String,
    target_entity_id: String,
    target_entity_name: String,
    valid_from: NaiveDate,
    /// The sources give no day on which two parties stop being related.
    valid_to: Option<NaiveDate>,
    confidence: Option<f64>,
    review_status: &'static str,
    evidence: Vec<Proof>,
}

/// One contract between two parties told apart by their exact numbers.
struct Edge {
    body: String,
    nit: String,
    signed: NaiveDate,
    contract: Contract,
}

/// The contracts of one entity and the tables that prove them.
#[derive(Default)]
struct Edges {
    edges: Vec<Edge>,
    tables: Option<[Table; 2]>,
}

impl Links {
    fn wants(&self, key: &Key) -> bool {
        let known = self.types.is_empty() || self.types.iter().any(|wanted| wanted == TYPE);
        let end = match key {
            Key::Body(_) => Direction::Outgoing,
            Key::Company(_) => Direction::Incoming,
        };
        known && (self.direction == Direction::Both || self.direction == end)
    }
}

/// One page of the relationships of an entity, the newest first.
pub async fn links(
    app: &App,
    key: &Key,
    wanted: &Links,
    window: &Window,
) -> Result<Page<Relationship>> {
    let mut found = Edges::default();
    if wanted.wants(key) {
        capability::require(app, capability::BUYERS)?;
        found = match key {
            Key::Company(nit) => with_bodies(app.get(), nit).await?,
            Key::Body(code) => with_companies(app.get(), code).await?,
        };
        capability::require(app, capability::BUYERS)?;
    }
    found.edges.retain(|edge| wanted.as_of.is_none_or(|day| edge.signed <= day));
    found
        .edges
        .sort_by(|a, b| b.signed.cmp(&a.signed).then_with(|| a.contract.id.cmp(&b.contract.id)));
    let page = window.cut(found.edges);
    let ends: BTreeSet<Key> = page.items.iter().flat_map(Edge::ends).collect();
    let ends = entities(app, &ends.into_iter().collect::<Vec<_>>()).await?;
    let tables = found.tables.as_ref();
    let items = page.items.iter().filter_map(|edge| edge.join(&ends, tables?)).collect();
    Ok(Page { items, next_cursor: page.next_cursor })
}

impl Edge {
    fn ends(&self) -> [Key; 2] {
        [Key::Body(self.body.clone()), Key::Company(self.nit.clone())]
    }

    /// `None` when one of the two ends is not an entity, such as a supplier that is itself a
    /// public body.
    fn join(
        &self,
        ends: &BTreeMap<Key, Entity>,
        [registry, contracts]: &[Table; 2],
    ) -> Option<Relationship> {
        let [source, target] = self.ends().map(|key| ends.get(&key));
        let (source, target) = (&source?.summary, &target?.summary);
        let Contract { id, supplier, url, .. } = &self.contract;
        let account = supplier.code.as_deref()?;
        let id_of = digest(&[TYPE, CONTRACTS, id]);
        let mut contract = Proof::new(
            contracts,
            id,
            format!("{CONTRACTS}:{id}"),
            format!("SECOP II, contrato {id}"),
        );
        if let Some(url) = url {
            contract.uri.clone_from(url);
        }
        let label = "SECOP II, cuenta de proveedor registrada con el NIT de la empresa".to_owned();
        let registered = Proof::new(registry, account, format!("{PROVIDERS}:{account}"), label);
        Some(Relationship {
            relationship_id: format!("relationship-{}", &id_of[..32]),
            relationship_type: TYPE,
            source_entity_id: source.entity_id.clone(),
            source_entity_name: source.preferred_name.clone(),
            target_entity_id: target.entity_id.clone(),
            target_entity_name: target.preferred_name.clone(),
            valid_from: self.signed,
            valid_to: None,
            confidence: None,
            review_status: "source_asserted",
            evidence: vec![contract, registered],
        })
    }
}

fn table(publication: &Publication) -> Table {
    Table {
        asset: format!("{}:{}", traza_net::lake::PORTAL, publication.dataset),
        version: publication.version(),
        page: portal::page(&publication.dataset),
        read_at: publication.read_at,
    }
}

/// The contracts of a company, by the body that signed each one.
async fn with_bodies(lake: &Lake, nit: &str) -> Result<Edges> {
    let found = of_company(lake, nit, Period::every()).await?;
    let Some(signed) = found.signed else {
        // More accounts than one answer covers. Without any account there are no contracts.
        return if found.registry.codes == 0 { Ok(Edges::default()) } else { Err(too_many()) };
    };
    if signed.cut {
        return Err(too_many());
    }
    let own = signed.rows.iter().filter(|item| item.link == Link::Own);
    let (contracts, _) = unique(own.filter_map(|item| Contract::read(&item.row)).collect());
    let edge = |contract: Contract| {
        let body = contract.buyer.code.clone()?;
        Some(Edge { body, nit: nit.to_owned(), signed: contract.signed?, contract })
    };
    let edges = contracts.into_iter().filter(Contract::bought).filter_map(edge).collect();
    Ok(Edges { edges, tables: Some(found.tables.each_ref().map(table)) })
}

/// The contracts of a public body with companies. The ones it signed with people stay out.
async fn with_companies(lake: &Lake, code: &str) -> Result<Edges> {
    let Ok(number) = code.parse::<i64>() else { return Ok(Edges::default()) };
    let companies = ["NIT", "Nit", "nit", "No Definido"];
    let select = Select::from(CONTRACTS)
        .columns(COLUMNS)
        .filter(all([
            eq("codigo_entidad", number),
            any([null("tipodocproveedor"), one_of("tipodocproveedor", companies)]),
            any([null("estado_contrato"), !one_of("estado_contrato", NOT_BOUGHT)]),
            !null("fecha_de_firma"),
            !null("codigo_proveedor"),
        ]))
        .desc("fecha_de_firma")
        .asc(":id")
        .limit(ROWS + 1)
        .fresh(FRESH);
    let rows = portal::read(lake, &select).await?;
    if !rows.evidence.complete {
        return Err(too_many());
    }
    let (contracts, _) = unique(rows.rows.iter().filter_map(Contract::read).collect());
    let codes: BTreeSet<&str> =
        contracts.iter().filter_map(|contract| contract.supplier.code.as_deref()).collect();
    let owners = owners(lake, &codes.into_iter().map(str::to_owned).collect::<Vec<_>>()).await?;
    let edge = |contract: Contract| {
        let signed = contract.signed?;
        let owner = owners.get(contract.supplier.code.as_deref()?)?;
        let nit = owner.nit.clone();
        (owner.account.link(signed) == Link::Own).then(|| Edge {
            body: code.to_owned(),
            nit,
            signed,
            contract,
        })
    };
    let edges = contracts.into_iter().filter_map(edge).collect();
    let registry = table(&publication(lake, PROVIDERS, 3600).await?);
    let contracts = table(&publication(lake, CONTRACTS, 3600).await?);
    Ok(Edges { edges, tables: Some([registry, contracts]) })
}

/// The only company that holds an account.
struct Owner {
    nit: String,
    account: Account,
}

/// Accounts that one question carries, so that its address stays short.
const BATCH: usize = 100;

/// Who holds each account. The ones that two numbers share have no owner.
async fn owners(lake: &Lake, codes: &[String]) -> Result<BTreeMap<String, Owner>> {
    let mut out = BTreeMap::new();
    for batch in codes.chunks(BATCH) {
        let select = Select::from(PROVIDERS)
            .columns([":id", "nit", "codigo", "fecha_creacion"])
            .filter(one_of("codigo", batch))
            .asc(":id")
            .limit(ROWS + 1)
            .fresh(FRESH);
        let rows: Rows = portal::read(lake, &select).await?;
        if !rows.evidence.complete {
            return Err(too_many());
        }
        for code in batch {
            let held: Vec<&Rec> =
                rows.rows.iter().filter(|row| row.text("codigo") == Some(code.as_str())).collect();
            let Some(nit) = held.first().and_then(|row| company(row, "nit")) else { continue };
            let dates: Vec<Option<NaiveDate>> =
                held.iter().map(|row| row.date("fecha_creacion")).collect();
            let account = account(code, &dates, &rows, &nit);
            out.insert(code.clone(), Owner { nit, account });
        }
    }
    Ok(out)
}

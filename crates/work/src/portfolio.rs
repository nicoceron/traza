//! Portfolios: groups of counterparties, each with who answers for it and when to look again.

use std::{cmp::Reverse, collections::HashSet};

use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_db::{Key, Tx};
use traza_kit::{At, Check, Error, List, Result, Rule, Str, canonical, rule};

use crate::{
    store::{self, READ, Receipt, WRITE},
    watch::Watch,
};

/// Watches that one reading of a portfolio answers.
const COVERAGE: usize = 200;

pub type Short = Str<1, 160>;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Member {
    pub case_id: Short,
    pub owner: Short,
    /// What the company is to the workspace, such as a supplier.
    pub relationship: Short,
    #[serde(default)]
    pub tags: List<Str<1, 80>, 20>,
    #[serde(default)]
    pub next_review: Option<At>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Content {
    pub title: Short,
    pub owner: Short,
    #[serde(default)]
    pub members: List<Member, 100>,
}

impl Check for Content {
    fn check(&self) -> Result<(), Rule> {
        let mut seen = HashSet::new();
        rule!(
            self.members.iter().all(|member| seen.insert(member.case_id.as_str())),
            "PORTFOLIO_MEMBER_REPEATED",
            "members"
        );
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Update {
    pub expected_version: i64,
    pub content: Content,
}

impl Check for Update {
    fn check(&self) -> Result<(), Rule> {
        self.content.check()
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Portfolio {
    #[serde(flatten)]
    pub content: Content,
    pub portfolio_id: String,
    pub tenant_id: String,
    pub version: i64,
    pub updated_at: At,
}

impl Portfolio {
    pub fn cases(&self) -> Vec<&str> {
        self.content.members.iter().map(|member| member.case_id.as_str()).collect()
    }
}

/// A portfolio as it is saved, also when some of its cases cannot be opened now.
pub fn saved(tx: &Tx, id: &str) -> Result<Portfolio> {
    let tenant = store::scope(tx, READ)?;
    tx.doc(
        "SELECT payload_json FROM repeat_portfolio WHERE tenant_id = ? AND portfolio_id = ?",
        (tenant, id),
    )?
    .ok_or_else(store::missing)
}

/// A portfolio whose cases the person may all open.
pub fn get(tx: &Tx, id: &str) -> Result<Portfolio> {
    let portfolio = saved(tx, id)?;
    store::open(tx, &portfolio.cases())?;
    Ok(portfolio)
}

pub fn list(tx: &Tx, after: &str, limit: usize) -> Result<(Vec<Portfolio>, Option<String>)> {
    let tenant = store::scope(tx, READ)?;
    let rows = tx.docs(
        &format!(
            "SELECT p.payload_json FROM repeat_portfolio p
             WHERE p.tenant_id = ? AND p.portfolio_id > ? AND {}
             ORDER BY p.portfolio_id LIMIT ?",
            store::whole("p", "members")
        ),
        (tenant, after, limit as i64 + 1),
    )?;
    Ok(store::page(rows, limit, |portfolio: &Portfolio| &portfolio.portfolio_id))
}

/// Every portfolio of the workspace, the last one that changed first.
pub fn all(tx: &Tx) -> Result<Vec<Portfolio>> {
    let tenant = store::scope(tx, READ)?;
    let mut all: Vec<Portfolio> =
        tx.docs("SELECT payload_json FROM repeat_portfolio WHERE tenant_id = ?", [tenant])?;
    all.sort_by_key(|portfolio| Reverse(portfolio.updated_at));
    Ok(all)
}

/// Every owner has to have access, and nobody adds a case they cannot open.
fn allowed(tx: &Tx, content: &Content, before: &[&str]) -> Result<()> {
    store::answers(tx, &content.owner)?;
    let owners: HashSet<&str> = content.members.iter().map(|member| &*member.owner).collect();
    for owner in owners {
        store::answers(tx, owner)?;
    }
    let new: Vec<&str> = content.members.iter().map(|member| &*member.case_id).collect();
    let new: Vec<&str> = new.into_iter().filter(|case| !before.contains(case)).collect();
    store::open(tx, &new)
}

pub fn create(tx: &Tx, content: &Content, key: &Key) -> Result<Portfolio> {
    let tenant = store::scope(tx, WRITE)?;
    let receipt = Receipt::new(key, "portfolio.create", content);
    if let Some(done) = receipt.answer::<Portfolio>(tx)? {
        get(tx, &done.portfolio_id)?;
        return Ok(done);
    }
    allowed(tx, content, &[])?;
    let portfolio = Portfolio {
        content: content.clone(),
        portfolio_id: tx.id("portfolio"),
        tenant_id: tenant.into(),
        version: 1,
        updated_at: tx.now(),
    };
    tx.run(
        "INSERT INTO repeat_portfolio VALUES (?, ?, 1, ?)",
        (tenant, &portfolio.portfolio_id, canonical(&portfolio)),
    )?;
    tx.audit(store::event("portfolio_created", &portfolio.portfolio_id))?;
    receipt.keep(tx, &portfolio)?;
    Ok(portfolio)
}

pub fn update(tx: &Tx, id: &str, body: &Update, key: &Key) -> Result<Portfolio> {
    store::scope(tx, WRITE)?;
    let before = saved(tx, id)?;
    let asked = json!({
        "id": id, "expected_version": body.expected_version, "content": body.content
    });
    let receipt = Receipt::new(key, "portfolio.update", &asked);
    if let Some(done) = receipt.answer(tx)? {
        return Ok(done);
    }
    store::same_version(before.version, body.expected_version)?;
    allowed(tx, &body.content, &before.cases())?;
    let portfolio = Portfolio {
        content: body.content.clone(),
        version: before.version + 1,
        updated_at: tx.now(),
        ..before
    };
    tx.run(
        "UPDATE repeat_portfolio SET version = ?, payload_json = ?
         WHERE tenant_id = ? AND portfolio_id = ?",
        (portfolio.version, canonical(&portfolio), &portfolio.tenant_id, id),
    )?;
    tx.audit(store::event("portfolio_updated", id).meta("version", portfolio.version))?;
    receipt.keep(tx, &portfolio)?;
    Ok(portfolio)
}

#[derive(Debug, Clone, Serialize)]
pub struct MemberWatches {
    pub case_id: String,
    pub watches: Vec<Watch>,
}

/// Every watch of each member of a portfolio.
#[derive(Debug, Clone, Serialize)]
pub struct Coverage {
    pub portfolio_id: String,
    pub tenant_id: String,
    pub portfolio_version: i64,
    pub members: Vec<MemberWatches>,
}

pub fn coverage(tx: &Tx, id: &str) -> Result<Coverage> {
    let portfolio = get(tx, id)?;
    let mut watches = crate::watch::of_cases(tx, &portfolio.cases(), COVERAGE + 1)?;
    if watches.len() > COVERAGE {
        return Err(Error::too_large(
            "PORTFOLIO_WATCH_COVERAGE_BOUND",
            "Este portafolio tiene más de 200 seguimientos. Divídelo para leerlos juntos.",
        ));
    }
    let members = portfolio.content.members.iter().map(|member| {
        let (own, others): (Vec<_>, Vec<_>) = std::mem::take(&mut watches)
            .into_iter()
            .partition(|watch| watch.content.case_id == member.case_id);
        watches = others;
        MemberWatches { case_id: member.case_id.to_string(), watches: own }
    });
    let members = members.collect();
    Ok(Coverage {
        portfolio_id: portfolio.portfolio_id.clone(),
        tenant_id: portfolio.tenant_id.clone(),
        portfolio_version: portfolio.version,
        members,
    })
}

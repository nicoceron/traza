//! The workspaces that pay for themselves, for whoever operates the service, and the plans that
//! are turned on by hand after an invoice.

use chrono::{NaiveDate, TimeDelta};
use serde::Deserialize;
use traza_db::{Row, Tx, rusqlite};
use traza_kit::{At, Check, Error, Result, Rule, Str, rule};

use super::account;
use crate::{
    plan::{
        people, plans,
        term::{self, Basis, State, Term, Tier},
    },
    workspace,
};

/// What someone needs to run the service: preparing organizations and their plans.
const OPERATE: &str = "organization:create";

pub(crate) struct Client {
    pub tenant: String,
    pub name: String,
    pub email: String,
    pub since: At,
    pub people: i64,
    /// What it has today, or what it had last.
    pub term: Option<Term>,
    pub alive: bool,
}

/// How many workspaces are in each situation.
#[derive(Debug, Default, Clone, Copy)]
pub(crate) struct Tally {
    pub paying: i64,
    pub trying: i64,
    pub late: i64,
    pub reading: i64,
}

impl Tally {
    pub fn of(clients: &[Client]) -> Self {
        let mut tally = Self::default();
        for client in clients {
            let place = match client.term.as_ref().filter(|_| client.alive) {
                None => &mut tally.reading,
                Some(term) if term.state == State::Late => &mut tally.late,
                Some(term) if term.basis == Basis::Trial => &mut tally.trying,
                Some(_) => &mut tally.paying,
            };
            *place += 1;
        }
        tally
    }
}

/// Every workspace that someone opened by themselves, the newest first.
pub(crate) fn all(tx: &Tx) -> Result<Vec<Client>> {
    tx.require(OPERATE)?;
    let found = tx.all(
        "SELECT b.tenant_id, m.email, b.created_at FROM billing_workspace b
         JOIN identity_membership m ON m.principal_id = b.owner_id AND m.tenant_id = b.tenant_id
         ORDER BY b.created_at DESC, b.tenant_id LIMIT 1000",
        [],
        |row: &Row<'_>| -> rusqlite::Result<(String, String, At)> {
            Ok((row.get(0)?, row.get(1)?, row.get(2)?))
        },
    )?;
    found.into_iter().map(|(tenant, email, since)| client(tx, tenant, email, since)).collect()
}

fn client(tx: &Tx, tenant: String, email: String, since: At) -> Result<Client> {
    let best = term::best(tx, &tenant)?;
    let alive = best.is_some();
    Ok(Client {
        name: workspace::name(tx, &tenant)?,
        people: people(tx, &tenant)?,
        term: if alive { best } else { term::last(tx, &tenant)? },
        alive,
        tenant,
        email,
        since,
    })
}

pub(crate) fn find(tx: &Tx, tenant: &str) -> Result<Client> {
    tx.require(OPERATE)?;
    let Some(account) = account(tx, tenant)? else {
        return Err(Error::missing("NOT_FOUND", "Ese espacio no existe o no paga por su cuenta."));
    };
    let sql = "SELECT created_at FROM billing_workspace WHERE tenant_id = ?";
    let since = tx.value(sql, [tenant])?.unwrap_or_else(|| tx.now());
    client(tx, account.tenant, account.email, since)
}

/// A plan that starts today and ends at the end of a day, paid outside of Polar.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct TurnOn {
    pub plan: String,
    pub until: NaiveDate,
    /// Number of the invoice, or why nobody pays for it.
    pub note: Str<3, 200>,
}

impl Check for TurnOn {
    fn check(&self) -> std::result::Result<(), Rule> {
        rule!(plans().find(&self.plan).is_some(), "PLAN_UNKNOWN", "plan");
        Ok(())
    }
}

pub(crate) fn turn_on(tx: &Tx, tenant: &str, form: &TurnOn) -> Result<()> {
    let client = find(tx, tenant)?;
    let plan = plans().find(&form.plan).ok_or_else(|| Error::internal("a plan was checked"))?;
    let ends = At::end_of(form.until) - TimeDelta::seconds(1);
    if ends <= tx.now() {
        return Err(Error::validation(Some("until".into()), "DATE_PAST"));
    }
    let term = Term {
        basis: Basis::Invoice,
        tier: Tier::Plan(plan),
        every: None,
        state: State::Active,
        starts: tx.now(),
        ends,
        late: None,
        canceling: false,
        next: None,
        note: Some(form.note.to_string()),
    };
    term::keep(tx, &client.tenant, &term)?;
    term::close(tx, &client.tenant, Basis::Trial)
}

/// Ends today a plan that was turned on by hand.
pub(crate) fn turn_off(tx: &Tx, tenant: &str) -> Result<()> {
    let client = find(tx, tenant)?;
    term::close(tx, &client.tenant, Basis::Invoice)
}

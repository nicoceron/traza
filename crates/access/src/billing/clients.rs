//! The workspaces of other people, for whoever operates the service, and the plans that are
//! turned on by hand after an invoice.

use chrono::{NaiveDate, TimeDelta};
use serde::Deserialize;
use traza_db::{Row, Tx, rusqlite};
use traza_kit::{At, Check, Error, Result, Rule, Str, rule};

use crate::{
    local::TENANT,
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
    /// Pays for itself. Whoever operates the service prepared the others.
    pub charged: bool,
    /// Nobody can enter since its administrator closed it.
    pub closed: bool,
}

/// How many workspaces are in each situation.
#[derive(Debug, Default, Clone, Copy)]
pub(crate) struct Tally {
    pub paying: i64,
    pub trying: i64,
    pub late: i64,
    pub reading: i64,
    pub free: i64,
    pub closed: i64,
}

impl Tally {
    pub fn of(clients: &[Client]) -> Self {
        let mut tally = Self::default();
        for client in clients {
            let place = match client.term.as_ref().filter(|_| client.alive) {
                _ if client.closed => &mut tally.closed,
                None if !client.charged => &mut tally.free,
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

/// A workspace and the mailbox of whoever pays for it, administers it or was invited to.
const FOUND: &str = "
    SELECT t.tenant_id, t.created_at, b.tenant_id IS NOT NULL, t.status <> 'active', coalesce(
        (SELECT email FROM identity_membership WHERE principal_id = b.owner_id),
        (SELECT email FROM identity_membership
         WHERE tenant_id = t.tenant_id AND role = 'workspace_admin' ORDER BY joined_at LIMIT 1),
        (SELECT email FROM identity_invite
         WHERE tenant_id = t.tenant_id ORDER BY created_at DESC LIMIT 1),
        '')
    FROM identity_tenant t LEFT JOIN billing_workspace b ON b.tenant_id = t.tenant_id
    WHERE t.tenant_id <> ?1";

struct Found {
    tenant: String,
    since: At,
    charged: bool,
    closed: bool,
    email: String,
}

fn found(row: &Row<'_>) -> rusqlite::Result<Found> {
    Ok(Found {
        tenant: row.get(0)?,
        since: row.get(1)?,
        charged: row.get(2)?,
        closed: row.get(3)?,
        email: row.get(4)?,
    })
}

/// Every workspace but the one of the installation, the newest first.
pub(crate) fn all(tx: &Tx) -> Result<Vec<Client>> {
    tx.require(OPERATE)?;
    let sql = format!("{FOUND} ORDER BY t.created_at DESC, t.tenant_id LIMIT 1000");
    tx.all(&sql, [TENANT], found)?.into_iter().map(|one| client(tx, one)).collect()
}

fn client(tx: &Tx, found: Found) -> Result<Client> {
    let Found { tenant, since, charged, closed, email } = found;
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
        charged,
        closed,
    })
}

pub(crate) fn find(tx: &Tx, tenant: &str) -> Result<Client> {
    tx.require(OPERATE)?;
    let one = tx.one(&format!("{FOUND} AND t.tenant_id = ?2"), [TENANT, tenant], found)?;
    let one = one.ok_or_else(|| Error::missing("NOT_FOUND", "Ese espacio no existe."))?;
    client(tx, one)
}

/// One that can have a plan of its own.
fn paying(tx: &Tx, tenant: &str) -> Result<Client> {
    let client = find(tx, tenant)?;
    if !client.charged {
        return Err(Error::conflict("CONFLICT", "Ese espacio no paga por su cuenta."));
    }
    Ok(client)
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
    let client = paying(tx, tenant)?;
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
    let client = paying(tx, tenant)?;
    term::close(tx, &client.tenant, Basis::Invoice)
}
